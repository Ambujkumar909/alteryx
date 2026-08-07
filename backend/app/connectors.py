"""Database connectors — Postgres, MySQL, SQL Server (priority, ultra-robust).

Read path: connectorx -> Arrow (fast, zero-copy-ish).
Write path: SQLAlchemy + native driver.
List path: information_schema (works across all three).
"""
from __future__ import annotations
import os
from urllib.parse import quote_plus
from typing import Any

import pyarrow as pa


class ConnError(Exception):
    pass


_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


def _resolve_host(host: str) -> str:
    """Inside a Docker container, 'localhost' means the container itself — not the
    user's machine — so a local DB is unreachable and the connection times out.
    Transparently map local hostnames to host.docker.internal WHEN running in
    Docker, so users can type the natural 'localhost' in dev. In production the
    database is a real networked host, so nothing is rewritten.
    """
    h = (host or "").strip()
    in_docker = os.environ.get("VELOCITY_IN_DOCKER") == "1" or os.path.exists("/.dockerenv")
    if in_docker and h.lower() in _LOCAL_HOSTS:
        return "host.docker.internal"
    return h


# --- connection URIs -----------------------------------------------------
def _cx_uri(c: dict) -> str:
    """connectorx read URI."""
    t = c["type"]
    user = quote_plus(str(c.get("user", "")))
    pw = quote_plus(str(c.get("password", "")))
    host = _resolve_host(c.get("host", "localhost"))
    port = c.get("port")
    db = c.get("database", "")
    if t == "postgres":
        port = port or 5432
        return f"postgresql://{user}:{pw}@{host}:{port}/{db}"
    if t == "mysql":
        port = port or 3306
        return f"mysql://{user}:{pw}@{host}:{port}/{db}"
    if t == "mssql":
        port = port or 1433
        # connectorx uses ODBC for mssql
        return (
            f"mssql://{user}:{pw}@{host}:{port}/{db}"
            "?encrypt=true&trusted_connection=false&trust_server_certificate=true"
            "&driver=ODBC+Driver+18+for+SQL+Server"
        )
    raise ConnError(f"Unsupported database type: {t}")


def _sa_uri(c: dict) -> str:
    """SQLAlchemy write URI."""
    t = c["type"]
    user = quote_plus(str(c.get("user", "")))
    pw = quote_plus(str(c.get("password", "")))
    host = _resolve_host(c.get("host", "localhost"))
    port = c.get("port")
    db = c.get("database", "")
    if t == "postgres":
        return f"postgresql+psycopg2://{user}:{pw}@{host}:{port or 5432}/{db}"
    if t == "mysql":
        return f"mysql+pymysql://{user}:{pw}@{host}:{port or 3306}/{db}"
    if t == "mssql":
        return (
            f"mssql+pyodbc://{user}:{pw}@{host}:{port or 1433}/{db}"
            "?driver=ODBC+Driver+18+for+SQL+Server&TrustServerCertificate=yes&Encrypt=yes"
        )
    raise ConnError(f"Unsupported database type: {t}")


# --- operations ----------------------------------------------------------
def read_sql(c: dict, query: str) -> pa.Table:
    import connectorx as cx

    try:
        tbl = cx.read_sql(_cx_uri(c), query, return_type="arrow")
        return tbl if isinstance(tbl, pa.Table) else pa.table(tbl)
    except Exception as e:  # noqa: BLE001
        raise ConnError(str(e)) from e


def _clean_db_error(e: Exception) -> str:
    msg = str(getattr(e, "orig", e))
    low = msg.lower()
    if "password authentication failed" in low or ("authentication" in low and "fail" in low):
        return "Authentication failed — check the username and password."
    if "role" in low and "does not exist" in low:
        return "That user/role does not exist on the server."
    if "database" in low and "does not exist" in low:
        return "Database does not exist — check the database name."
    if any(x in low for x in ("could not translate host", "name or service not known", "could not connect to server", "connection refused")):
        return "Host/port unreachable — check the host/port and that the DB accepts connections."
    if "timeout" in low or "timed out" in low:
        return "Connection timed out — host/port unreachable or blocked by a firewall."
    return (msg.splitlines() or [msg])[0][:180]


def test_connection(c: dict) -> bool:
    """Fast, clear connection test via SQLAlchemy (connectorx masks auth/DB errors
    as a generic 30s pool timeout, which is useless for a 'Connect' button)."""
    from sqlalchemy import create_engine, text

    t = c["type"]
    connect_args = {"timeout": 8} if t == "mssql" else {"connect_timeout": 8}
    eng = create_engine(_sa_uri(c), connect_args=connect_args)
    try:
        with eng.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as e:  # noqa: BLE001
        raise ConnError(_clean_db_error(e)) from e
    finally:
        eng.dispose()
    return True


def list_tables(c: dict) -> list[dict[str, str]]:
    t = c["type"]
    if t == "mssql":
        q = ("SELECT TABLE_SCHEMA AS schema_name, TABLE_NAME AS table_name "
             "FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE IN ('BASE TABLE','VIEW') "
             "ORDER BY TABLE_SCHEMA, TABLE_NAME")
    else:
        q = ("SELECT table_schema AS schema_name, table_name "
             "FROM information_schema.tables "
             "WHERE table_schema NOT IN ('pg_catalog','information_schema','sys','mysql','performance_schema') "
             "ORDER BY table_schema, table_name")
    tbl = read_sql(c, q)
    rows = tbl.to_pylist()
    return [{"schema": r.get("schema_name", ""), "table": r.get("table_name", "")} for r in rows]


def quote_ident(c: dict, name: str) -> str:
    if c["type"] == "mssql":
        return "[" + str(name).replace("]", "]]") + "]"
    if c["type"] == "mysql":
        return "`" + str(name).replace("`", "``") + "`"
    return '"' + str(name).replace('"', '""') + '"'


def read_table(c: dict, schema: str, table: str, limit: int = 0) -> pa.Table:
    ident = f"{quote_ident(c, schema)}.{quote_ident(c, table)}" if schema else quote_ident(c, table)
    q = f"SELECT * FROM {ident}"
    if limit and limit > 0:
        # portable-ish limit
        if c["type"] == "mssql":
            q = f"SELECT TOP {int(limit)} * FROM {ident}"
        else:
            q = f"{q} LIMIT {int(limit)}"
    return read_sql(c, q)


def exec_sql(c: dict, statements: list[str]) -> None:
    """Execute DDL/DML statements on the remote database (used by In-DB Write:
    CREATE TABLE AS runs entirely in the database — zero data movement)."""
    from sqlalchemy import create_engine, text

    eng = create_engine(_sa_uri(c))
    try:
        with eng.begin() as conn:
            for s in statements:
                conn.execute(text(s))
    except Exception as e:  # noqa: BLE001
        raise ConnError(_clean_db_error(e)) from e
    finally:
        eng.dispose()


def write_table(c: dict, table: str, arrow_tbl: pa.Table, mode: str = "append") -> int:
    from sqlalchemy import create_engine

    df = arrow_tbl.to_pandas()
    if_exists = {"overwrite": "replace", "append": "append", "create": "fail"}.get(mode, "append")
    # schema.table support
    schema = None
    tbl = table
    if "." in table:
        schema, tbl = table.split(".", 1)
    eng = create_engine(_sa_uri(c))
    try:
        df.to_sql(tbl, eng, schema=schema, if_exists=if_exists, index=False, chunksize=10000, method="multi")
    finally:
        eng.dispose()
    return len(df)
