"""Velocity backend — DuckDB engine over Parquet.

Ingests any CSV / TSV / JSON / Parquet / Excel into Parquet (columnar), registers
it as a DuckDB view, and serves windowed previews + fused-SQL workflow runs.
Handles 100M+ rows out-of-core (DuckDB spills to disk; never OOMs).
"""
from __future__ import annotations
import html
import json
import os
import re
import sys
import time
import shutil
import uuid
import hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

import duckdb
from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import engine as engine_mod
from .engine import apply_settings, compile_workflow, CompileError, mg_names, safe_ident
from .vel import vel_to_sql
from .vel import VelError
from .udfs import register_udfs
from . import ayx_functions
from . import connectors
from . import bundles

DATA_DIR = Path(os.environ.get("VELOCITY_DATA", Path(__file__).parent / "data"))
PARQUET_DIR = DATA_DIR / "parquet"
UPLOAD_DIR = DATA_DIR / "uploads"
CATALOG_FILE = DATA_DIR / "catalog.json"
DB_FILE = str(DATA_DIR / "velocity.duckdb")
for d in (PARQUET_DIR, UPLOAD_DIR):
    d.mkdir(parents=True, exist_ok=True)

app = FastAPI(title="Velocity Engine", version="0.1.0")


@app.exception_handler(Exception)
async def _unhandled_exception_guard(request, exc):
    """Last line of defense: no request ever dies as an unstructured crash.
    Unexpected faults return a clean, actionable JSON error (and are logged)."""
    import logging
    from fastapi.responses import JSONResponse
    logging.getLogger("velocity").exception("unhandled error on %s", request.url.path)
    return JSONResponse(status_code=500, content={
        "detail": f"Unexpected engine error: {type(exc).__name__}: {str(exc)[:300]}",
    })


@app.on_event("startup")
def _sweep_orphans() -> None:
    """Disk hygiene: remove parquet/upload files no longer referenced by the catalog
    (accumulate from deleted datasets and aborted runs)."""
    referenced = set()
    for meta in CATALOG.values():
        for key in ("parquet", "raw"):
            if meta.get(key):
                referenced.add(Path(meta[key]).name)
    removed = 0
    for folder in (PARQUET_DIR, UPLOAD_DIR):
        try:
            for f in folder.iterdir():
                if f.is_file() and f.name not in referenced:
                    try:
                        f.unlink()
                        removed += 1
                    except OSError:
                        pass
        except OSError:
            pass
    if removed:
        print(f"[velocity] startup sweep removed {removed} orphaned data files")
# --------------------------------------------------------------- security ---
from . import security  # noqa: E402
from fastapi.responses import JSONResponse  # noqa: E402

app.include_router(security.router)


@app.on_event("startup")
def _security_startup() -> None:
    security.init_db()
    # datasets that predate user management belong to the first administrator
    security.adopt_orphans(list(CATALOG.keys()))


@app.middleware("http")
async def _auth_gate(request, call_next):
    p = request.url.path
    # CORS preflight carries no credentials — let the CORS middleware answer it.
    protected = (request.method != "OPTIONS" and p.startswith("/api") and not (
        p in security.PUBLIC_PATHS or p.startswith("/api/auth/oidc/")))
    if protected:
        try:
            request.state.user = security.current_user(request)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)
        # a reset password must actually be changed before anything else works
        if request.state.user.get("must_change") and p not in (
                "/api/auth/change-password", "/api/auth/me", "/api/auth/logout"):
            return JSONResponse(
                {"detail": "Password change required before continuing"},
                status_code=403)
    return await call_next(request)


# CORS is registered *after* _auth_gate on purpose: Starlette makes the
# last-registered middleware the OUTERMOST one, so this ordering is what lets
# the gate's early 401/403 JSONResponses travel back out through CORSMiddleware.
# Register it before the gate and those responses ship without CORS headers --
# the browser then blocks them and XHR surfaces a bare network error ("is the
# engine running?") instead of the real auth failure. Do not reorder.
# Cookies (credentials) require an explicit origin, never "*". In production the
# SPA is same-origin behind nginx so CORS never applies; in dev the Vite server
# is a different port, so allow localhost/127.0.0.1 on any port with credentials.
# Extra origins can be supplied via VELOCITY_CORS_ORIGINS (comma-separated).
_extra = [o.strip() for o in os.environ.get("VELOCITY_CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_extra,
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _user(request) -> dict:
    CURRENT_USER.set(request.state.user)  # the code tools check who is running them
    return request.state.user



import contextvars as _cv
CURRENT_USER: "_cv.ContextVar[dict | None]" = _cv.ContextVar("velocity_user", default=None)


def _duck_memory() -> str:
    """DuckDB memory cap: VELOCITY_DUCKDB_MEMORY, else 70% of the RAM the process
    can see (a fixed 4GB ran the 2.3M-record SM workflow out of memory on a 12GB
    machine while 8GB sat idle). Never below 2GB."""
    env = os.environ.get("VELOCITY_DUCKDB_MEMORY", "").strip()
    if env:
        return env
    total_kb = 0
    try:
        with open("/proc/meminfo") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    total_kb = int(line.split()[1])
                    break
    except OSError:
        pass
    gb = max(2, int(total_kb / 1024 / 1024 * 0.7)) if total_kb else 4
    return f"{gb}GB"


def _duck_threads() -> int:
    env = os.environ.get("VELOCITY_DUCKDB_THREADS", "").strip()
    if env.isdigit():
        return max(1, int(env))
    return max(2, min(8, (os.cpu_count() or 4)))

def con() -> duckdb.DuckDBPyConnection:
    # IN-MEMORY connection per request. Nothing persistent lives in DuckDB (catalog
    # is JSON, data is parquet, all views/tables are TEMP), so a shared DB file only
    # added a write lock that made concurrent requests fail with transient 500s.
    # In-memory = zero lock contention, true request concurrency. Spill-to-disk via
    # temp_directory keeps big queries out-of-core.
    c = duckdb.connect()
    c.execute(f"PRAGMA threads={_duck_threads()}")
    c.execute(f"PRAGMA memory_limit='{_duck_memory()}'")
    c.execute(f"PRAGMA temp_directory='{(DATA_DIR / 'tmp').as_posix()}'")
    c.execute("PRAGMA max_temp_directory_size='50GB'")
    register_udfs(c)  # xml_to_json, json_flatten, title_case
    ayx_functions.register(c)  # Alteryx formula functions (ayx_*)
    return c


# ------------------------------- catalog -------------------------------
def load_catalog() -> dict[str, Any]:
    if CATALOG_FILE.exists():
        return json.loads(CATALOG_FILE.read_text())
    return {}


import threading
_persist_lock = threading.Lock()  # concurrent requests must not interleave JSON writes


def save_catalog(cat: dict[str, Any]) -> None:
    with _persist_lock:
        CATALOG_FILE.write_text(json.dumps(cat, indent=2))


CATALOG = load_catalog()

CONN_FILE = DATA_DIR / "connections.json"


def load_conns() -> dict[str, Any]:
    if CONN_FILE.exists():
        return json.loads(CONN_FILE.read_text())
    return {}


def save_conns(c: dict[str, Any]) -> None:
    with _persist_lock:
        CONN_FILE.write_text(json.dumps(c, indent=2))


CONNS = load_conns()


def view_name(dsid: str) -> str:
    return f'"ds_{dsid}"'


def _dataset_name(source: str) -> str:
    """Original file name of an uploaded dataset — what a Dynamic Input writes into
    its file-name column, so rows say 'MAY 2026 - WR.xlsx', not a dataset id."""
    meta = CATALOG.get(str(source).replace("upload:", ""))
    return str(meta.get("name", "")) if meta else ""


engine_mod.DATASET_NAME = _dataset_name


def _blob_files(source: str) -> "list[tuple[str, str]]":
    """Blob Input reads an uploaded file bundle; its id is checked like any dataset id."""
    bid = str(source).replace("upload:", "")
    try:
        files = bundles.files(DATA_DIR, bid)
    except KeyError:
        return []
    root = bundles.bundle_root(DATA_DIR) / bid / "files"
    return [(n, (root / n).as_posix()) for n in files if (root / n).is_file()]


engine_mod.BLOB_FILES = _blob_files


def register_views(c: duckdb.DuckDBPyConnection, ids: "set[str] | None" = None) -> None:
    """Register dataset views. Pass a set of ids to register ONLY those (fast) —
    registering the whole catalog (hundreds of datasets) on every request was the
    dominant per-request cost. ids=None registers everything (raw-SQL /api/query)."""
    items = CATALOG.items() if ids is None else [(k, CATALOG[k]) for k in ids if k in CATALOG]
    for dsid, meta in items:
        p = Path(meta["parquet"]).as_posix()
        c.execute(f"CREATE OR REPLACE VIEW ds_{dsid} AS SELECT * FROM read_parquet('{p}')")


# Schema probes that survive the request. A probe's answer depends only on the SQL
# text and the parquet files it reads, so the key carries each dataset's mtime —
# re-uploading a file invalidates it. Only SQL whose every base table is a ds_
# dataset view qualifies: TEMP views (Make Group, In-DB, predictive) keep their
# name while their contents change, so those probes stay per-request.
_PROBE_CACHE: dict = {}
_BASE_REF = re.compile(r'\b(?:FROM|JOIN)\s+("?)([A-Za-z_][\w]*)\1', re.IGNORECASE)


def _probe_global_key(sql: str, stats: bool) -> "tuple | None":
    ids: list[tuple[str, float]] = []
    for _q, name in _BASE_REF.findall(sql):
        if not name.startswith("ds_"):
            return None
        meta = CATALOG.get(name[3:])
        if not meta:
            return None
        try:
            ids.append((name, os.path.getmtime(meta["parquet"])))
        except OSError:
            return None
    return (sql, stats, tuple(sorted(set(ids))))


def _make_probe(c: duckdb.DuckDBPyConnection):
    """Schema probe for the compiler (Data Cleansing type-awareness): LIMIT-0 for
    column names/types; stats=True adds per-column non-null counts (one scan).
    probe.fetchrow(sql) runs an arbitrary aggregate and returns its single row —
    used by tools whose SQL depends on data VALUES (Auto Field)."""
    # Memoised per SQL text: a LIMIT-0 probe still PLANS the whole inlined chain,
    # and one compile of a real workflow asked for the same schema hundreds of
    # times (309 probes, 10 of the 11 seconds, for one Performa node).
    memo: dict[tuple[str, bool], list[dict]] = {}

    def probe(sql: str, stats: bool = False) -> list[dict]:
        key = (sql, stats)
        hit = memo.get(key)
        if hit is not None:
            return [dict(m) for m in hit]
        gkey = _probe_global_key(sql, stats)
        if gkey is not None:
            hit = _PROBE_CACHE.get(gkey)
            if hit is not None:
                memo[key] = hit
                return [dict(m) for m in hit]
        arr = c.execute(f"SELECT * FROM ({sql}) _pb LIMIT 0").arrow()
        meta = [{"name": f.name, "type": _simple_type(str(f.type)), "raw": str(f.type)} for f in arr.schema]
        if stats and meta:
            counts = c.execute(f"SELECT count(COLUMNS(*)) FROM ({sql}) _pb").fetchone()
            for m, v in zip(meta, counts):
                m["nonnull"] = v
        frozen = [dict(m) for m in meta]
        memo[key] = frozen
        if gkey is not None:
            if len(_PROBE_CACHE) > 20_000:
                _PROBE_CACHE.clear()
            _PROBE_CACHE[gkey] = frozen
        return meta
    probe.fetchrow = lambda sql: c.execute(sql).fetchone()  # type: ignore[attr-defined]
    return probe


def _wf_ids(workflow: dict) -> "set[str]":
    """Dataset ids actually referenced by a workflow's input nodes — `config.source`,
    and the `config.sources` list a Dynamic Input reads many files from."""
    ids: set[str] = set()
    for n in workflow.get("nodes", []):
        cfg = n.get("config") or {}
        refs = [cfg.get("source")] + list(cfg.get("sources") or [])
        for src in refs:
            if isinstance(src, str) and src:
                src = src.replace("upload:", "")
                if src in CATALOG:
                    ids.add(src)
    return ids


def _union_find(edges: list[tuple[str, str]]) -> dict[str, str]:
    """Near-linear connected components. Returns node -> component label (the
    lexicographically smallest node in the component, for a deterministic id)."""
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        root = x
        while parent[root] != root:
            root = parent[root]
        while parent[x] != root:  # path compression
            parent[x], x = root, parent[x]
        return root

    for a, b in edges:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb
    # relabel each component by its smallest member (stable, deterministic)
    root_min: dict[str, str] = {}
    for n in list(parent.keys()):
        r = find(n)
        if r not in root_min or n < root_min[r]:
            root_min[r] = n
    return {n: root_min[find(n)] for n in parent}


# ------------------------------ In-Database ------------------------------
_INDB_AGG = {"sum": "sum", "avg": "avg", "mean": "avg", "min": "min", "max": "max",
             "count": "count", "countdistinct": "count_distinct"}


def _conn_iq(cid: str):
    """Per-dialect identifier quoter + the quote char VEL should emit."""
    conn = CONNS.get(cid, {})
    return (lambda n: connectors.quote_ident(conn, n)), ("`" if conn.get("type") == "mysql" else '"')


def _indb_compose(nid: str, nodes: dict, edges: list, ctx: "dict | None" = None) -> tuple[str, str]:
    """Compose the REMOTE SQL for an In-DB node chain. Returns (sql, connection_id).
    Pure SQL-pushdown: filtering/joins/aggregation run on the remote database.
    ctx = {"c": duckdb conn, "workflow": dict} — needed only by Data Stream In,
    which stages in-memory data into the database as a table."""
    node = nodes.get(nid)
    if not node:
        raise CompileError(f"Unknown In-DB node {nid}")
    tool = node["toolId"]
    cfg = node.get("config", {}) or {}

    def upstream(anchor: str = "input") -> tuple[str, str]:
        ins = [e for e in edges if e["target"] == nid and e["targetAnchor"] == anchor]
        if not ins:
            raise CompileError(f"In-DB node has no '{anchor}' input — start the chain with In-DB Connect.")
        src = ins[0]["source"]
        st = nodes.get(src, {}).get("toolId", "")
        if not st.startswith("velocity.indb."):
            raise CompileError("In-DB tools accept only In-DB inputs. Use Data Stream In to bridge in-memory data.")
        return _indb_compose(src, nodes, edges, ctx)

    if tool == "velocity.indb.connect":
        cid = cfg.get("connId") or ""
        if cid not in CONNS:
            raise CompileError("In-DB Connect: pick a saved database connection first.")
        iq, _ = _conn_iq(cid)
        if str(cfg.get("query") or "").strip():
            return f"SELECT * FROM ({cfg['query']}) _q", cid
        table = cfg.get("table") or ""
        if not table:
            raise CompileError("In-DB Connect: pick a table.")
        schema = cfg.get("schema") or ""
        ident = (iq(schema) + "." if schema else "") + iq(table)
        return f"SELECT * FROM {ident}", cid

    if tool == "velocity.indb.streamin":
        # Data Stream In: run the in-memory upstream in DuckDB, stage the result
        # into the database as a table, and continue the chain remotely.
        cid = cfg.get("connId") or ""
        if cid not in CONNS:
            raise CompileError("Data Stream In: pick a saved database connection first.")
        if not ctx:
            raise CompileError("Data Stream In requires an execution context.")
        ins = [e for e in edges if e["target"] == nid and e["targetAnchor"] == "input"]
        if not ins:
            raise CompileError("Data Stream In has no input.")
        src = ins[0]
        up_sql = compile_workflow(ctx["workflow"], src["source"], src["sourceAnchor"],
                                  lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(ctx["c"]))
        arr = ctx["c"].execute(f"SELECT * FROM ({up_sql}) _q").arrow()
        staging = safe_ident("velostream_", nid).lower()
        connectors.write_table(CONNS[cid], staging, arr, mode="overwrite")
        iq, _ = _conn_iq(cid)
        return f"SELECT * FROM {iq(staging)}", cid

    if tool == "velocity.indb.filter":
        up, cid = upstream()
        _, vq = _conn_iq(cid)
        cond = vel_to_sql(cfg.get("expression", "TRUE"), portable=True, ident_quote=vq)
        return f"SELECT * FROM ({up}) _f WHERE {cond}", cid

    if tool == "velocity.indb.formula":
        up, cid = upstream()
        iq, vq = _conn_iq(cid)
        tgt = iq(str(cfg.get("target") or "NewField"))
        expr = vel_to_sql(cfg.get("expression", "NULL"), portable=True, ident_quote=vq)
        return f"SELECT _t.*, ({expr}) AS {tgt} FROM ({up}) _t", cid

    if tool == "velocity.indb.select":
        up, cid = upstream()
        iq, _ = _conn_iq(cid)
        keep = cfg.get("keep") or []
        cols = ", ".join(iq(str(k)) for k in keep) or "*"
        return f"SELECT {cols} FROM ({up}) _s", cid

    if tool == "velocity.indb.sample":
        up, cid = upstream()
        n = max(1, int(cfg.get("n", 100) or 100))
        return f"SELECT * FROM ({up}) _sm LIMIT {n}", cid

    if tool == "velocity.indb.union":
        ins = [e for e in edges if e["target"] == nid and e["targetAnchor"] == "input"]
        if len(ins) < 2:
            raise CompileError("In-DB Union needs at least two inputs.")
        parts, cid = [], None
        for e in ins:
            st = nodes.get(e["source"], {}).get("toolId", "")
            if not st.startswith("velocity.indb."):
                raise CompileError("In-DB Union accepts only In-DB inputs.")
            sql, c2 = _indb_compose(e["source"], nodes, edges, ctx)
            if cid is not None and c2 != cid:
                raise CompileError("In-DB Union: all inputs must use the same database connection.")
            cid = c2
            parts.append(f"SELECT * FROM ({sql}) _u{len(parts)}")
        return " UNION ALL ".join(parts), cid  # type: ignore[return-value]

    if tool == "velocity.indb.summarize":
        up, cid = upstream()
        iq, _ = _conn_iq(cid)
        grp = cfg.get("groupBy") or []
        gcols = ", ".join(iq(str(g)) for g in grp)
        sel = [gcols] if gcols else []
        for a in (cfg.get("aggs") or []):
            fn = _INDB_AGG.get(a.get("fn", "sum"))
            if not fn or not a.get("column"):
                continue
            col = iq(str(a.get("column", "")))
            alias = iq(str(a.get("as") or f"{a.get('fn')}_{a.get('column')}"))
            sel.append(f"count(DISTINCT {col}) AS {alias}" if fn == "count_distinct" else f"{fn}({col}) AS {alias}")
        if len(sel) == (1 if gcols else 0):
            sel.append(f"count(*) AS {iq('Count')}")
        gb = f" GROUP BY {gcols}" if gcols else ""
        return f"SELECT {', '.join(s for s in sel if s)} FROM ({up}) _g{gb}", cid

    if tool == "velocity.indb.join":
        lsql, lcid = upstream("left")
        rsql, rcid = upstream("right")
        if lcid != rcid:
            raise CompileError("In-DB Join: both sides must use the same database connection.")
        iq, _ = _conn_iq(lcid)
        lk = str(cfg.get("leftKey") or "")
        rk = str(cfg.get("rightKey") or lk)
        if not lk:
            raise CompileError("In-DB Join: set the join key.")
        if lk == rk:
            return f"SELECT * FROM ({lsql}) _l JOIN ({rsql}) _r USING ({iq(lk)})", lcid
        return f"SELECT _l.*, _r.* FROM ({lsql}) _l JOIN ({rsql}) _r ON _l.{iq(lk)} = _r.{iq(rk)}", lcid

    if tool == "velocity.indb.browse":
        # Browse In-DB shows the first N records (Designer's default 100); 0 = all.
        up, cid = upstream()
        n = int(cfg.get("n", 100) or 0)
        return (f"SELECT * FROM ({up}) _b LIMIT {n}" if n > 0 else up), cid

    if tool == "velocity.indb.transpose":
        # Key fields stay; every data field becomes a Name / Value row, all on the database.
        up, cid = upstream()
        iq, _ = _conn_iq(cid)
        keys = [str(k) for k in cfg.get("keys") or []]
        data = [str(d) for d in cfg.get("data") or []]
        if not data:
            raise CompileError("Transpose In-DB: choose the data fields to transpose.")
        kcols = "".join(f"{iq(k)}, " for k in keys)
        parts = [f"SELECT {kcols}'{d.replace(chr(39), chr(39) * 2)}' AS {iq('Name')}, "
                 f"CAST({iq(d)} AS VARCHAR(4000)) AS {iq('Value')} FROM ({up}) _t{i}" for i, d in enumerate(data)]
        return " UNION ALL ".join(parts), cid

    if tool in ("velocity.indb.stream", "velocity.indb.write"):
        return upstream()

    raise CompileError(f"Unsupported In-DB tool: {tool}")


def register_indb(c: duckdb.DuckDBPyConnection, workflow: dict, target: str, schema_only: bool = False) -> None:
    """Materialize the In-DB frontier nodes the compiled plan will reference:
    walk upstream from the target; the FIRST In-DB node on each path is executed
    remotely (full pushdown SQL) and registered as temp view indbout_<id>.
    schema_only=True wraps in LIMIT 0 for instant column fetches."""
    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])
    if not any(n.get("toolId", "").startswith("velocity.indb.") for n in nodes.values()):
        return
    frontier: set[str] = set()
    seen: set[str] = set()
    stack = [target]
    while stack:
        nid = stack.pop()
        if nid in seen or nid not in nodes:
            continue
        seen.add(nid)
        if nodes[nid].get("toolId", "").startswith("velocity.indb."):
            frontier.add(nid)
            continue  # remote chain handles everything upstream of here
        stack.extend(e["source"] for e in edges if e["target"] == nid)
    ctx = {"c": c, "workflow": workflow}
    for nid in frontier:
        sql, cid = _indb_compose(nid, nodes, edges, ctx)
        if schema_only:
            sql = f"SELECT * FROM ({sql}) _z LIMIT 0"
        try:
            arr = connectors.read_sql(CONNS[cid], sql)
        except connectors.ConnError as e:
            raise CompileError(f"In-DB query failed on the database: {e}") from e
        c.register(safe_ident("indbout_", nid), arr)


def register_makegroups(c: duckdb.DuckDBPyConnection, workflow: dict) -> None:
    """Materialize each Make Group node's output as a temp view `mgout_<id>` using
    union-find (avoids the O(N^2) SQL transitive-closure that hangs on dense graphs)."""
    import pyarrow as pa

    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    wf_edges = workflow.get("edges", [])
    mg_ids = [nid for nid, n in nodes.items() if n.get("toolId") == "velocity.makegroup"]
    if not mg_ids:
        return
    resolve = lambda s: view_name(s.replace("upload:", ""))  # noqa: E731
    pending = list(mg_ids)
    for _ in range(len(pending) + 1):  # multiple passes so chained make-groups resolve in order
        progressed = False
        still: list[str] = []
        for nid in pending:
            cfg = nodes[nid].get("config", {}) or {}
            k1, k2 = cfg.get("key1"), cfg.get("key2")
            ins = [e for e in wf_edges if e["target"] == nid]
            out_name, map_name = mg_names(nid)  # sanitized (node ids may contain hyphens)
            try:
                if not ins:
                    raise CompileError("Make Group has no input")
                src = ins[0]
                inp_sql = compile_workflow(workflow, src["source"], src["sourceAnchor"], resolve, probe=_make_probe(c))
                if not k1 or not k2:
                    c.execute(f'CREATE OR REPLACE TEMP VIEW "{out_name}" AS SELECT *, NULL AS "GroupID" FROM ({inp_sql})')
                    progressed = True
                    continue
                qk1, qk2 = k1.replace('"', '""'), k2.replace('"', '""')
                pairs = c.execute(
                    f'SELECT DISTINCT CAST("{qk1}" AS VARCHAR) a, CAST("{qk2}" AS VARCHAR) b '
                    f'FROM ({inp_sql}) WHERE "{qk1}" IS NOT NULL AND "{qk2}" IS NOT NULL'
                ).fetchall()
                comp = _union_find([(a, b) for a, b in pairs])
                mode = (cfg.get("output") or "tag").lower()
                if mode == "mapping":
                    # Alteryx-native output: one row per distinct key value, columns Group + Key,
                    # Group = the component's min-member value (singletons map to themselves).
                    vals = c.execute(
                        f'SELECT DISTINCT v FROM ('
                        f'SELECT CAST("{qk1}" AS VARCHAR) v FROM ({inp_sql}) WHERE "{qk1}" IS NOT NULL '
                        f'UNION SELECT CAST("{qk2}" AS VARCHAR) FROM ({inp_sql}) WHERE "{qk2}" IS NOT NULL)'
                    ).fetchall()
                    keys = [r[0] for r in vals]
                    mp = pa.table({"Group": pa.array([comp.get(k, k) for k in keys], pa.string()),
                                   "Key": pa.array(keys, pa.string())})
                    c.register(map_name, mp)
                    c.execute(f'CREATE OR REPLACE TEMP VIEW "{out_name}" AS SELECT "Group", "Key" FROM {map_name} ORDER BY "Group", "Key"')
                    progressed = True
                    continue
                nodes_arr = list(comp.keys())
                mp = pa.table({"__node": pa.array(nodes_arr, pa.string()),
                               "__root": pa.array([comp[n] for n in nodes_arr], pa.string())})
                c.register(map_name, mp)
                # Default "tag" mode: GroupID = dense sequential integer (1..K),
                # GroupSize = rows per group, both surfaced as the FIRST columns.
                c.execute(
                    f'CREATE OR REPLACE TEMP VIEW "{out_name}" AS '
                    f'SELECT dense_rank() OVER (ORDER BY __lbl) AS "GroupID", '
                    f'count(*) OVER (PARTITION BY __lbl) AS "GroupSize", '
                    f'base.* EXCLUDE (__lbl) '
                    f'FROM (SELECT s.*, COALESCE(m1.__root, m2.__root, CAST(s."{qk1}" AS VARCHAR), '
                    f'CAST(s."{qk2}" AS VARCHAR), \'r\' || CAST(row_number() OVER () AS VARCHAR)) AS __lbl '
                    f'FROM ({inp_sql}) s '
                    f'LEFT JOIN {map_name} m1 ON m1.__node = CAST(s."{qk1}" AS VARCHAR) '
                    f'LEFT JOIN {map_name} m2 ON m2.__node = CAST(s."{qk2}" AS VARCHAR)) base'
                )
                progressed = True
            except Exception:  # noqa: BLE001 - likely depends on another make-group not yet built
                still.append(nid)
        pending = still
        if not pending or not progressed:
            break


# ----------------------------- predictive ------------------------------
PRED_MODEL_KINDS = {
    "velocity.linreg": "linreg", "velocity.logreg": "logreg", "velocity.dtree": "dtree",
    "velocity.rforest": "rforest", "velocity.gbm": "gbm",
}
TS_MODEL_KINDS = {"velocity.ets": "ets", "velocity.arima": "arima"}
PRED_TOOLS = set(PRED_MODEL_KINDS) | set(TS_MODEL_KINDS) | {
    "velocity.score", "velocity.tsforecast",
    "velocity.crossval", "velocity.modelcompare", "velocity.tscompare",
}
MODELS_DIR = DATA_DIR / "models"


def _model_label(tool_id: str, node_id: str) -> str:
    """Display label for a model in comparison outputs: kind + node-id suffix."""
    kind = tool_id.split(".")[-1]
    return f"{kind}_{safe_ident('', node_id)[-4:]}"


def _pred_sig(c: duckdb.DuckDBPyConnection, workflow: dict, inp_sql: str) -> str:
    """Cache signature for a trained model: the upstream SQL plus size+mtime of every
    referenced dataset file — retrain whenever the data or the pipeline changes."""
    stamps = []
    for dsid in sorted(_wf_ids(workflow)):
        meta = CATALOG.get(dsid) or {}
        try:
            st = Path(meta.get("parquet", "")).stat()
            stamps.append(f"{dsid}:{st.st_size}:{int(st.st_mtime)}")
        except OSError:
            stamps.append(dsid)
    return inp_sql + "||" + ",".join(stamps)


CODE_MSGS: dict = {}  # (connection id, node id) -> messages of a Python / R / Run Command run


def register_code_tools(c: duckdb.DuckDBPyConnection, workflow: dict, target: str, user: "dict | None") -> None:
    """Run the Python / R / Run Command tools upstream of `target` (inclusive), upstream
    ones first, and register each output as view codeout_<id>_<n>. Policy-gated: see
    codetools.py. A tool already run on this connection is not run again."""
    import pyarrow as pa
    from . import codetools
    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])
    if not any(n.get("toolId") in codetools.CODE_TOOLS for n in nodes.values()):
        return
    order: list[str] = []
    seen: set[str] = set()

    def visit(nid: str) -> None:  # post-order: a code tool after every code tool feeding it
        if nid in seen or nid not in nodes:
            return
        seen.add(nid)
        for e in edges:
            if e["target"] == nid:
                visit(e["source"])
        if nodes[nid].get("toolId") in codetools.CODE_TOOLS:
            order.append(nid)
    visit(target)
    for nid in order:
        try:  # already run on THIS connection (ids of closed connections get reused, so ask it)
            c.execute(f"SELECT 1 FROM {safe_ident('codeout_', nid)}_1 LIMIT 0")
            continue
        except Exception:  # noqa: BLE001
            pass
        node = nodes[nid]
        tool, cfg = node["toolId"], node.get("config") or {}
        if cfg.get("disabled"):
            continue
        try:
            codetools.check_allowed(tool, user)
        except codetools.ToolBlocked as e:
            raise CompileError(str(e)) from None
        ins = [e for e in edges if e["target"] == nid]
        tables = {}
        for k, e in enumerate(ins, 1):
            sql = compile_workflow(workflow, e["source"], e["sourceAnchor"],
                                   lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c))
            tables[e.get("name") or f"#{k}"] = c.execute(f"SELECT * FROM ({sql}) _ct").arrow()
        if tool == "velocity.python":
            outs, msgs = codetools.run_python(cfg.get("script") or "", tables)
        elif tool == "velocity.r":
            outs, msgs = codetools.run_r(cfg.get("script") or "", tables)
        else:
            outs, msgs = codetools.run_command(cfg, next(iter(tables.values()), None))
        if len(CODE_MSGS) > 2000:  # ponytail: bounded; only the latest run's messages matter
            CODE_MSGS.clear()
        CODE_MSGS[(id(c), nid)] = msgs
        if any(m["level"] == "error" for m in msgs) and not outs:
            raise CompileError(next(m["text"] for m in msgs if m["level"] == "error"))
        for n in range(1, 6):
            tbl = outs[n] if n in outs else pa.table({"(no data)": pa.array([], pa.string())})
            c.register(f"{safe_ident('codeout_', nid)}_{n}", tbl)


def register_predictive(c: duckdb.DuckDBPyConnection, workflow: dict, target: str) -> None:
    register_code_tools(c, workflow, target, CURRENT_USER.get())
    _register_predictive(c, workflow, target)


def _register_predictive(c: duckdb.DuckDBPyConnection, workflow: dict, target: str) -> None:
    """Materialize predictive/time-series nodes reachable upstream of `target` (like
    register_indb): train (or load cached) models, then register temp views
    pdout_<sid>_model / _report (model tools) and pdout_<sid>_output (Score /
    TS Forecast). Models cached on disk keyed by (upstream SQL + data stamps + config)."""
    import pyarrow as pa
    from . import predictive as P

    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])
    if not any(n.get("toolId") in PRED_TOOLS for n in nodes.values()):
        return

    # predictive nodes reachable upstream of the target (inclusive)
    wanted: set[str] = set()
    seen: set[str] = set()
    stack = [target]
    while stack:
        nid = stack.pop()
        if nid in seen or nid not in nodes:
            continue
        seen.add(nid)
        if nodes[nid].get("toolId") in PRED_TOOLS:
            wanted.add(nid)
        stack.extend(e["source"] for e in edges if e["target"] == nid)
    if not wanted:
        return

    # topological order among predictive nodes (Score depends on its model node)
    def _upstream_preds(nid: str) -> set[str]:
        out: set[str] = set()
        st = [e["source"] for e in edges if e["target"] == nid]
        vis: set[str] = set()
        while st:
            u = st.pop()
            if u in vis or u not in nodes:
                continue
            vis.add(u)
            if nodes[u].get("toolId") in PRED_TOOLS:
                out.add(u)
                continue
            st.extend(e["source"] for e in edges if e["target"] == u)
        return out

    deps = {nid: _upstream_preds(nid) & wanted for nid in wanted}
    order: list[str] = []
    while deps:
        ready = [nid for nid, d in deps.items() if not (d - set(order))]
        if not ready:
            raise CompileError("Predictive tools form a cycle — check the connections.")
        for nid in sorted(ready):
            order.append(nid)
            del deps[nid]

    resolve = lambda s: view_name(s.replace("upload:", ""))  # noqa: E731
    bundles: dict[str, dict] = {}  # node id -> trained bundle (this request)

    def _bundle_for(nid: str) -> dict:
        if nid in bundles:
            return bundles[nid]
        raise CompileError("Connect a model tool (its O anchor) to the model input.")

    def _input_edge(nid: str, anchor: str):
        for e in edges:
            if e["target"] == nid and e.get("targetAnchor", "input") == anchor:
                return e
        return None

    def _fetch_df(src_edge) -> "tuple[Any, str]":
        inp_sql = compile_workflow(workflow, src_edge["source"], src_edge["sourceAnchor"],
                                   resolve, probe=_make_probe(c))
        return c.execute(f"SELECT * FROM ({inp_sql}) _p").df(), inp_sql

    def _reg(name: str, rows: list[dict]) -> None:
        if rows:
            # arrow rejects mixed-type columns (e.g. a report with 'Model: ARIMA(1,1,1)'
            # alongside numeric stats) — stringify only columns that mix str with numbers
            keys = {k for r in rows for k in r}
            for k in keys:
                types = {type(r[k]) for r in rows if k in r and r[k] is not None}
                if len(types) > 1 and str in types:
                    for r in rows:
                        if k in r and r[k] is not None and not isinstance(r[k], str):
                            v = r[k]
                            r[k] = f"{v:g}" if isinstance(v, float) else str(v)
            tbl = pa.Table.from_pylist(rows)
        else:
            tbl = pa.table({"Message": pa.array(["(no output)"], pa.string())})
        c.register(name, tbl)

    for nid in order:
        node = nodes[nid]
        tool = node.get("toolId", "")
        cfg = node.get("config", {}) or {}
        sid = safe_ident("pd_", nid)

        if tool in PRED_MODEL_KINDS or tool in TS_MODEL_KINDS:
            edge = _input_edge(nid, "input")
            if not edge:
                raise CompileError(f"{tool.split('.')[-1]}: connect training data to the input.")
            df, inp_sql = _fetch_df(edge)
            key = P.bundle_key(_pred_sig(c, workflow, inp_sql), cfg)
            bundle = P.load_bundle(MODELS_DIR, key)
            if bundle is None:
                try:
                    if tool in PRED_MODEL_KINDS:
                        bundle = P.train_model(PRED_MODEL_KINDS[tool], df, cfg)
                    else:
                        bundle = P.train_ts(TS_MODEL_KINDS[tool], df, cfg)
                except ValueError as e:
                    raise CompileError(str(e)) from e
                P.save_bundle(MODELS_DIR, key, bundle)
            bundles[nid] = bundle
            _reg(f"{sid}_model", bundle["summary"])
            _reg(f"{sid}_report", bundle["report"])

        elif tool == "velocity.score":
            medge, dedge = _input_edge(nid, "model"), _input_edge(nid, "data")
            if not medge:
                raise CompileError("Score: connect a model tool's O anchor to the M input.")
            if not dedge:
                raise CompileError("Score: connect the data to score to the D input.")
            bundle = bundles.get(medge["source"]) or _bundle_for(medge["source"])
            df, _ = _fetch_df(dedge)
            try:
                scored = P.score_data(bundle, df, prefix=(cfg.get("prefix") or "Score").strip() or "Score")
            except ValueError as e:
                raise CompileError(str(e)) from e
            c.register(f"{sid}_output", pa.Table.from_pandas(scored, preserve_index=False))

        elif tool == "velocity.tsforecast":
            medge = _input_edge(nid, "model")
            if not medge:
                raise CompileError("TS Forecast: connect an ETS or ARIMA tool's O anchor to the model input.")
            bundle = bundles.get(medge["source"]) or _bundle_for(medge["source"])
            if bundle["meta"].get("kind") not in ("ets", "arima"):
                raise CompileError("TS Forecast needs an ETS or ARIMA model as input (not a predictive model).")
            _reg(f"{sid}_output", P.ts_forecast(bundle, cfg))

        elif tool == "velocity.crossval":
            medges = [e for e in edges if e["target"] == nid and e.get("targetAnchor") == "model"]
            dedge = _input_edge(nid, "data")
            if not medges:
                raise CompileError("Cross-Validation: connect one or more model tools to the M input.")
            if not dedge:
                raise CompileError("Cross-Validation: connect the training data to the D input.")
            models = []
            for e in medges:
                src = nodes.get(e["source"]) or {}
                tid = src.get("toolId", "")
                if tid not in PRED_MODEL_KINDS:
                    raise CompileError("Cross-Validation takes predictive model tools (use TS Compare for time series).")
                models.append((_model_label(tid, e["source"]), PRED_MODEL_KINDS[tid], src.get("config") or {}))
            df, _ = _fetch_df(dedge)
            try:
                pred_rows, fit_rows = P.cross_validate(models, df, cfg)
            except ValueError as e:
                raise CompileError(str(e)) from e
            _reg(f"{sid}_data", pred_rows)
            _reg(f"{sid}_fits", fit_rows)

        elif tool == "velocity.modelcompare":
            medges = [e for e in edges if e["target"] == nid and e.get("targetAnchor") == "model"]
            dedge = _input_edge(nid, "data")
            if not medges:
                raise CompileError("Model Comparison: connect model tools' O anchors to the M input.")
            if not dedge:
                raise CompileError("Model Comparison: connect the holdout data to the D input.")
            named = [(_model_label(nodes.get(e["source"], {}).get("toolId", "model"), e["source"]),
                      bundles.get(e["source"]) or _bundle_for(e["source"])) for e in medges]
            df, _ = _fetch_df(dedge)
            try:
                err_rows, pred_rows = P.compare_models(named, df, cfg)
            except ValueError as e:
                raise CompileError(str(e)) from e
            _reg(f"{sid}_errors", err_rows)
            _reg(f"{sid}_preds", pred_rows)

        elif tool == "velocity.tscompare":
            medges = [e for e in edges if e["target"] == nid and e.get("targetAnchor") == "model"]
            dedge = _input_edge(nid, "data")
            if not medges:
                raise CompileError("TS Compare: connect ETS or ARIMA tools' O anchors to the M input.")
            if not dedge:
                raise CompileError("TS Compare: connect the holdout data (actual values) to the D input.")
            named = [(_model_label(nodes.get(e["source"], {}).get("toolId", "model"), e["source"]),
                      bundles.get(e["source"]) or _bundle_for(e["source"])) for e in medges]
            df, _ = _fetch_df(dedge)
            try:
                stat_rows, detail_rows = P.ts_compare(named, df)
            except ValueError as e:
                raise CompileError(str(e)) from e
            _reg(f"{sid}_output", stat_rows)
            _reg(f"{sid}_detail", detail_rows)


# ------------------------------- ingest --------------------------------
def _describe(c: duckdb.DuckDBPyConnection, rel: str) -> list[dict[str, str]]:
    rows = c.execute(f"DESCRIBE SELECT * FROM {rel}").fetchall()
    return [{"name": r[0], "type": _simple_type(r[1])} for r in rows]


def _simple_type(t: str) -> str:
    t = t.upper()
    if "INT" in t:
        return "int"
    if any(x in t for x in ("DECIMAL", "DOUBLE", "FLOAT", "REAL", "NUMERIC")):
        return "float"
    if "BOOL" in t:
        return "bool"
    if "TIMESTAMP" in t or "DATETIME" in t:
        return "datetime"
    if "DATE" in t:
        return "date"
    return "string"


def _sniff_text(sample: str) -> tuple[str, int]:
    """Return (delimiter, header_row_index) for a delimited text sample."""
    sample = sample.lstrip("﻿")
    lines = [ln for ln in sample.split("\n")]
    probe = [ln for ln in lines[:40] if ln.strip() != ""][:25]
    best_delim, best_score = ",", -1.0
    for d in ("\t", ",", ";", "|"):
        counts = [ln.count(d) + 1 for ln in probe]
        if not counts:
            continue
        counts_sorted = sorted(counts)
        mode = counts_sorted[len(counts_sorted) // 2]
        if mode < 2:
            continue
        consistent = sum(1 for c in counts if c == mode) / len(counts)
        score = mode * consistent
        if score > best_score:
            best_score, best_delim = score, d

    def is_label(tok: str) -> bool:
        t = tok.strip().strip('"')
        if t == "":
            return False
        try:
            float(t.replace(",", ""))
            return False
        except ValueError:
            return True

    # DuckDB already ignores blank leading lines, so `skip` must count only
    # NON-EMPTY lines that appear before the real header (e.g. title rows).
    non_empty = [ln for ln in lines if ln.strip() != ""]
    skip = 0
    for ln in non_empty[:20]:
        toks = ln.split(best_delim)
        ne = sum(1 for t in toks if t.strip() != "")
        lab = sum(1 for t in toks if is_label(t))
        if ne >= 2 and lab / ne >= 0.6:
            break
        skip += 1
    else:
        skip = 0
    return best_delim, skip


def ingest_tabular(
    src_path: Path,
    parquet_path: Path,
    first_row_header: bool | None = None,
    start_line: int = 1,
) -> None:
    """CSV/TSV/TXT/JSON/Parquet -> Parquet via DuckDB.

    first_row_header=None / start_line=1 -> auto-detect everything (default).
    Otherwise, honor the explicit header flag and start line for delimited text.
    """
    ext = src_path.suffix.lower()
    if ext == ".yxdb":  # Alteryx Database File — Alteryx types map to native Parquet types
        import pyarrow.parquet as pq
        from . import yxdb
        pq.write_table(yxdb.to_arrow(str(src_path)), str(parquet_path))
        return
    c = con()
    p = src_path.as_posix()
    proj = "*"
    if ext in (".parquet", ".pq"):
        reader = f"read_parquet('{p}')"
    elif ext in (".json", ".ndjson", ".jsonl"):
        reader = f"read_json_auto('{p}')"
    elif first_row_header is None and int(start_line or 1) <= 1:
        with src_path.open("r", encoding="utf-8", errors="ignore") as f:
            sample = f.read(262144)
        delim, skip = _sniff_text(sample)
        reader = (
            f"read_csv('{p}', delim='{delim}', header=true, skip={skip}, "
            "sample_size=-1, ignore_errors=true, null_padding=true, all_varchar=false)"
        )
    else:
        # explicit read options
        with src_path.open("r", encoding="utf-8", errors="ignore") as f:
            sample = f.read(262144)
        delim, _ = _sniff_text(sample)
        hdr = "true" if (first_row_header is None or first_row_header) else "false"
        skip = max(0, int(start_line or 1) - 1)
        reader = (
            f"read_csv('{p}', delim='{delim}', header={hdr}, skip={skip}, "
            "sample_size=-1, ignore_errors=true, null_padding=true, all_varchar=false)"
        )
        if hdr == "false":
            # DuckDB names headerless columns column0..; rename to F1..Fn (Alteryx-style)
            desc = c.execute(f"SELECT * FROM {reader} LIMIT 0").description
            proj = ", ".join(f'"{d[0]}" AS "F{i + 1}"' for i, d in enumerate(desc))
    c.execute(f"COPY (SELECT {proj} FROM {reader}) TO '{parquet_path.as_posix()}' (FORMAT parquet)")
    c.close()


def excel_sheet_names(src_path: Path) -> list[str]:
    """List the sheet/tab names in a workbook (in workbook order)."""
    from python_calamine import CalamineWorkbook
    return list(CalamineWorkbook.from_path(str(src_path)).sheet_names)


def _dedupe_names(raw_names: list[str]) -> list[str]:
    names, seen = [], {}
    for i, nm in enumerate(raw_names):
        nm = (nm or "").strip() or f"Column {i + 1}"
        if nm in seen:
            seen[nm] += 1
            nm = f"{nm} {seen[nm]}"
        else:
            seen[nm] = 1
        names.append(nm)
    return names


def _xlsx_sheet_stats(src_path: Path) -> "dict[str, tuple[int, int]] | None":
    """Per-sheet (used-range rows, compressed bytes) read from the xlsx ZIP
    structure — the <dimension> header of each sheet XML plus the central
    directory — WITHOUT parsing any cells (~ms even on 200MB books).

    Returns None when the file is not a readable xlsx zip (legacy OLE .xls)
    or the layout is unexpected; callers then fall back to parse-counting.
    """
    import re
    import zipfile
    from xml.etree import ElementTree as ET

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    try:
        with zipfile.ZipFile(str(src_path)) as z:
            wbx = ET.fromstring(z.read("xl/workbook.xml"))
            rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            rid2tgt = {rel.get("Id"): rel.get("Target") or ""
                       for rel in rels if local(rel.tag) == "Relationship"}
            sizes = {i.filename: i.compress_size for i in z.infolist()}
            out: dict[str, tuple[int, int]] = {}
            for el in wbx.iter():
                if local(el.tag) != "sheet":
                    continue
                name = el.get("name")
                rid = next((v for k, v in el.attrib.items() if local(k) == "id"), None)
                tgt = rid2tgt.get(rid, "")
                tgt = tgt.lstrip("/") if tgt.startswith("/") else (
                    tgt if tgt.startswith("xl/") else f"xl/{tgt}")
                rows = 0
                if tgt in sizes:
                    with z.open(tgt) as f:
                        head = f.read(4096).decode("utf-8", "ignore")
                    m = re.search(r'<dimension ref="[A-Z]+(\d+)(?::[A-Z]+(\d+))?"', head)
                    if m:
                        rows = int(m.group(2) or m.group(1))
                if name:
                    out[name] = (rows, sizes.get(tgt, 0))
            return out or None
    except Exception:  # noqa: BLE001 - any structural surprise -> fallback path
        return None


def _xlsx_error_cells(src_path: Path, sheet_name: str) -> "dict[tuple[int, int], str]":
    """(row, col) -> error text ('#N/A', '#DIV/0!', ...) for one sheet, 0-based
    absolute coordinates. Alteryx reads an Excel error cell as its text — a
    ParentCode of #N/A stays '#N/A' all the way to the output — while calamine
    hands us ''. Only the cells are scanned (a book with none costs one find())."""
    import re
    import zipfile
    from xml.etree import ElementTree as ET

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    def col_of(ref: str) -> int:
        n = 0
        for ch in ref:
            if ch.isalpha():
                n = n * 26 + (ord(ch.upper()) - 64)
            else:
                break
        return n - 1

    out: dict[tuple[int, int], str] = {}
    try:
        with zipfile.ZipFile(str(src_path)) as z:
            wbx = ET.fromstring(z.read("xl/workbook.xml"))
            rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
            rid2tgt = {rel.get("Id"): rel.get("Target") or ""
                       for rel in rels if local(rel.tag) == "Relationship"}
            tgt = None
            for el in wbx.iter():
                if local(el.tag) == "sheet" and el.get("name") == sheet_name:
                    rid = next((v for k, v in el.attrib.items() if local(k) == "id"), None)
                    t = rid2tgt.get(rid, "")
                    tgt = t.lstrip("/") if t.startswith("/") else (t if t.startswith("xl/") else f"xl/{t}")
            if not tgt or tgt not in z.namelist():
                return out
            raw = z.read(tgt)
            if b't="e"' not in raw:
                return out
            pat = rb'<c r="([A-Z]+)(\d+)"[^>]*\bt="e"[^>]*>(?:<f>.*?</f>|<f[^>]*/>)?<v>([^<]*)</v>'
            for m in re.finditer(pat, raw, re.S):
                out[(int(m.group(2)) - 1, col_of(m.group(1).decode()))] = \
                    m.group(3).decode("utf-8", "ignore")
    except Exception:  # noqa: BLE001 - not an xlsx zip / odd layout: no error cells
        return {}
    return out


def ingest_excel(
    src_path: Path,
    parquet_path: Path,
    sheet: str | None = None,
    first_row_header: bool | None = None,
    start_line: int = 1,
) -> list[str]:
    """Excel -> Parquet. Returns the workbook's sheet names.

    sheet=None            -> auto-pick the sheet with the most rows.
    first_row_header=None  -> auto-detect the header row (may not be row 1).
    first_row_header set   -> explicit mode: honor start_line and the header flag.
    """
    from python_calamine import CalamineWorkbook
    import pyarrow as pa
    import pyarrow.parquet as pq

    wb = CalamineWorkbook.from_path(str(src_path))
    sheet_names = list(wb.sheet_names)

    if sheet:
        if sheet not in sheet_names:
            raise ValueError(
                f"Sheet '{sheet}' not found. Available sheets: {', '.join(sheet_names)}"
            )
        chosen = sheet
    else:
        # Biggest-sheet auto-pick WITHOUT parsing cells. The old loop parsed every
        # sheet (then the winner again) — measured at ~70% of ingest time on
        # multi-sheet books. Zip metadata gives exact used-range rows in ~2ms.
        est = _xlsx_sheet_stats(src_path)
        if est and set(sheet_names) <= set(est):
            if all(est[nm][0] > 0 for nm in sheet_names):
                chosen = max(sheet_names, key=lambda nm: est[nm][0])
            else:
                # some sheet lacks a <dimension> header -> rank all by compressed
                # size (strongly correlated with cell count) instead of mixing scales
                chosen = max(sheet_names, key=lambda nm: est[nm][1])
        else:
            # legacy OLE .xls / unexpected zip layout: parse-count fallback
            # (total_height skips the Python cell conversion the old loop paid)
            best_rows, chosen = -1, sheet_names[0]
            for name in sheet_names:
                n = wb.get_sheet_by_name(name).total_height or 0
                if n > best_rows:
                    best_rows, chosen = n, name

    sheet_obj = wb.get_sheet_by_name(chosen)
    data = sheet_obj.to_python()
    errs = _xlsx_error_cells(src_path, chosen)
    if errs:
        # calamine trims leading empty rows/cols, so shift absolute refs by start
        r0, c0 = (sheet_obj.start or (0, 0))
        data = [list(r) for r in data]
        for (er, ec), txt in errs.items():
            rr, cc = er - r0, ec - c0
            if 0 <= rr < len(data) and cc >= 0:
                row = data[rr]
                while len(row) <= cc:
                    row.append("")
                row[cc] = txt or "#N/A"
    # blank-row filter; equivalent to `any(str(x).strip() != "" for x in r)` but
    # without a str() call per cell (non-strings incl. None never stringify blank)
    rows = [r for r in data if any(not isinstance(x, str) or x.strip() for x in r)]
    if not rows:
        raise ValueError(f"Sheet '{chosen}' has no data")

    def is_label(x: Any) -> bool:
        if x is None or isinstance(x, (int, float, bool)):
            return False
        s = str(x).strip()
        if s == "":
            return False
        try:
            float(s.replace(",", ""))
            return False
        except ValueError:
            return True

    if first_row_header is None:
        # auto: detect the header row within the first dozen rows
        header_idx = -1
        for i, r in enumerate(rows[:12]):
            ne = sum(1 for x in r if str(x).strip() != "")
            lab = sum(1 for x in r if is_label(x))
            if ne >= 2 and lab / ne >= 0.6:
                header_idx = i
                break
        if header_idx == -1:
            header_idx = 0
        header_row = rows[header_idx]
        data_rows = rows[header_idx + 1:]
        width = max((len(r) for r in rows[header_idx:]), default=0)
        raw_names = [
            str(header_row[i]).strip() if i < len(header_row) and header_row[i] is not None else ""
            for i in range(width)
        ]
    else:
        # explicit: skip to start_line, then treat (or not) the first row as header
        start = max(0, int(start_line or 1) - 1)
        rows = rows[start:]
        if not rows:
            raise ValueError(f"No rows left after start line {start_line}")
        width = max((len(r) for r in rows), default=0)
        if first_row_header:
            header_row = rows[0]
            data_rows = rows[1:]
            raw_names = [
                str(header_row[i]).strip() if i < len(header_row) and header_row[i] is not None else ""
                for i in range(width)
            ]
        else:
            data_rows = rows
            raw_names = [f"F{i + 1}" for i in range(width)]

    # Excel headers authored on Windows carry \r\n inside the cell; Alteryx (and
    # openpyxl) normalise those to \n, and the .yxmd formulas reference the
    # column as [Reward\nTotal]. Without this, every multi-line header in the
    # D'Decor workbooks fails to bind.
    raw_names = [n.replace("\r\n", "\n").replace("\r", "\n") for n in raw_names]
    names = _dedupe_names(raw_names)

    cols: list[list[Any]] = [[] for _ in range(width)]
    for r in data_rows:
        for i in range(width):
            v = r[i] if i < len(r) else None
            # A blank Excel cell reads as Null in Alteryx; calamine hands us ''.
            if isinstance(v, str):
                if v == "":
                    v = None
                elif "\r" in v:
                    # XML line-ending normalisation: a conformant parser (Excel,
                    # Alteryx, openpyxl) reads raw CR/CRLF in sharedStrings as
                    # \n; calamine keeps the raw bytes. Same rule as headers.
                    v = v.replace("\r\n", "\n").replace("\r", "\n")
            cols[i].append(v)

    # Excel error cells: Alteryx carries the text ('#N/A') through a TEXT field
    # (the SM consignee mapping's ParentCode reaches the output as '#N/A'), but
    # in a column that is otherwise numeric an error is just a missing value —
    # keeping the text there would turn the whole column into strings.
    _ERR = {"#N/A", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#NULL!", "#GETTING_DATA"}
    if errs:
        for i in range(width):
            col = cols[i]
            if not any(isinstance(v, str) and v in _ERR for v in col):
                continue
            if not any(isinstance(v, str) and v not in _ERR for v in col):
                cols[i] = [None if (isinstance(v, str) and v in _ERR) else v for v in col]
    arrays = []
    for i in range(width):
        try:
            arrays.append(pa.array(cols[i]))
        except (pa.ArrowInvalid, pa.ArrowTypeError):
            def _s(v):
                if v is None:
                    return None
                if isinstance(v, float) and v.is_integer():
                    return str(int(v))          # Alteryx shows 0, not 0.0
                return str(v)
            arrays.append(pa.array([_s(v) for v in cols[i]]))
    table = pa.table(arrays, names=names)
    pq.write_table(table, str(parquet_path))
    return sheet_names


class DatasetInfo(BaseModel):
    id: str
    name: str
    rows: int
    columns: list[dict[str, str]]
    kind: str = ""                       # "excel" | "tabular" | ""
    sheets: list[str] = []               # workbook sheet names (Excel only)
    opts: dict[str, Any] = {}            # active read options {sheet, firstRowHeader, startLine}


def _dataset_info(dsid: str, v: dict[str, Any]) -> DatasetInfo:
    return DatasetInfo(
        id=dsid, name=v["name"], rows=v["rows"], columns=v["columns"],
        kind=v.get("kind", ""), sheets=v.get("sheets", []),
        opts=v.get("opts", {}),
    )


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "datasets": len(CATALOG)}


@app.get("/api/datasets")
def list_datasets(request: Request) -> list[DatasetInfo]:
    mine = security.visible_datasets(_user(request))
    return [_dataset_info(k, v) for k, v in CATALOG.items()
            if mine is None or k in mine]


@app.post("/api/import/yxmd")
async def import_yxmd(file: UploadFile = File(...),
                      macros: list[UploadFile] = File(default=[])) -> dict[str, Any]:
    """Import an Alteryx Designer workflow (.yxmd) as a Velocity workflow.

    Returns the translated graph plus `issues` (what could not be represented)
    and `unresolvedInputs` (file-backed tools whose original path must be bound
    to an uploaded dataset before the workflow can run)."""
    from . import yxmd
    raw = await file.read()
    try:
        mac = {m.filename: await m.read() for m in (macros or []) if m.filename}
        wf = yxmd.convert(raw, mac)
    except yxmd.UnsafeDocument as e:
        raise HTTPException(400, str(e)) from e
    except ET.ParseError as e:
        raise HTTPException(400, f"Not a readable Alteryx workflow: {e}") from e
    wf["name"] = (file.filename or "imported").rsplit(".", 1)[0]
    return wf


_DATA_EXT = (".csv", ".tsv", ".txt", ".tab", ".psv", ".json", ".ndjson", ".jsonl", ".parquet", ".pq",
             ".xlsx", ".xlsm", ".xlsb", ".xls", ".ods", ".yxdb", ".dat", ".asc", ".log")


def _unwrap_archive(raw: Path) -> Path:
    """Designer's zip / gzip support: read the data file inside the archive.
    A .zip holding several data files uses the first (by name), as Designer
    lists them; .gz is decompressed in place."""
    import gzip
    import zipfile
    name = raw.name.lower()
    if name.endswith(".zip") and zipfile.is_zipfile(raw):
        with zipfile.ZipFile(raw) as z:
            members = sorted(m for m in z.namelist()
                             if m.lower().endswith(_DATA_EXT) and not m.endswith("/") and "__MACOSX" not in m)
            if not members:
                raise HTTPException(400, "The zip holds no readable data file.")
            inner = raw.with_name(raw.stem + "__" + Path(members[0]).name)
            with z.open(members[0]) as src, inner.open("wb") as dst:  # never extract by path: zip-slip safe
                shutil.copyfileobj(src, dst)
        return inner
    if name.endswith(".gz"):
        inner = raw.with_name(raw.name[:-3])
        with gzip.open(raw, "rb") as src, inner.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        return inner
    return raw


@app.post("/api/datasets", response_model=DatasetInfo)
async def upload_dataset(request: Request, file: UploadFile = File(...)) -> DatasetInfo:
    dsid = uuid.uuid4().hex[:12]
    name = file.filename or f"dataset-{dsid}"
    raw = UPLOAD_DIR / f"{dsid}_{name}"
    with raw.open("wb") as f:
        shutil.copyfileobj(file.file, f)
    parquet = PARQUET_DIR / f"{dsid}.parquet"
    raw = _unwrap_archive(raw)
    # Route by CONTENT, not extension: many ERP "xls" files are really TSV/HTML.
    with raw.open("rb") as fh:
        magic = fh.read(8)
    is_zip = magic[:2] == b"PK"                       # real .xlsx / .ods
    is_ole = magic[:4] == b"\xd0\xcf\x11\xe0"          # real legacy .xls (BIFF)
    kind = "excel" if (is_zip or is_ole) else "tabular"
    sheets: list[str] = []
    try:
        if kind == "excel":
            sheets = ingest_excel(raw, parquet)
        else:
            ingest_tabular(raw, parquet)
    except Exception as e:  # noqa: BLE001
        # last-resort fallback: try the other path
        try:
            if kind == "excel":
                ingest_tabular(raw, parquet)
                kind, sheets = "tabular", []
            else:
                sheets = ingest_excel(raw, parquet)
                kind = "excel"
        except Exception:  # noqa: BLE001
            raise HTTPException(400, f"Could not ingest file: {e}") from e

    c = con()
    c.execute(f"CREATE OR REPLACE VIEW ds_{dsid} AS SELECT * FROM read_parquet('{parquet.as_posix()}')")
    cols = _describe(c, f"ds_{dsid}")
    rows = c.execute(f"SELECT count(*) FROM ds_{dsid}").fetchone()[0]
    c.close()

    CATALOG[dsid] = {
        "name": name, "parquet": str(parquet), "rows": rows, "columns": cols,
        "raw": str(raw), "kind": kind, "sheets": sheets,
        "opts": {"sheet": None, "firstRowHeader": None, "startLine": 1},
    }
    save_catalog(CATALOG)
    security.record_dataset(dsid, _user(request), name)
    security.audit("dataset.uploaded", _user(request), {"dsid": dsid, "name": name}, request)
    return _dataset_info(dsid, CATALOG[dsid])


@app.delete("/api/datasets/{dsid}")
def delete_dataset(dsid: str, request: Request) -> dict[str, bool]:
    security.assert_dataset_access(dsid, _user(request))
    security.audit("dataset.deleted", _user(request), {"dsid": dsid}, request)
    meta = CATALOG.pop(dsid, None)
    if meta:
        for key in ("parquet", "raw"):
            p = meta.get(key)
            if p:
                try:
                    Path(p).unlink(missing_ok=True)
                except OSError:
                    pass
        save_catalog(CATALOG)
    return {"ok": meta is not None}


@app.get("/api/datasets/{dsid}/preview")
def preview_dataset(dsid: str, request: Request, offset: int = 0, limit: int = 200) -> dict[str, Any]:
    security.assert_dataset_access(dsid, _user(request))
    if dsid not in CATALOG:
        raise HTTPException(404, "Unknown dataset")
    c = con()
    register_views(c, {dsid})
    rel = c.execute(f"SELECT * FROM ds_{dsid} LIMIT {int(limit)} OFFSET {int(offset)}").arrow()
    c.close()
    return _arrow_to_payload(rel, CATALOG[dsid]["rows"])


class ReparseReq(BaseModel):
    sheet: str | None = None
    firstRowHeader: bool | None = None
    startLine: int | None = 1


@app.post("/api/datasets/{dsid}/reparse", response_model=DatasetInfo)
def reparse_dataset(dsid: str, req: ReparseReq, request: Request) -> DatasetInfo:
    security.assert_dataset_access(dsid, _user(request))
    """Re-read the original uploaded file with new read options (sheet / header /
    start line) and refresh the dataset in place. This is what makes the Input
    Data tool's Excel-sheet and header options actually take effect."""
    meta = CATALOG.get(dsid)
    if not meta:
        raise HTTPException(404, "Unknown dataset")
    raw = Path(meta.get("raw", ""))
    if not meta.get("raw") or not raw.exists():
        raise HTTPException(400, "Original file is no longer available to re-parse.")
    parquet = PARQUET_DIR / f"{dsid}.parquet"
    kind = meta.get("kind", "tabular")
    start_line = int(req.startLine or 1)
    try:
        if kind == "excel":
            sheets = ingest_excel(
                raw, parquet, sheet=req.sheet,
                first_row_header=req.firstRowHeader, start_line=start_line,
            )
        else:
            ingest_tabular(
                raw, parquet,
                first_row_header=req.firstRowHeader, start_line=start_line,
            )
            sheets = meta.get("sheets", [])
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Re-parse failed: {e}") from e

    c = con()
    c.execute(f"CREATE OR REPLACE VIEW ds_{dsid} AS SELECT * FROM read_parquet('{parquet.as_posix()}')")
    cols = _describe(c, f"ds_{dsid}")
    rows = c.execute(f"SELECT count(*) FROM ds_{dsid}").fetchone()[0]
    c.close()

    meta.update({
        "rows": rows, "columns": cols, "sheets": sheets,
        "opts": {"sheet": req.sheet, "firstRowHeader": req.firstRowHeader, "startLine": start_line},
    })
    save_catalog(CATALOG)
    security.record_dataset(dsid, _user(request), str(locals().get('name') or ''))
    return _dataset_info(dsid, meta)


class ConnRequest(BaseModel):
    name: str
    type: str  # postgres | mysql | mssql
    host: str
    port: int | None = None
    database: str
    user: str
    password: str = ""


class ConnInfo(BaseModel):
    id: str
    name: str
    type: str
    host: str
    database: str


def _conn_public(cid: str, c: dict[str, Any]) -> ConnInfo:
    return ConnInfo(id=cid, name=c["name"], type=c["type"], host=c["host"], database=c["database"])


@app.get("/api/connections")
def list_connections() -> list[ConnInfo]:
    return [_conn_public(k, v) for k, v in CONNS.items()]


@app.post("/api/connections/test")
def test_connection_only(req: ConnRequest) -> dict[str, Any]:
    """Live-test a connection WITHOUT saving it (the 'Connect' button). Actually
    opens the connection and runs SELECT 1, then returns the table list so the
    user can browse/import from an unsaved (ephemeral) connection."""
    conn = req.model_dump()
    try:
        connectors.test_connection(conn)
    except connectors.ConnError as e:
        raise HTTPException(400, f"Connection failed: {e}") from e
    tables: list[dict[str, str]] = []
    try:
        tables = connectors.list_tables(conn)
    except connectors.ConnError:
        tables = []
    return {"ok": True, "message": f"Connected to {conn.get('database')} — {len(tables)} tables visible.", "tables": tables}


@app.post("/api/connections", response_model=ConnInfo)
def create_connection(req: ConnRequest) -> ConnInfo:
    conn = req.model_dump()
    try:
        connectors.test_connection(conn)
    except connectors.ConnError as e:
        raise HTTPException(400, f"Connection failed: {e}") from e
    cid = uuid.uuid4().hex[:12]
    CONNS[cid] = conn
    save_conns(CONNS)
    return _conn_public(cid, conn)


@app.delete("/api/connections/{cid}")
def delete_connection(cid: str) -> dict[str, bool]:
    CONNS.pop(cid, None)
    save_conns(CONNS)
    return {"ok": True}


@app.get("/api/connections/{cid}/tables")
def connection_tables(cid: str) -> list[dict[str, str]]:
    if cid not in CONNS:
        raise HTTPException(404, "Unknown connection")
    try:
        return connectors.list_tables(CONNS[cid])
    except connectors.ConnError as e:
        raise HTTPException(400, str(e)) from e


class ImportRequest(BaseModel):
    schema_name: str = ""
    table: str = ""
    query: str = ""
    limit: int = 0


def _import_conn(conn: dict, req: ImportRequest, owner: 'dict | None' = None) -> DatasetInfo:
    """Read a table/query from any connection dict (saved or ephemeral) into a
    Velocity dataset. Does not persist the connection itself."""
    try:
        if req.query.strip():
            arr = connectors.read_sql(conn, req.query)
        else:
            arr = connectors.read_table(conn, req.schema_name, req.table, req.limit)
    except connectors.ConnError as e:
        raise HTTPException(400, f"Import failed: {e}") from e

    import pyarrow.parquet as pq

    dsid = uuid.uuid4().hex[:12]
    parquet = PARQUET_DIR / f"{dsid}.parquet"
    pq.write_table(arr, str(parquet))
    label = req.table or f"query-{dsid}"
    c = con()
    c.execute(f"CREATE OR REPLACE VIEW ds_{dsid} AS SELECT * FROM read_parquet('{parquet.as_posix()}')")
    cols = _describe(c, f"ds_{dsid}")
    rows = c.execute(f"SELECT count(*) FROM ds_{dsid}").fetchone()[0]
    c.close()
    name = f"{conn.get('name') or conn.get('database', 'db')} · {label}"
    CATALOG[dsid] = {"name": name, "parquet": str(parquet), "rows": rows, "columns": cols}
    save_catalog(CATALOG)
    if owner:
        security.record_dataset(dsid, owner, str(locals().get('name') or ''))
    return DatasetInfo(id=dsid, name=name, rows=rows, columns=cols)


@app.post("/api/connections/{cid}/import", response_model=DatasetInfo)
def import_from_connection(cid: str, req: ImportRequest, request: Request) -> DatasetInfo:
    if cid not in CONNS:
        raise HTTPException(404, "Unknown connection")
    return _import_conn(CONNS[cid], req, _user(request))


class EphemeralImportRequest(ConnRequest):
    schema_name: str = ""
    table: str = ""
    query: str = ""
    limit: int = 0


@app.post("/api/connections/import", response_model=DatasetInfo)
def import_ephemeral(req: EphemeralImportRequest, request: Request) -> DatasetInfo:
    """Import from an UNSAVED connection (the 'Connect' path): the caller passes
    the credentials each time; nothing is persisted to the connection list."""
    conn = {k: getattr(req, k) for k in ("name", "type", "host", "port", "database", "user", "password")}
    imp = ImportRequest(schema_name=req.schema_name, table=req.table, query=req.query, limit=req.limit)
    return _import_conn(conn, imp, _user(request))


class DbWriteRequest(BaseModel):
    workflow: dict
    nodeId: str
    anchor: str = "input"
    connectionId: str
    table: str
    mode: str = "append"


@app.post("/api/connections/{cid}/write")
def write_to_connection(cid: str, req: DbWriteRequest) -> dict[str, Any]:
    if cid not in CONNS:
        raise HTTPException(404, "Unknown connection")
    c = con()
    register_views(c, _wf_ids(req.workflow))
    register_makegroups(c, req.workflow)
    try:
        # the Output node passes through its single input
        srcs = [e for e in req.workflow.get("edges", []) if e["target"] == req.nodeId]
        if not srcs:
            raise HTTPException(400, "Nothing connected to the Database Output tool.")
        register_predictive(c, req.workflow, req.nodeId)
        sql = compile_workflow(req.workflow, srcs[0]["source"], srcs[0]["sourceAnchor"], lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c))
        arr = c.execute(f"SELECT * FROM ({sql}) _q").arrow()
    except (CompileError, VelError) as e:
        c.close()
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
    try:
        n = connectors.write_table(CONNS[cid], req.table, arr, req.mode)
    except connectors.ConnError as e:
        raise HTTPException(400, f"Write failed: {e}") from e
    return {"ok": True, "rows": n, "table": req.table}


# ------------------------- connector EXPORTS (S3 / Delta write) ------------
def _compile_input_sql(c: duckdb.DuckDBPyConnection, workflow: dict, node_id: str) -> str:
    srcs = [e for e in workflow.get("edges", []) if e["target"] == node_id]
    if not srcs:
        raise HTTPException(400, "Nothing is connected to this output tool.")
    return compile_workflow(workflow, srcs[0]["source"], srcs[0]["sourceAnchor"], lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c))


class S3ExportRequest(BaseModel):
    workflow: dict
    nodeId: str
    endpoint: str = "s3.amazonaws.com"
    region: str = "us-east-1"
    accessKey: str
    secretKey: str
    bucket: str
    key: str
    format: str = "parquet"
    useSSL: bool = True


@app.post("/api/export/s3")
def export_s3(req: S3ExportRequest, request: Request) -> dict[str, Any]:
    security.assert_workflow_access(req.workflow, _user(request))
    c = con()
    register_views(c, _wf_ids(req.workflow))
    register_makegroups(c, req.workflow)
    try:
        register_predictive(c, req.workflow, req.nodeId)
        sql = _compile_input_sql(c, req.workflow, req.nodeId)
        c.execute("INSTALL httpfs; LOAD httpfs;")
        c.execute(
            f"CREATE OR REPLACE SECRET velocity_s3 (TYPE s3, KEY_ID '{req.accessKey}', SECRET '{req.secretKey}', "
            f"REGION '{req.region}', ENDPOINT '{req.endpoint}', URL_STYLE 'path', USE_SSL {str(req.useSSL).lower()});"
        )
        fmt = "csv" if req.format == "csv" else "json" if req.format in ("json", "ndjson") else "parquet"
        total = c.execute(f"SELECT count(*) FROM ({sql}) _q").fetchone()[0]
        c.execute(f"COPY ({sql}) TO 's3://{req.bucket}/{req.key}' (FORMAT {fmt})")
    except (CompileError, VelError) as e:
        c.close()
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        c.close()
        raise HTTPException(400, f"S3 write failed: {e}") from e
    c.close()
    return {"ok": True, "rows": total, "path": f"s3://{req.bucket}/{req.key}"}


class DeltaExportRequest(BaseModel):
    workflow: dict
    nodeId: str
    path: str
    mode: str = "append"  # append | overwrite
    accessKey: str = ""
    secretKey: str = ""
    endpoint: str = ""
    region: str = "us-east-1"


@app.post("/api/export/delta")
def export_delta(req: DeltaExportRequest) -> dict[str, Any]:
    from deltalake import write_deltalake

    c = con()
    register_views(c, _wf_ids(req.workflow))
    register_makegroups(c, req.workflow)
    try:
        register_predictive(c, req.workflow, req.nodeId)
        sql = _compile_input_sql(c, req.workflow, req.nodeId)
        arr = c.execute(f"SELECT * FROM ({sql}) _q").arrow()
    except (CompileError, VelError) as e:
        c.close()
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
    storage: dict[str, str] = {}
    if req.path.startswith("s3://") and req.accessKey:
        storage = {
            "AWS_ACCESS_KEY_ID": req.accessKey,
            "AWS_SECRET_ACCESS_KEY": req.secretKey,
            "AWS_REGION": req.region,
            "AWS_ALLOW_HTTP": "true",
        }
        if req.endpoint:
            storage["AWS_ENDPOINT_URL"] = f"http://{req.endpoint}"
    try:
        write_deltalake(req.path, arr, mode="overwrite" if req.mode == "overwrite" else "append",
                        storage_options=storage or None)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Delta write failed: {e}") from e
    return {"ok": True, "rows": arr.num_rows, "path": req.path}


# ------------------------- connector imports (S3/REST/Delta/Directory) -----
def _register_parquet(name: str, parquet: Path, owner: 'dict | None' = None) -> DatasetInfo:
    dsid = uuid.uuid4().hex[:12]
    final = PARQUET_DIR / f"{dsid}.parquet"
    if parquet != final:
        parquet.replace(final)
    c = con()
    c.execute(f"CREATE OR REPLACE VIEW ds_{dsid} AS SELECT * FROM read_parquet('{final.as_posix()}')")
    cols = _describe(c, f"ds_{dsid}")
    rows = c.execute(f"SELECT count(*) FROM ds_{dsid}").fetchone()[0]
    c.close()
    CATALOG[dsid] = {"name": name, "parquet": str(final), "rows": rows, "columns": cols}
    save_catalog(CATALOG)
    if owner:
        security.record_dataset(dsid, owner, str(locals().get('name') or ''))
    return DatasetInfo(id=dsid, name=name, rows=rows, columns=cols)


def _reader_for(path: str) -> str:
    p = path.lower()
    if p.endswith((".parquet", ".pq")):
        return "read_parquet"
    if p.endswith((".json", ".ndjson", ".jsonl")):
        return "read_json_auto"
    return "read_csv_auto"


class S3Request(BaseModel):
    endpoint: str = "s3.amazonaws.com"
    region: str = "us-east-1"
    accessKey: str
    secretKey: str
    bucket: str
    key: str
    useSSL: bool = True


@app.post("/api/import/s3", response_model=DatasetInfo)
def import_s3(request: Request, req: S3Request) -> DatasetInfo:
    tmp = PARQUET_DIR / f"tmp_{uuid.uuid4().hex[:8]}.parquet"
    c = con()
    try:
        c.execute("INSTALL httpfs; LOAD httpfs;")
        c.execute(
            f"CREATE OR REPLACE SECRET velocity_s3 (TYPE s3, KEY_ID '{req.accessKey}', SECRET '{req.secretKey}', "
            f"REGION '{req.region}', ENDPOINT '{req.endpoint}', URL_STYLE 'path', USE_SSL {str(req.useSSL).lower()});"
        )
        reader = _reader_for(req.key)
        c.execute(f"COPY (SELECT * FROM {reader}('s3://{req.bucket}/{req.key}')) TO '{tmp.as_posix()}' (FORMAT parquet)")
    except Exception as e:  # noqa: BLE001
        c.close()
        raise HTTPException(400, f"S3 import failed: {e}") from e
    c.close()
    return _register_parquet(f"s3://{req.bucket}/{req.key}", tmp, _user(request))


class DeltaRequest(BaseModel):
    path: str
    accessKey: str = ""
    secretKey: str = ""
    endpoint: str = ""
    region: str = "us-east-1"


@app.post("/api/import/delta", response_model=DatasetInfo)
def import_delta(request: Request, req: DeltaRequest) -> DatasetInfo:
    tmp = PARQUET_DIR / f"tmp_{uuid.uuid4().hex[:8]}.parquet"
    c = con()
    try:
        c.execute("INSTALL delta; LOAD delta;")
        if req.path.startswith("s3://") and req.accessKey:
            c.execute("INSTALL httpfs; LOAD httpfs;")
            c.execute(
                f"CREATE OR REPLACE SECRET velocity_s3 (TYPE s3, KEY_ID '{req.accessKey}', SECRET '{req.secretKey}', "
                f"REGION '{req.region}', ENDPOINT '{req.endpoint or 's3.amazonaws.com'}', URL_STYLE 'path');"
            )
        c.execute(f"COPY (SELECT * FROM delta_scan('{req.path}')) TO '{tmp.as_posix()}' (FORMAT parquet)")
    except Exception as e:  # noqa: BLE001
        c.close()
        raise HTTPException(400, f"Delta import failed: {e}") from e
    c.close()
    return _register_parquet(f"delta:{req.path}", tmp, _user(request))


class RestRequest(BaseModel):
    url: str
    method: str = "GET"
    headers: dict[str, str] = {}
    body: str = ""
    jsonPath: str = ""


@app.post("/api/import/rest", response_model=DatasetInfo)
def import_rest(request: Request, req: RestRequest) -> DatasetInfo:
    import urllib.request
    import pyarrow as pa
    import pyarrow.parquet as pq

    try:
        r = urllib.request.Request(
            req.url,
            data=req.body.encode() if req.body else None,
            method=req.method.upper(),
            headers=req.headers or {},
        )
        with urllib.request.urlopen(r, timeout=30) as resp:  # noqa: S310
            text = resp.read().decode("utf-8", "ignore")
        data = json.loads(text)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"REST fetch failed: {e}") from e

    # navigate dot-path, then find the row array
    node = data
    for part in [p for p in req.jsonPath.split(".") if p]:
        node = node.get(part) if isinstance(node, dict) else None
    if isinstance(node, dict):
        arr_node = next((v for v in node.values() if isinstance(v, list)), [node])
    elif isinstance(node, list):
        arr_node = node
    else:
        arr_node = [{"value": node}]
    rows = [x if isinstance(x, dict) else {"value": x} for x in arr_node]
    keys: list[str] = []
    for rrow in rows:
        for k in rrow:
            if k not in keys:
                keys.append(k)
    norm = [{k: (rrow.get(k) if not isinstance(rrow.get(k), (dict, list)) else json.dumps(rrow.get(k))) for k in keys} for rrow in rows]
    tbl = pa.Table.from_pylist(norm) if norm else pa.table({})
    tmp = PARQUET_DIR / f"tmp_{uuid.uuid4().hex[:8]}.parquet"
    pq.write_table(tbl, str(tmp))
    return _register_parquet(f"REST {req.url}", tmp, _user(request))


class DirRequest(BaseModel):
    path: str = "/data"
    pattern: str = "*"
    recursive: bool = False


@app.post("/api/import/directory", response_model=DatasetInfo)
def import_directory(request: Request, req: DirRequest) -> DatasetInfo:
    import pyarrow as pa
    import pyarrow.parquet as pq
    from datetime import datetime, timezone

    base = Path(req.path)
    if not base.exists():
        raise HTTPException(400, f"Path not accessible from engine: {req.path}")
    files = base.rglob(req.pattern) if req.recursive else base.glob(req.pattern)
    rows = []
    for f in files:
        if not f.is_file():
            continue
        st = f.stat()
        rows.append({
            "FullPath": str(f), "Directory": str(f.parent), "FileName": f.name,
            "Size": st.st_size,
            "LastWriteTime": datetime.fromtimestamp(st.st_mtime, tz=timezone.utc).isoformat(),
        })
    tbl = pa.Table.from_pylist(rows) if rows else pa.table({"FullPath": pa.array([], pa.string())})
    tmp = PARQUET_DIR / f"tmp_{uuid.uuid4().hex[:8]}.parquet"
    pq.write_table(tbl, str(tmp))
    return _register_parquet(f"dir:{req.path}", tmp, _user(request))


class RunRequest(BaseModel):
    workflow: dict
    nodeId: str
    anchor: str = "output"
    offset: int = 0
    limit: int = 200


def _expand_batch_macros(c: duckdb.DuckDBPyConnection, workflow: dict) -> dict:
    """Materialise every batch macro: one copy of its body per control value.

    The control values are DATA, so this cannot happen at import time — the branch
    feeding the macro's control anchor has to be executed first."""
    from . import macros as _macros
    if not any(n.get("toolId") == "velocity.batchmacro" for n in workflow.get("nodes", [])):
        return workflow
    nodes = {n["id"]: n for n in workflow["nodes"]}

    def values(mid: str) -> list:
        cfg = nodes[mid].get("config") or {}
        src = cfg.get("controlFrom")
        if not src:
            return []
        try:
            sql = compile_workflow(workflow, src, "output",
                                   lambda x: view_name(x.replace("upload:", "")),
                                   probe=_make_probe(c))
            rows = c.execute(f"SELECT * FROM ({sql}) _cp").arrow().to_pylist()
        except Exception:  # noqa: BLE001 - a dead control branch yields no iterations
            return []
        field = cfg.get("controlField")
        out = []
        for r in rows:
            v = r.get(field) if field else (list(r.values())[0] if r else None)
            if v is not None and v not in out:
                out.append(v)
        return out

    return _macros.expand_batches(workflow, values)


class ExportFileRequest(BaseModel):
    workflow: dict
    nodeId: str
    format: str = "yxdb"           # yxdb | parquet
    name: str = "output"


@app.post("/api/export/file")
def export_file(req: ExportFileRequest, request: Request):
    """Output tool formats the browser cannot write: Alteryx .yxdb and real Parquet."""
    from fastapi.responses import FileResponse
    from . import yxdb
    security.assert_workflow_access(req.workflow, _user(request))
    fmt = req.format.lower().lstrip(".")
    if fmt not in ("yxdb", "parquet"):
        raise HTTPException(400, f"Unsupported export format: {req.format}")
    c = con()
    try:
        register_views(c, _wf_ids(req.workflow))
        wf = _expand_batch_macros(c, req.workflow)
        register_makegroups(c, wf)
        register_indb(c, wf, req.nodeId)
        register_predictive(c, wf, req.nodeId)
        sql = compile_workflow(wf, req.nodeId, "output", lambda s: view_name(s.replace("upload:", "")),
                               probe=_make_probe(c))
        base = re.sub(r"[^\w.\- ]", "_", req.name.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]).rsplit(".", 1)[0] or "output"
        out = UPLOAD_DIR / f"export_{uuid.uuid4().hex[:8]}.{fmt}"
        if fmt == "parquet":
            c.execute(f"COPY ({sql}) TO '{out.as_posix()}' (FORMAT PARQUET)")
        else:
            yxdb.write_arrow(str(out), c.execute(sql).arrow())
    except (CompileError, VelError) as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
    security.audit("workflow.export", _user(request), {"node": req.nodeId, "format": fmt}, request)
    from starlette.background import BackgroundTask
    return FileResponse(out, filename=f"{base}.{fmt}", media_type="application/octet-stream",
                        background=BackgroundTask(out.unlink, missing_ok=True))


@app.post("/api/run")
def run(req: RunRequest, request: Request) -> dict[str, Any]:
    security.assert_workflow_access(req.workflow, _user(request))
    c = con()
    register_views(c, _wf_ids(req.workflow))
    req.workflow = _expand_batch_macros(c, req.workflow)
    register_makegroups(c, req.workflow)
    try:
        register_indb(c, req.workflow, req.nodeId)
        register_predictive(c, req.workflow, req.nodeId)
        sql = compile_workflow(req.workflow, req.nodeId, req.anchor, lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c))
    except (CompileError, VelError) as e:
        c.close()
        raise HTTPException(400, str(e)) from e
    try:
        snap = _run_snapshot(c, sql, req.workflow)
        if snap is not None:
            # Every page is read from ONE execution's result. Paging by re-running
            # the query gave inconsistent pages: a hash aggregate's row order is
            # not stable between executions, so rows moved across page boundaries
            # (some shown twice, others never) on the 446k-row SM output.
            src = f"read_parquet('{snap}')"
            total = c.execute(f"SELECT count(*) FROM {src}").fetchone()[0]
            arr = c.execute(f"SELECT * FROM {src} LIMIT {int(req.limit)} OFFSET {int(req.offset)}").arrow()
        else:
            # One pass: the window count rides along with the page instead of a second
            # full plan+scan of the chain (the count alone was ~40% of a preview).
            arr = c.execute(
                f"SELECT *, count(*) OVER () AS __vtotal FROM ({sql}) _q "
                f"LIMIT {int(req.limit)} OFFSET {int(req.offset)}").arrow()
            if arr.num_rows:
                total = int(arr.column("__vtotal")[0].as_py())
            else:   # page past the end (or empty result): count directly
                total = c.execute(f"SELECT count(*) FROM ({sql}) _q").fetchone()[0]
            arr = arr.drop(["__vtotal"])
    except Exception as e:  # noqa: BLE001
        c.close()
        raise HTTPException(400, f"Query error: {e}\nSQL: {sql}") from e
    c.close()
    payload = _arrow_to_payload(arr, total)
    payload["sql"] = sql
    return payload


_SNAPSHOT_TTL = 2 * 3600          # seconds a run snapshot stays on disk
_SNAPSHOT_SKIP = ("velocity.indb", "velocity.predictive", "velocity.textinput")


def _run_snapshot(c: duckdb.DuckDBPyConnection, sql: str, workflow: dict) -> "str | None":
    """Materialise a /api/run result once, as Parquet, and page every request from
    that file. Keyed by the SQL text plus the mtime of every dataset it reads, so a
    re-ingested dataset (sheet/header change under the same id) misses the cache.
    Workflows that read live external systems (In-DB, predictive, client-side Text
    Input) are never snapshotted. Any failure falls back to direct execution."""
    try:
        nodes = workflow.get("nodes") or []
        if any(str(n.get("toolId", "")).startswith(_SNAPSHOT_SKIP) for n in nodes):
            return None
        parts = [sql]
        for dsid in sorted(_wf_ids(workflow)):
            pq_path = PARQUET_DIR / f"{dsid}.parquet"
            if pq_path.exists():
                parts.append(f"{dsid}:{pq_path.stat().st_mtime_ns}")
        key = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()
        cache = DATA_DIR / "tmp" / "runcache"
        cache.mkdir(parents=True, exist_ok=True)
        now = time.time()
        for old in cache.glob("*.parquet"):
            try:
                if now - old.stat().st_mtime > _SNAPSHOT_TTL:
                    old.unlink()
            except OSError:
                pass
        path = cache / f"{key}.parquet"
        if not path.exists():
            tmp = cache / f"{key}.{os.getpid()}.{int(now * 1000)}.tmp"
            c.execute(f"COPY ({sql}) TO '{tmp.as_posix()}' (FORMAT PARQUET)")
            os.replace(tmp, path)
        else:
            os.utime(path, None)
        return path.as_posix()
    except Exception:  # noqa: BLE001 - snapshotting is an optimisation, never a failure
        return None


_CACHE_RUN_TTL = 7 * 24 * 3600


def _cache_run_path(c: duckdb.DuckDBPyConnection, wf: dict, nid: str, anchor: str) -> Path:
    """Where a Cache and Run tool's output lives: keyed by the tool's full SQL
    (all upstream configuration) and the version of every dataset it reads."""
    sql = compile_workflow(wf, nid, anchor, lambda s: view_name(s.replace("upload:", "")),
                           probe=_make_probe(c))
    parts = [sql] + [f"{d}:{(PARQUET_DIR / f'{d}.parquet').stat().st_mtime_ns}"
                     for d in sorted(_wf_ids(wf)) if (PARQUET_DIR / f"{d}.parquet").exists()]
    folder = DATA_DIR / "tmp" / "cacherun"
    folder.mkdir(parents=True, exist_ok=True)
    now = time.time()
    for old in folder.glob("*.parquet"):
        try:
            if now - old.stat().st_mtime > _CACHE_RUN_TTL:
                old.unlink()
        except OSError:
            pass
    return folder / f"{hashlib.sha1('|'.join(parts).encode()).hexdigest()}.parquet"


class RunGraphRequest(BaseModel):
    workflow: dict
    target: str | None = None      # run only this node's ancestors (Run-to-node)


@app.post("/api/run/graph")
def run_graph(req: RunGraphRequest, request: Request):
    user = _user(request)
    security.assert_workflow_access(req.workflow, user)
    security.audit("workflow.run.started", user,
                   {"name": req.workflow.get("name", ""),
                    "nodes": len(req.workflow.get("nodes", []))}, request)
    """Execute the WHOLE workflow on the engine, streaming one NDJSON event per
    node in topological order.

    This is what the Run button calls: the browser holds no rows (datasets live
    engine-side) so the run has to happen here — the same compiled SQL the
    preview pane and the parity suites execute. Per node the engine compiles its
    chain and counts the output; DISABLED tools are skipped exactly as Alteryx
    skips them, and everything downstream of a failed node is skipped instead of
    piling up cascade errors.
    """
    from fastapi.responses import StreamingResponse
    from .yxmd import OUT_DEFAULT

    DOC = ("velocity.comment", "velocity.container")

    def gen():
        c = con()
        try:
            wf0 = apply_settings(req.workflow)  # Workflow Configuration: limits, disables, %constants%
            cancel_on_error = bool((wf0.get("settings") or {}).get("cancelOnError"))
            register_views(c, _wf_ids(wf0))
            wf2 = _expand_batch_macros(c, wf0)
            register_makegroups(c, wf2)
            nodes = {n["id"]: n for n in wf2.get("nodes", [])}
            edges = wf2.get("edges", [])

            # Control Containers: each tool knows its container; the container's Log runs
            # after its tools, so order it after them (an ordering-only edge).
            cc_kids = {}
            for n_ in nodes.values():
                cc_ = (n_.get("config") or {}).get("controlContainer")
                if cc_ in nodes:
                    cc_kids.setdefault(cc_, []).append(n_["id"])
            order_edges = edges + [{"source": k, "target": cc_, "sourceAnchor": "", "targetAnchor": ""}
                                   for cc_, ks in cc_kids.items() for k in ks]

            # Kahn topological order over the EXPANDED graph
            indeg = {i: 0 for i in nodes}
            for e in order_edges:
                if e["source"] in nodes and e["target"] in nodes:
                    indeg[e["target"]] += 1
            order = [i for i in nodes if indeg[i] == 0]
            seen = set(order)
            qi = 0
            while qi < len(order):
                cur = order[qi]
                qi += 1
                for e in order_edges:
                    if e["source"] != cur or e["target"] not in nodes:
                        continue
                    indeg[e["target"]] -= 1
                    if indeg[e["target"]] == 0 and e["target"] not in seen:
                        seen.add(e["target"])
                        order.append(e["target"])
            if req.target and req.target in nodes:
                need = {req.target}
                changed = True
                while changed:
                    changed = False
                    for e in edges:
                        if e["target"] in need and e["source"] not in need:
                            need.add(e["source"])
                            changed = True
                order = [i for i in order if i in need]

            def anchors_of(nid: str) -> list[str]:
                outs = sorted({e["sourceAnchor"] for e in edges if e["source"] == nid})
                if outs:
                    return outs
                return [OUT_DEFAULT.get(nodes[nid].get("toolId", ""), "output")]

            def consumed(nid: str, anchor: str) -> bool:
                return any(e["source"] == nid and e["sourceAnchor"] == anchor
                           for e in edges)

            # Each finished node is MATERIALISED as a temp table and every
            # downstream compile reads it via an override — the run costs the
            # sum of the nodes, not a recompile of every prefix chain.
            overrides: dict[tuple[str, str], str] = {}
            dead: set[str] = set()          # nodes downstream of an error
            off_cc: set[str] = set()        # nodes fed by an inactive Control Container
            node_msgs: dict[str, list] = {}  # every node's messages, for Control Container logs
            _cc_memo: dict[str, bool] = {}

            def cc_active(cc_id: str) -> bool:
                """Active when the Control input is unconnected or got at least one record."""
                if cc_id not in _cc_memo:
                    ins_ = [e for e in edges if e["target"] == cc_id]
                    live = not ins_
                    for e in ins_:
                        sql_ = overrides.get((e["source"], e["sourceAnchor"])) or compile_workflow(
                            wf2, e["source"], e["sourceAnchor"], lambda s: view_name(s.replace("upload:", "")),
                            probe=_make_probe(c), overrides=overrides)
                        live = live or c.execute(f"SELECT count(*) FROM ({sql_}) _cc").fetchone()[0] > 0
                    _cc_memo[cc_id] = live
                return _cc_memo[cc_id]
            detour = engine_mod.Compiler(wf2, lambda s: s)  # which tools a Detour switches off
            _nerr = [0]
            t_all = time.perf_counter()
            total_rows = 0
            nodes_run = 0

            # Cache and Run Workflow: a tool marked cacheRun keeps its output on
            # disk, keyed by its full upstream SQL + dataset versions. A later run
            # reads the file and skips every upstream tool that only fed it.
            cache_files: dict[tuple[str, str], Path] = {}
            hit: set[str] = set()
            for nid in order:
                if not (nodes[nid].get("config") or {}).get("cacheRun"):
                    continue
                try:
                    paths = {a: _cache_run_path(c, wf2, nid, a) for a in anchors_of(nid)}
                except Exception:  # noqa: BLE001 - an uncompilable tool just runs normally
                    continue
                cache_files.update({(nid, a): p for a, p in paths.items()})
                if all(p.exists() for p in paths.values()):
                    hit.add(nid)
            needed = set(order)
            if hit:
                feeds = {i: [e["target"] for e in edges if e["source"] == i] for i in order}
                needed = {i for i in order if not feeds[i]}
                stack = list(needed)
                while stack:  # walk upstream from the sinks, stopping at cache hits
                    cur = stack.pop()
                    if cur in hit:
                        continue
                    for e in edges:
                        if e["target"] == cur and e["source"] in nodes and e["source"] not in needed:
                            needed.add(e["source"])
                            stack.append(e["source"])
            for nid in order:
                n = nodes.get(nid)
                if n is None:
                    continue
                tool = n.get("toolId", "")
                cfg = n.get("config") or {}
                if tool in DOC:
                    continue
                if nid not in needed:
                    yield json.dumps({"nodeId": nid, "status": "skipped",
                                      "reason": "cached downstream (Cache and Run)"}) + "\n"
                    continue
                if nid in hit:
                    counts = {}
                    for (cn, a), p in cache_files.items():
                        if cn == nid:
                            overrides[(nid, a)] = f"SELECT * FROM read_parquet('{p.as_posix()}')"
                            counts[a] = c.execute(f"SELECT count(*) FROM read_parquet('{p.as_posix()}')").fetchone()[0]
                    nodes_run += 1
                    yield json.dumps({"nodeId": nid, "status": "done", "cached": True,
                                      "rows": max(counts.values()) if counts else 0,
                                      "counts": counts, "ms": 0}) + "\n"
                    continue
                if cfg.get("disabled"):
                    yield json.dumps({"nodeId": nid, "status": "skipped",
                                      "reason": "switched off (disabled container)"}) + "\n"
                    continue
                if nid in dead:
                    yield json.dumps({"nodeId": nid, "status": "skipped",
                                      "reason": "upstream error"}) + "\n"
                    continue
                cc_ = cfg.get("controlContainer")
                if cc_ in nodes and not cc_active(cc_):
                    off_cc.update(_descendants(edges, nid))
                    yield json.dumps({"nodeId": nid, "status": "skipped", "reason": "its Control Container was "
                                      "not activated (no records reached the Control input)"}) + "\n"
                    continue
                if nid in off_cc:
                    yield json.dumps({"nodeId": nid, "status": "skipped",
                                      "reason": "fed by a Control Container that was not activated"}) + "\n"
                    continue
                if tool == "velocity.controlcontainer":
                    rows_log = _control_log(nid, cc_active(nid), cc_kids.get(nid, []), node_msgs, order)
                    tbl = "_g_" + re.sub(r"\W", "_", f"{nid}_log")
                    c.execute(f'CREATE OR REPLACE TEMP TABLE "{tbl}" ("ToolID" INTEGER, "MessageType" VARCHAR, '
                              f'"Message" VARCHAR)')
                    if rows_log:
                        c.executemany(f'INSERT INTO "{tbl}" VALUES (?, ?, ?)', rows_log)
                    overrides[(nid, "log")] = f'SELECT * FROM "{tbl}"'
                    nodes_run += 1
                    yield json.dumps({"nodeId": nid, "status": "done", "rows": len(rows_log),
                                      "counts": {"log": len(rows_log)}, "ms": 0}) + "\n"
                    continue
                if detour.detoured(nid):
                    yield json.dumps({"nodeId": nid, "status": "skipped",
                                      "reason": "detoured (the Detour sends records the other way)"}) + "\n"
                    continue
                if cancel_on_error and _nerr[0]:
                    yield json.dumps({"nodeId": nid, "status": "skipped",
                                      "reason": "run cancelled on error (Workflow Configuration)"}) + "\n"
                    continue
                yield json.dumps({"nodeId": nid, "status": "start"}) + "\n"
                t0 = time.perf_counter()
                counts: dict[str, int] = {}
                err = None
                for anchor in anchors_of(nid):
                    try:
                        register_indb(c, wf2, nid)
                        register_code_tools(c, wf2, nid, user)
                        register_predictive(c, wf2, nid)
                        sql = compile_workflow(wf2, nid, anchor,
                                               lambda s: view_name(s.replace("upload:", "")),
                                               probe=_make_probe(c),
                                               overrides=overrides)
                        if (nid, anchor) in cache_files:  # first run of a Cache and Run tool
                            dst = cache_files[(nid, anchor)]
                            tmp = dst.with_suffix(f".{os.getpid()}.tmp")
                            c.execute(f"COPY ({sql}) TO '{tmp.as_posix()}' (FORMAT PARQUET)")
                            os.replace(tmp, dst)
                            sql = f"SELECT * FROM read_parquet('{dst.as_posix()}')"
                        if consumed(nid, anchor):
                            tbl = "_g_" + re.sub(r"\W", "_", f"{nid}_{anchor}")
                            c.execute(f'CREATE OR REPLACE TEMP TABLE "{tbl}" AS ({sql})')
                            counts[anchor] = c.execute(
                                f'SELECT count(*) FROM "{tbl}"').fetchone()[0]
                            overrides[(nid, anchor)] = f'SELECT * FROM "{tbl}"'
                        else:
                            counts[anchor] = c.execute(
                                f"SELECT count(*) FROM ({sql}) _q").fetchone()[0]
                    except (CompileError, VelError) as e:
                        err = str(e)
                        break
                    except Exception as e:  # noqa: BLE001
                        err = f"Query error: {e}"
                        break
                ms = round((time.perf_counter() - t0) * 1000, 1)
                if err is not None:
                    _nerr[0] += 1
                    dead.update(_descendants(edges, nid))
                    yield json.dumps({"nodeId": nid, "status": "error",
                                      "message": err[:500], "ms": ms}) + "\n"
                else:
                    rows_out = max(counts.values()) if counts else 0
                    total_rows += rows_out
                    nodes_run += 1
                    msgs = _standard_messages(c, wf2, nid, tool, counts, overrides)
                    if tool in DEV_MSG or tool in ("velocity.bloboutput", "velocity.apioutput"):
                        try:
                            msgs += (_blob_output(c, wf2, nid, overrides, user) if tool == "velocity.bloboutput"
                                     else _api_output(c, wf2, nid, overrides) if tool == "velocity.apioutput"
                                     else _dev_messages(c, wf2, nid, overrides, _nerr[0]))
                        except Exception as e:  # noqa: BLE001
                            msgs += [{"level": "error", "text": str(e)[:500]}]
                    elif tool in ("velocity.python", "velocity.r", "velocity.runcommand"):
                        msgs += CODE_MSGS.get((id(c), nid), [])
                    _nerr[0] += sum(m["level"] == "error" for m in msgs)
                    node_msgs[nid] = msgs
                    yield json.dumps({"nodeId": nid, "status": "done",
                                      "rows": rows_out, "counts": counts, "ms": ms,
                                      **({"messages": msgs} if msgs else {})}) + "\n"
            run_ms = round((time.perf_counter() - t_all) * 1000, 1)
            security.audit("workflow.run.finished", user,
                           {"name": req.workflow.get("name", ""),
                            "nodesRun": nodes_run, "totalRows": total_rows,
                            "errors": _nerr[0], "ms": run_ms}, request)
            yield json.dumps({"done": True, "nodesRun": nodes_run,
                              "totalRows": total_rows,
                              "ms": run_ms}) + "\n"
        finally:
            c.close()

    return StreamingResponse(gen(), media_type="application/x-ndjson")


DEV_MSG = {"velocity.message", "velocity.test", "velocity.expectequal", "velocity.dynamicreplace"}


def _dev_messages(c, wf: dict, nid: str, overrides: dict, prior_errors: int) -> list:
    """Results-window messages of Message / Test / Expect Equal / Dynamic Replace."""
    from . import devtools
    token = engine_mod.CONSTANTS.set(engine_mod.constants_of(wf))
    try:
        comp = engine_mod.Compiler(wf, lambda s: view_name(s.replace("upload:", "")),
                                   _make_probe(c), overrides)
        return devtools.messages(c, comp, nid, prior_errors)
    finally:
        engine_mod.CONSTANTS.reset(token)


def _standard_messages(c, wf: dict, nid: str, tool: str, counts: dict, overrides: dict) -> list:
    """The summary line Designer prints for a tool (seen in a Control Container log):
    Text Input "1 record was output", Filter "1 records were True and 0 were False"."""
    if tool == "velocity.textinput":
        n = counts.get("output", 0)
        return [{"level": "info", "text": f"{n} record was output" if n == 1 else f"{n} records were output"}]
    if tool == "velocity.filter":
        def count(a):
            if a in counts:
                return counts[a]
            sql = overrides.get((nid, a)) or compile_workflow(
                wf, nid, a, lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c), overrides=overrides)
            return c.execute(f"SELECT count(*) FROM ({sql}) _f").fetchone()[0]
        return [{"level": "info", "text": f"{count('true')} records were True and {count('false')} were False"}]
    return []


MSG_TYPE = {"info": "Info", "warn": "Warning", "conv": "FieldConversionError", "error": "Error"}


def _control_log(cc_id: str, active: bool, kids: list, node_msgs: dict, order: list) -> list:
    """A Control Container's Log rows (ToolID, MessageType, Message): its activation, the
    messages of the tools inside it in run order, then completion. Nothing when inactive."""
    if not active:
        return []

    def tid(i):
        return int(i) if str(i).isdigit() else 0
    rows = [(tid(cc_id), "Info", "Control Container Activated.")]
    for k in [i for i in order if i in kids]:
        rows += [(tid(k), MSG_TYPE.get(m["level"], "Info"), m["text"]) for m in node_msgs.get(k, [])]
    return rows + [(tid(cc_id), "Info", "Control Container Completed.")]


def _api_output(c, wf: dict, nid: str, overrides: dict) -> list:
    """API Output: the stream as comma-delimited, quote-qualified text, one message per row
    (field names first), at most 255 characters each; a Blob shows as "N Bytes"."""
    sql = overrides.get((nid, "output")) or compile_workflow(
        wf, nid, "output", lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c), overrides=overrides)
    rel = c.execute(f"SELECT * FROM ({sql}) _a LIMIT 10000")
    head = [d[0] for d in rel.description]

    def cell(v):
        if isinstance(v, (bytes, bytearray, memoryview)):
            v = f"{len(bytes(v))} Bytes"
        return '"' + ("[Null]" if v is None else str(v)).replace('"', '""') + '"'  # as Designer prints it
    lines = [",".join(cell(h) for h in head)] + [",".join(cell(v) for v in r) for r in rel.fetchall()]
    return [{"level": "info", "text": ln[:255]} for ln in lines]


def _blob_name(cfg: dict, value, k: int) -> str:
    """Blob Output's file name for one record (Designer's Modify File Name options)."""
    base = re.split(r"[\\/]", str(cfg.get("fileName") or ""))[-1] or f"Blob_{k}"
    v = re.split(r"[\\/]", str(value or ""))[-1]
    mode = str(cfg.get("modify") or "FileName").lower()
    stem, ext = os.path.splitext(base)
    if not v:
        return base if k == 1 else f"{stem}_{k}{ext}"
    if mode == "prefix":
        return v + base
    if mode == "suffix":
        return f"{stem}{v}{ext}"
    return v  # FileName / Path: the field names the file


def _blob_output(c, wf: dict, nid: str, overrides: dict, user: dict) -> list:
    """Blob Output: write each record's Blob into a new file bundle owned by the runner."""
    cfg = next(n for n in wf["nodes"] if n["id"] == nid).get("config") or {}
    sql = overrides.get((nid, "output")) or compile_workflow(
        wf, nid, "output", lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c), overrides=overrides)
    blob, name = cfg.get("blobField") or "Blob", cfg.get("nameField") or ""
    pick = f'"{name}"' if name else "NULL"
    rows = c.execute(f'SELECT "{blob}", {pick} FROM ({sql}) _b').fetchall()
    items = [(_blob_name(cfg, nm, k), bytes(data)) for k, (data, nm) in enumerate(rows, 1) if data is not None]
    if not items:
        return [{"level": "warn", "text": "No Blob values to write."}]
    bid = bundles.new_id()
    info = bundles.add_files(DATA_DIR, bid, f"Blob Output {nid}", items)
    security.record_dataset(bid, user, info["name"])
    out = [{"level": "info", "text": f'{info["files"]} files written to the file bundle "{info["name"]}" '
                                     f"(id {bid}; download at /api/bundles/{bid}/download)"}]
    if info["files"] < len(items):
        out.append({"level": "warn", "text": f"{len(items) - info['files']} files were skipped: only "
                                             f"{', '.join(sorted(bundles.ALLOWED_EXT))} files are stored."})
    return out


def _descendants(edges: list, nid: str) -> "set[str]":
    out = set()
    frontier = {nid}
    while frontier:
        nxt = {e["target"] for e in edges if e["source"] in frontier} - out
        out |= nxt
        frontier = nxt
    return out


class InDbWriteRequest(BaseModel):
    workflow: dict
    nodeId: str
    table: str = ""
    mode: str = "create"  # create | replace


@app.post("/api/indb/write")
def indb_write(req: InDbWriteRequest, request: Request) -> dict[str, Any]:
    security.assert_workflow_access(req.workflow, _user(request))
    """In-DB Write: CREATE TABLE ... AS <composed remote SQL> — executes entirely
    on the remote database, no data crosses the wire."""
    nodes = {n["id"]: n for n in req.workflow.get("nodes", [])}
    node = nodes.get(req.nodeId)
    if not node or node.get("toolId") != "velocity.indb.write":
        raise HTTPException(400, "Not an In-DB Write node.")
    table = (req.table or (node.get("config") or {}).get("table") or "").strip()
    if not table:
        raise HTTPException(400, "Set a target table name.")
    c = con()
    register_views(c, _wf_ids(req.workflow))
    try:
        register_makegroups(c, req.workflow)
        sql, cid = _indb_compose(req.nodeId, nodes, req.workflow.get("edges", []),
                                 {"c": c, "workflow": req.workflow})
    except (CompileError, VelError) as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
    conn = CONNS.get(cid)
    if not conn:
        raise HTTPException(400, "Unknown connection for the In-DB chain.")
    parts = table.split(".")
    ident = ".".join(connectors.quote_ident(conn, p) for p in parts)
    if req.mode == "append":
        stmts = [f"INSERT INTO {ident} {sql}"]
    elif req.mode == "replace":
        stmts = [f"DROP TABLE IF EXISTS {ident}", f"CREATE TABLE {ident} AS {sql}"]
    else:  # create (fails if exists — Alteryx 'Create New Table' semantics)
        stmts = [f"CREATE TABLE {ident} AS {sql}"]
    try:
        connectors.exec_sql(conn, stmts)
        cnt = connectors.read_sql(conn, f"SELECT count(*) AS n FROM {ident}").to_pylist()[0]["n"]
    except connectors.ConnError as e:
        raise HTTPException(400, f"In-DB write failed: {e}") from e
    return {"ok": True, "table": table, "rows": int(cnt)}


class RenderRequest(BaseModel):
    workflow: dict
    nodeId: str
    title: str = ""
    groupBy: str = ""      # field -> one document per group (Alteryx 'separate reports')
    format: str = "json"   # json | zip | pdf  (grouped pdf -> zip of PDFs)
    limitDocs: int = 0     # grouped: build only the first N documents (preview); 0 = all


def nodes_of(workflow: dict) -> dict:
    return {n["id"]: n for n in workflow.get("nodes", [])}


def _group_scoped(workflow: dict, gfield: str, gval: "str | None") -> dict:
    """A copy of the workflow with the group filter pushed down to every SOURCE.

    Filtering the FINAL query only works when the group column survives to the end.
    It routinely does not — an Arrange that keeps no key fields drops it — and the
    report would then show every group's rows on every document. Pushing the filter
    onto the inputs scopes the whole chain, which is what Alteryx's per-record model
    does implicitly."""
    nodes = [dict(n) for n in workflow.get("nodes", [])]
    edges = [dict(e) for e in workflow.get("edges", [])]
    lit = "NULL" if gval is None else '"' + str(gval).replace('"', '""') + '"'
    op = "IsNull" if gval is None else "="
    # A group field is often a post-join alias (Input_#2_FileName). Raw sources
    # only carry the BASE column (FileName), so gate on that -- every branch of a
    # per-record report descends from the same source rows, so filtering the base
    # field there scopes the whole chain to the group. Plain (non-alias) fields
    # strip to themselves.
    import re as _re
    base_field = _re.sub(r"^Input_#\d+_", "", gfield)
    added = 0
    for n in list(nodes):
        if n.get("toolId") not in ("velocity.input", "velocity.dbinput", "velocity.directory",
                                   "velocity.s3input", "velocity.restinput", "velocity.deltaread"):
            continue
        gate = f"__grp_{n['id']}"
        expr = (f'ISNULL([{base_field}])' if gval is None
                else f'[{base_field}] = {lit}')
        nodes.append({"id": gate, "toolId": "velocity.filter",
                      "config": {"mode": "expression", "expression": expr}})
        for e in edges:
            if e["source"] == n["id"]:
                e["source"] = gate
        edges.append({"source": n["id"], "target": gate,
                      "sourceAnchor": "output", "targetAnchor": "input"})
        # rewire: everything that read the source now reads the gate's True branch
        for e in edges:
            if e["source"] == gate and e["target"] != gate:
                e["sourceAnchor"] = "true"
        added += 1
    _ = op, added
    return {"nodes": nodes, "edges": edges}


def _report_exec(c: duckdb.DuckDBPyConnection, workflow: dict,
                 gfield: "str | None" = None, gval: "str | None" = None,
                 cache: "dict | None" = None, store: "dict | None" = None,
                 stream: "tuple | None" = None):
    """exec_sql closure for the report builder: compile a node and fetch rows.
    With (gfield, gval) every fetch is filtered to that group — the mechanism
    behind Alteryx's 'Group Data Into Separate Reports' — applied only when the
    node actually exposes the column.

    `cache` (shared across every group of one render) memoises the base compile
    and column probe per (nid, anchor): the compiled SQL is identical for every
    group — only the WHERE literal differs — so grouping recompiles the chain once,
    not once per dealer."""
    scoped = _group_scoped(workflow, gfield, gval) if gfield else workflow
    # The group field is often a post-join alias (Input_#2_FileName); its base
    # column (FileName) is what survives on most branches, so scope on whichever
    # form a node actually exposes.
    base_gfield = re.sub(r"^Input_#\d+_", "", gfield) if gfield else gfield
    # The report builder re-requests the same data node many times while composing
    # one document (once per snippet field / table it feeds). The rows are identical
    # across those calls, so memoise the fetched result for this group's lifetime.
    _resmemo: dict = {}

    def _partition(ck: tuple, sql: str, cols0: list) -> tuple:
        """store[ck] = (temp table, group column) for a node that exposes the group
        field (either form); (None, None) when it does not. The node runs ONCE into
        the table; every group then reads its own rows with a millisecond lookup."""
        assert store is not None
        fcol = gfield if gfield in cols0 else (base_gfield if base_gfield in cols0 else None)
        return _mat_table(c, store, ck, sql, fcol)

    def _gwhere(fcol: str) -> tuple:
        qf = '"' + fcol.replace('"', '""') + '"'
        if gval is None:
            return f"{qf} IS NULL", []
        return f"CAST({qf} AS VARCHAR) = ?", [str(gval)]

    def _compiled(nid: str, anchor: str) -> tuple:
        """(sql, output columns) for a node — compiled once per request via `cache`."""
        ck = (nid, anchor)
        if cache is not None and ck in cache:
            return cache[ck]
        resolve = lambda s: view_name(s.replace("upload:", ""))     # noqa: E731
        probe = _make_probe(c)
        sql = compile_workflow(workflow, nid, anchor, resolve, probe=probe)
        try:
            cols0 = [m["name"] for m in probe(sql)]
        except Exception:  # noqa: BLE001
            cols0 = []
        if cache is not None:
            cache[ck] = (sql, cols0)
        return sql, cols0

    def exec_sql(nid: str, anchor: str, limit: int):
        rk = (nid, anchor, int(limit))
        if rk in _resmemo:
            return _resmemo[rk]
        resolve = lambda s: view_name(s.replace("upload:", ""))     # noqa: E731
        ck = (nid, anchor)
        sql, cols0 = _compiled(nid, anchor)
        if gfield and store is not None:
            # Grouped render: run each data node ONCE over every record and
            # partition the rows by the group key in memory. Alteryx's per-record
            # model does exactly this; re-executing the chain per group made a
            # 700-dealer letter run cost 700x the data work.
            tbl, fcol = _partition(ck, sql, cols0)
            if tbl is not None:
                where, params = _gwhere(fcol)
                q_sql = (f'SELECT * EXCLUDE (__vord) FROM "{tbl}" WHERE {where} '
                         f'ORDER BY __vord LIMIT {int(limit)}')
                q_par = params
            else:
                # No form of the group field on this node. Its per-customer pairing
                # is done by the snippet that reads it (a Table's Group By key is
                # linked to the group's record — see link_values), so serve the
                # rows unfiltered from a one-time materialisation. Recompiling a
                # source-gated copy of the workflow per group here cost ~0.5s a
                # document and could not bind when the field is derived mid-chain.
                ptbl = "_rq_" + re.sub(r"\W", "_", f"{nid}_{anchor}")
                if ("plain", ck) not in store:
                    c.execute(f'CREATE OR REPLACE TEMP TABLE "{ptbl}" AS ({sql})')
                    store[("plain", ck)] = ptbl
                q_sql, q_par = f'SELECT * FROM "{ptbl}" LIMIT {int(limit)}', []
            arr = c.execute(q_sql, q_par).arrow()
            cols = [f.name for f in arr.schema]
            data = {f.name: arr.column(i).to_pylist() for i, f in enumerate(arr.schema)}
            rows = [{k: _jsonable(data[k][r]) for k in cols} for r in range(arr.num_rows)]
            _resmemo[rk] = (cols, rows)
            return cols, rows
        if gfield:
            filt = gfield if gfield in cols0 else (base_gfield if base_gfield in cols0 else None)
            if filt:
                qf = '"' + filt.replace('"', '""') + '"'
                if gval is None:
                    sql = f"SELECT * FROM ({sql}) _g WHERE {qf} IS NULL"
                else:
                    lit = str(gval).replace("'", "''")
                    sql = f"SELECT * FROM ({sql}) _g WHERE CAST({qf} AS VARCHAR) = '{lit}'"
            else:
                # The group column did not survive this branch — an Arrange that
                # keeps no key fields drops it. Recompile against a copy of the
                # workflow whose SOURCES are gated, so the whole chain is scoped.
                # Only adopt it if it actually binds (the base field may be derived
                # mid-chain and absent at the raw source); otherwise this node is
                # shared/reference data that is identical for every group — leave it.
                try:
                    cand = compile_workflow(scoped, nid, anchor, resolve, probe=_make_probe(c))
                    c.execute(f"SELECT * FROM ({cand}) _bind LIMIT 0")
                    sql = cand
                except Exception:  # noqa: BLE001
                    pass                    # branch cannot be scoped; leave as-is
        arr = c.execute(f"SELECT * FROM ({sql}) _q LIMIT {int(limit)}").arrow()
        cols = [f.name for f in arr.schema]
        data = {f.name: arr.column(i).to_pylist() for i, f in enumerate(arr.schema)}
        rows = [{k: _jsonable(data[k][r]) for k in cols} for r in range(arr.num_rows)]
        _resmemo[rk] = (cols, rows)
        return cols, rows

    def link_values(col: str) -> "set | None":
        """Values of `col` on THIS group's records of the Render tool's incoming
        stream (matching the bare name or its Input_#N_ alias). A Table tool with
        'Group By Cust ID' produced one table per customer in Alteryx, and the join
        chain paired each with the dealer's record; this is that pairing — the
        dealer's letter gets the table for the dealer's Cust ID, not every
        customer's rows. None when not rendering per group."""
        if not gfield or store is None or stream is None:
            return None
        sn, sa = stream
        try:
            s_sql, cols_s = _compiled(sn, sa)
            tbl, fcol = _partition((sn, sa), s_sql, cols_s)   # materialised once; no wide fetch
        except Exception:  # noqa: BLE001
            return None
        if tbl is None:
            return None
        names = [n for n in cols_s if n == col or re.fullmatch(rf"Input_#\d+_{re.escape(col)}", n)]
        if not names:
            return None
        where, params = _gwhere(fcol)
        out: set = set()
        for n in names:
            qn = '"' + n.replace('"', '""') + '"'
            for (v,) in c.execute(f'SELECT DISTINCT {qn} FROM "{tbl}" WHERE {where} AND {qn} IS NOT NULL', params).fetchall():
                if str(v).strip() != "":
                    out.add(_linkkey(v))
        return out

    def linked_rows(nid: str, anchor: str, limit: int, col: str):
        """Rows of a snippet's data node whose `col` pairs with THIS group's record
        (see link_values), filtered in SQL against the node's one-time temp table —
        a 33k-row category table costs one indexed lookup per document instead of a
        full fetch + Python filter. None when not rendering per group or when the
        stream carries no form of `col`, so the caller falls back to exec_sql."""
        keys = link_values(col)
        if keys is None:
            return None
        rk = ("linked", nid, anchor, int(limit), col, tuple(sorted(keys)))
        if rk in _resmemo:
            return _resmemo[rk]
        sql, cols0 = _compiled(nid, anchor)
        if col not in cols0:
            return None
        ck = (nid, anchor)
        tbl, fcol = _partition(ck, sql, cols0)
        if tbl is None:
            tbl = "_rq_" + re.sub(r"\W", "_", f"{nid}_{anchor}")
            if ("plain", ck) not in store:
                c.execute(f'CREATE OR REPLACE TEMP TABLE "{tbl}" AS ({sql})')
                store[("plain", ck)] = tbl
            gwhere, gpar = "TRUE", []
        else:
            gwhere, gpar = _gwhere(fcol)
        qc = '"' + col.replace('"', '""') + '"'
        nums, strs = [], []
        for k in keys:
            try:
                nums.append(float(k))
            except ValueError:
                strs.append(k)
        preds, params = [], list(gpar)
        if nums:
            preds.append(f"TRY_CAST({qc} AS DOUBLE) IN ({', '.join('?' * len(nums))})")
            params += nums
        if strs:
            preds.append(f"lower(trim(CAST({qc} AS VARCHAR))) IN ({', '.join('?' * len(strs))})")
            params += strs
        if not preds:
            return (cols0, [])
        _ex = " EXCLUDE (__vord)" if tbl.startswith("_rp_") else ""
        _od = " ORDER BY __vord" if tbl.startswith("_rp_") else ""
        arr = c.execute(f'SELECT *{_ex} FROM "{tbl}" WHERE {gwhere} AND ({" OR ".join(preds)})'
                        f'{_od} LIMIT {int(limit)}', params).arrow()
        cols = [f.name for f in arr.schema]
        data = {f.name: arr.column(i).to_pylist() for i, f in enumerate(arr.schema)}
        rows = [{k: _jsonable(data[k][r]) for k in cols} for r in range(arr.num_rows)]
        _resmemo[rk] = (cols, rows)
        return cols, rows

    exec_sql.link_values = link_values  # type: ignore[attr-defined]
    exec_sql.linked_rows = linked_rows  # type: ignore[attr-defined]
    exec_sql.link_key = _linkkey        # type: ignore[attr-defined]

    # A Layout in 'All Records Combined' mode needs the unscoped stream; hand it a
    # sibling closure rather than threading a flag through every caller. The base
    # compile is group-independent, so the sibling shares the same cache.
    exec_sql.unscoped = _report_exec(c, workflow, cache=cache) if gfield else exec_sql  # type: ignore[attr-defined]
    return exec_sql


def _report_groups(c: duckdb.DuckDBPyConnection, workflow: dict, node_id: str,
                   gfield: str, cap: int = 500,
                   cache: "dict | None" = None, store: "dict | None" = None) -> list:
    """Distinct group values of the report's record stream.

    `cache`/`store` are the same dicts the per-group renders use, so the stream is
    compiled once and materialised once for the whole request — group discovery
    and every document then read the same temp table."""
    from . import report
    qf = '"' + gfield.replace('"', '""') + '"'
    vals: list = []
    seen: set = set()
    found_col = False
    probe = _make_probe(c)
    # data_nodes lists the Render tool's own incoming stream first: that is the
    # record set Alteryx splits into reports, so the FIRST node that exposes the
    # column defines the groups. Unioning every other data node's values as well
    # only added groups that never reach the render (and their compile cost).
    for nid, anchor in report.data_nodes(node_id, workflow):
        try:
            ck = (nid, anchor)
            if cache is not None and ck in cache:
                sql, cols0 = cache[ck]
            else:
                sql = compile_workflow(workflow, nid, anchor, lambda s: view_name(s.replace("upload:", "")), probe=probe)
                cols0 = [m["name"] for m in probe(sql)]
                if cache is not None:
                    cache[ck] = (sql, cols0)
            if gfield not in cols0:
                continue
            found_col = True
            src = f"({sql}) _g"
            if store is not None:
                tbl, _f = _mat_table(c, store, ck, sql, gfield)
                src = f'"{tbl}"'
            rows = c.execute(
                f"SELECT DISTINCT CAST({qf} AS VARCHAR) AS v FROM {src} ORDER BY 1 NULLS LAST LIMIT {cap + 1}"
            ).fetchall()
        except (CompileError, VelError):
            continue
        for (v,) in rows:
            key = "\x00null" if v is None else v
            if key not in seen:
                seen.add(key)
                vals.append(v)
        break
    if not found_col:
        raise HTTPException(400, f"No data in this report exposes the group column '{gfield}'.")
    if len(vals) > cap:
        raise HTTPException(400, f"Too many groups for '{gfield}' (over {cap}). Group by a coarser field.")
    return vals


def _group_context(c: duckdb.DuckDBPyConnection, workflow: dict, node_id: str,
                   gfield: str, gval: "str | None",
                   cache: "dict | None" = None, store: "dict | None" = None) -> dict:
    """First record of the group from the first data node that carries the group
    column — the substitution context for subject lines and To addresses."""
    from . import report
    ex = _report_exec(c, workflow, gfield, gval, cache=cache, store=store)
    for nid, anchor in report.data_nodes(node_id, workflow):
        try:
            cols, rows = ex(nid, anchor, 1)
        except (CompileError, VelError):
            continue
        if rows and gfield in cols:
            return rows[0]
    return {}


def _mat_table(c: duckdb.DuckDBPyConnection, store: dict, ck: tuple, sql: str,
               fcol: "str | None") -> tuple:
    """Materialise one report data node as a TEMP TABLE on this request's
    connection, once. Returns (table name, partition column) — or (None, None)
    when the node carries no form of that column and so cannot be split.

    The table holds the node's whole output, so it is independent of WHICH column
    a caller partitions on; only the returned column differs. Keying the entry on
    the column lets one render scope by the group field and by the record key
    without re-running the node."""
    key = ck + (fcol,)
    ent = store.get(key)
    if ent is not None:
        return ent
    if fcol is None:
        ent = (None, None)
    else:
        tbl = "_rp_" + re.sub(r"\W", "_", f"{ck[0]}_{ck[1]}")
        if ("__mat__", ck) not in store:
            # __vord preserves the stream's row order: a WHERE on a table has no
            # inherent order, and Alteryx emits its letters in record order.
            c.execute(f'CREATE OR REPLACE TEMP TABLE "{tbl}" AS '
                      f'(SELECT *, row_number() OVER () AS __vord FROM ({sql}))')
            store[("__mat__", ck)] = tbl
        ent = (tbl, fcol)
    store[key] = ent
    return ent


def _record_key_field(c: duckdb.DuckDBPyConnection, workflow: dict, sql: str,
                      stream_cols: list) -> "str | None":
    """The column on the Render tool's incoming stream that identifies ONE letter.

    Alteryx pairs each record's tables to it by the key those Report Tables group
    on, so the candidates are those group keys (a join may have renamed one to
    Input_#N_<key>). Several may be present at different grain — a customer key
    and the parent it rolls up to — and only the FINEST produces one letter per
    record: picking the parent merged six dealers into a single letter. Choose by
    distinct count, which is exactly that."""
    bases: list[str] = []
    for n in workflow.get("nodes", []):
        if n.get("toolId") in ("velocity.table", "velocity.chart"):
            g = str((n.get("config") or {}).get("groupBy") or "").strip()
            if g and g not in bases:
                bases.append(g)
    cands: list[str] = []
    for b in bases:
        if b in stream_cols:
            cands.append(b)
            continue
        alias = [x for x in stream_cols if re.fullmatch(rf"Input_#\d+_{re.escape(b)}", x)]
        if alias:
            cands.append(sorted(alias)[0])
    cands = list(dict.fromkeys(cands))
    if len(cands) <= 1:
        return cands[0] if cands else None
    sel = ", ".join('count(DISTINCT "' + x.replace('"', '""') + f'") AS c{i}'
                    for i, x in enumerate(cands))
    try:
        row = c.execute(f"SELECT {sel} FROM ({sql}) _s").fetchone()
    except Exception:  # noqa: BLE001 - cannot measure: keep the first candidate
        return cands[0]
    return cands[max(range(len(cands)), key=lambda i: row[i] or 0)]


def _linkkey(v: Any) -> str:
    """Join-key normaliser for pairing snippet rows with a group's record: a Cust ID
    arrives as 101643 from one branch and 101643.0 from another (Excel floats), so
    numbers compare as numbers and everything else as trimmed text."""
    s = str(v).strip()
    try:
        f = float(s.replace(",", ""))
        return repr(int(f)) if f == int(f) else repr(f)
    except (TypeError, ValueError, OverflowError):
        return s.lower()


def _safe_filename(name: str, ext: str) -> str:
    base = re.sub(r"[^\w\-. ()]", "_", str(name)).strip() or "report"
    return f"{base[:90]}.{ext}"


def _html_to_pdf(html_doc: str) -> "bytes | None":
    """HTML -> PDF. WeasyPrint first (renders our inline-SVG charts properly);
    xhtml2pdf as fallback (tables/text only — SVG is silently dropped there);
    None -> caller falls back to attaching HTML."""
    try:
        from weasyprint import HTML
        pdf = HTML(string=html_doc).write_pdf()
        if pdf and pdf.startswith(b"%PDF"):
            return pdf
    except Exception:  # noqa: BLE001 - not installed / render fault -> fallback
        pass
    try:
        import io
        from xhtml2pdf import pisa
        buf = io.BytesIO()
        result = pisa.CreatePDF(html_doc, dest=buf, encoding="utf-8")
        if result.err or not buf.getvalue().startswith(b"%PDF"):
            return None
        return buf.getvalue()
    except Exception:  # noqa: BLE001
        return None


def _pdf_batch(htmls: list) -> list:
    """Convert many documents to PDF across a process pool (one WeasyPrint per
    core); serial fallback keeps the result identical if the pool is unavailable."""
    if len(htmls) <= 1:
        return [_html_to_pdf(h) for h in htmls]
    try:
        from concurrent.futures import ProcessPoolExecutor
        workers = max(1, min(len(htmls), (os.cpu_count() or 2)))
        with ProcessPoolExecutor(max_workers=workers) as pool:
            return list(pool.map(_html_to_pdf, htmls, chunksize=4))
    except Exception:  # noqa: BLE001 - no fork / sandboxed: do it in-process
        return [_html_to_pdf(h) for h in htmls]


def _compose_grouped(c: duckdb.DuckDBPyConnection, workflow: dict, node_id: str, gby: str,
                     title0: str, page: dict, limit_docs: int = 0) -> tuple:
    """One HTML document per group value (Alteryx "separate reports"). Returns
    (docs, total group count); limit_docs > 0 builds only the first N (preview).
    Shared by /api/render and the letters-bundle builder."""
    from . import report
    # One report per group, Alteryx-style. Real dealer batches run into the
    # hundreds (the Performa workbook has ~700), so the ceiling is generous;
    # it only guards against grouping on an unintended high-cardinality key.
    compile_cache: dict = {}   # base compile is identical across groups
    part_store: dict = {}      # each data node executed once, split by group
    groups = _report_groups(c, workflow, node_id, gby, cap=5000,
                            cache=compile_cache, store=part_store)
    group_count = len(groups)
    if limit_docs and limit_docs > 0:
        groups = groups[:limit_docs]     # preview: the first document only
    docs = []
    dn = report.data_nodes(node_id, workflow)
    stream_node = dn[0] if dn else None   # the Render tool's incoming records

    # Alteryx renders the DataField once PER RECORD; the group only chooses the
    # file. One file can therefore hold several dealers' letters, each complete
    # with its own header band, name, tables and footer.
    rec_field = None
    if page.get("perRecord") and stream_node is not None:
        try:
            _sql, _cols = _compiled_for(c, workflow, stream_node, compile_cache)
            rec_field = _record_key_field(c, workflow, _sql, _cols)
        except Exception:  # noqa: BLE001 - cannot resolve: fall back to one per group
            rec_field = None
    brk = ('<div class="v-pagebreak"></div>'
           if str(page.get("recordSeparator") or "page") != "none" else "")

    for gv in groups:
        label = "(null)" if gv is None else str(gv)
        title = f"{title0 or 'Velocity Report'} — {label}"
        if rec_field:
            keys = _group_record_keys(c, workflow, gby, gv, rec_field,
                                      compile_cache, part_store, stream_node)
            bodies = [
                report.build_snippet(
                    node_id, workflow,
                    _report_exec(c, workflow, rec_field, k, cache=compile_cache,
                                 store=part_store, stream=stream_node))
                for k in keys]
            bodies = [b for b in bodies if b and b.strip()]
            html_g = report.render_document(node_id, workflow, None, title, page,
                                            bodies=bodies, separator=brk)
        else:
            html_g = report.render_document(
                node_id, workflow,
                _report_exec(c, workflow, gby, gv, cache=compile_cache,
                             store=part_store, stream=stream_node),
                title, page)
        docs.append({"group": label, "name": _safe_filename(label, "html"), "html": html_g})
    return docs, group_count


def _compiled_for(c: duckdb.DuckDBPyConnection, workflow: dict, node: tuple,
                  cache: dict) -> tuple:
    """(sql, columns) for a (node, anchor), reusing the render's compile cache."""
    if node in cache:
        return cache[node]
    probe = _make_probe(c)
    sql = compile_workflow(workflow, node[0], node[1],
                           lambda s_: view_name(s_.replace("upload:", "")), probe=probe)
    ent = (sql, [m["name"] for m in probe(sql)])
    cache[node] = ent
    return ent


def _group_record_keys(c: duckdb.DuckDBPyConnection, workflow: dict, gby: str, gv,
                       rec_field: str, cache: dict, store: dict, stream_node: tuple) -> list:
    """The record keys of one group, in stream order — one letter each."""
    ex = _report_exec(c, workflow, gby, gv, cache=cache, store=store, stream=stream_node)
    _cols, rows = ex(stream_node[0], stream_node[1], 100_000)
    out: list = []
    seen: set = set()
    for r in rows:
        v = r.get(rec_field)
        k = "\x00null" if v is None else str(v)
        if k not in seen:
            seen.add(k)
            out.append(v)

    def _order(v):
        """Alteryx emits a file's letters in record-key order (its joins sort by
        the join key). Numbers sort as numbers so 101350 precedes 1013500."""
        if v is None:
            return (2, 0.0, "")
        try:
            return (0, float(str(v).replace(",", "")), "")
        except (TypeError, ValueError):
            return (1, 0.0, str(v).lower())

    return sorted(out, key=_order)



# ------------------------------------------------------------ letters bundles
class BundleFromRender(BaseModel):
    workflow: dict
    nodeId: str
    title: str = ""
    name: str = ""


def _bundle_ids_visible(user: dict) -> "list[str]":
    allowed = security.visible_datasets(user)
    return [b for b in bundles.list_all(DATA_DIR) if allowed is None or b in allowed]


@app.get("/api/bundles")
def list_bundles(request: Request) -> list[dict]:
    out = []
    for bid in _bundle_ids_visible(_user(request)):
        try:
            out.append(bundles.summary(DATA_DIR, bid))
        except KeyError:
            continue
    return sorted(out, key=lambda b: b["name"].lower())


@app.post("/api/bundles")
async def upload_bundle(request: Request, files: list[UploadFile] = File(...),
                        bid: str = Form(""), name: str = Form("")) -> dict:
    """Upload a letters folder: many files at once (the browser sends a folder as
    individual files, in chunks for large folders — pass `bid` to keep adding to
    the same bundle) or a single .zip which is expanded server-side."""
    user = _user(request)
    created = False
    if bid:
        if not security.DSID_RE.match(bid):
            raise HTTPException(400, "Bad bundle id")
        security.assert_dataset_access(bid, user)
    else:
        bid, created = bundles.new_id(), True
    if not name:
        first = files[0].filename or "Letters"
        name = first.rsplit(".", 1)[0] if (len(files) == 1 and first.lower().endswith(".zip")) else "Letters"
    try:
        info = bundles.add_files(DATA_DIR, bid, name[:120], [(f.filename or "file", f.file) for f in files])
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    if created:
        security.record_dataset(bid, user, info["name"])
    security.audit("bundle.uploaded", user, {"bid": bid, "files": info["files"], "bytes": info["bytes"]}, request)
    return info


@app.get("/api/bundles/{bid}")
def get_bundle(bid: str, request: Request) -> dict:
    security.assert_dataset_access(bid, _user(request))
    try:
        return bundles.summary(DATA_DIR, bid)
    except KeyError:
        raise HTTPException(404, "Unknown bundle") from None


@app.get("/api/bundles/{bid}/download")
def download_bundle(bid: str, request: Request):
    """Every file of a bundle as one .zip (Blob Output's files, attachments)."""
    import io as _io
    import zipfile as _zip
    from fastapi.responses import Response
    security.assert_dataset_access(bid, _user(request))
    try:
        names = bundles.files(DATA_DIR, bid)
    except KeyError:
        raise HTTPException(404, "Unknown bundle") from None
    root = bundles.bundle_root(DATA_DIR) / bid / "files"
    buf = _io.BytesIO()
    with _zip.ZipFile(buf, "w", _zip.ZIP_DEFLATED) as z:
        for n in names:
            if (root / n).is_file():
                z.write(root / n, n)
    return Response(buf.getvalue(), media_type="application/zip",
                    headers={"Content-Disposition": f'attachment; filename="{bid}.zip"'})


@app.delete("/api/bundles/{bid}")
def delete_bundle(bid: str, request: Request) -> dict:
    security.assert_dataset_access(bid, _user(request))
    security.audit("bundle.deleted", _user(request), {"bid": bid}, request)
    return {"ok": bundles.delete(DATA_DIR, bid)}


@app.post("/api/bundles/from-render")
def bundle_from_render(req: BundleFromRender, request: Request) -> dict:
    """Build a letters bundle from this workflow's Render tool: every grouped
    document rendered to PDF (process pool) and stored server-side, so the Email
    tool can attach them by name without a download/re-upload round trip."""
    user = _user(request)
    security.assert_workflow_access(req.workflow, user)
    from . import report
    nodes = {n["id"]: n for n in req.workflow.get("nodes", [])}
    node_cfg = (nodes.get(req.nodeId) or {}).get("config") or {}
    if (nodes.get(req.nodeId) or {}).get("toolId") != "velocity.render":
        raise HTTPException(400, "Pick a Render tool.")
    gby = str(node_cfg.get("groupBy") or "").strip()
    c = con()
    register_views(c, _wf_ids(req.workflow))
    try:
        register_makegroups(c, req.workflow)
        register_indb(c, req.workflow, req.nodeId)
        register_predictive(c, req.workflow, req.nodeId)
        if gby:
            docs, _n = _compose_grouped(c, req.workflow, req.nodeId, gby, req.title, node_cfg, 0)
        else:
            html_doc = report.render_document(req.nodeId, req.workflow, _report_exec(c, req.workflow), req.title, node_cfg)
            docs = [{"group": req.title or "report", "name": _safe_filename(req.title or "report", "html"), "html": html_doc}]
    except (CompileError, VelError) as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
    pdfs = _pdf_batch([d["html"] for d in docs])
    items = []
    for d, pdf in zip(docs, pdfs):
        base = d["name"].rsplit(".", 1)[0]
        items.append((base + ".pdf", pdf) if pdf else (base + ".html", d["html"].encode("utf-8")))
    bid = bundles.new_id()
    info = bundles.add_files(DATA_DIR, bid, (req.name or f"Rendered: {req.title or 'report'}")[:120], items)
    security.record_dataset(bid, user, info["name"])
    security.audit("bundle.rendered", user, {"bid": bid, "files": info["files"]}, request)
    return info


@app.post("/api/render")
def render_report(req: RenderRequest, request: Request):
    security.assert_workflow_access(req.workflow, _user(request))
    security.audit("workflow.render", _user(request),
                   {"name": req.workflow.get("name", "")}, request)
    """Compose the reporting chain into a self-contained HTML document
    (browser-downloadable; print-to-PDF ready). Charts render as inline SVG.
    groupBy -> Alteryx 'Group Data Into Separate Reports': one document per
    group value, returned as a list (format=json) or a zip (format=zip)."""
    from . import report

    nodes = {n["id"]: n for n in req.workflow.get("nodes", [])}
    node_cfg = (nodes.get(req.nodeId) or {}).get("config") or {}
    gby = (req.groupBy or node_cfg.get("groupBy") or "").strip()

    c = con()
    register_views(c, _wf_ids(req.workflow))
    try:
        register_makegroups(c, req.workflow)
        register_indb(c, req.workflow, req.nodeId)
        register_predictive(c, req.workflow, req.nodeId)
        page = node_cfg                     # Render tool's own paper size / margins
        if not gby:
            html_doc = report.render_document(req.nodeId, req.workflow, _report_exec(c, req.workflow), req.title, page)
        else:
            docs, group_count = _compose_grouped(c, req.workflow, req.nodeId, gby, req.title, page, req.limitDocs)
    except (CompileError, VelError) as e:
        raise HTTPException(400, str(e)) from e
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Render failed: {e}") from e
    finally:
        c.close()
    from fastapi.responses import Response

    if not gby:
        if req.format == "pdf":
            pdf = _html_to_pdf(html_doc)
            if pdf is None:
                raise HTTPException(400, "PDF engine unavailable — download HTML and print to PDF instead.")
            fname = _safe_filename(req.title or "report", "pdf")
            return Response(content=pdf, media_type="application/pdf",
                            headers={"Content-Disposition": f'attachment; filename="{fname}"'})
        return {"html": html_doc, "title": req.title or "Velocity Report"}

    if req.format in ("zip", "pdf"):
        import io
        import zipfile
        as_pdf = req.format == "pdf"
        pdfs: list = [None] * len(docs)
        if as_pdf and docs:
            # WeasyPrint is CPU-bound Python, so threads gain nothing under the GIL;
            # a process pool turns a 700-letter batch from ~6 min serial into the
            # wall time of one core's share. Falls back to serial if the pool can't
            # start (restricted container).
            pdfs = _pdf_batch([d["html"] for d in docs])
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            used: set[str] = set()
            for d, pdf in zip(docs, pdfs):
                ext = "pdf" if as_pdf else "html"
                nm = d["name"].rsplit(".", 1)[0] + f".{ext}"
                k = 2
                while nm in used:
                    nm = d["name"].rsplit(".", 1)[0] + f"_{k}.{ext}"
                    k += 1
                used.add(nm)
                if as_pdf:
                    if pdf is None:  # engine down: ship HTML rather than nothing
                        nm = nm.rsplit(".", 1)[0] + ".html"
                        z.writestr(nm, d["html"])
                    else:
                        z.writestr(nm, pdf)
                else:
                    z.writestr(nm, d["html"])
        fname = _safe_filename(req.title or "velocity-reports", "zip")
        return Response(content=buf.getvalue(), media_type="application/zip",
                        headers={"Content-Disposition": f'attachment; filename="{fname}"'})
    return {"documents": [{"group": d["group"], "name": d["name"], "html": d["html"]} for d in docs],
            "title": req.title or "Velocity Report", "groupBy": gby, "groupCount": group_count}


@app.post("/api/chart")
def chart_svg(req: RenderRequest, request: Request) -> dict[str, Any]:
    security.assert_workflow_access(req.workflow, _user(request))
    """Render a Chart node to SVG using the SAME engine as reports — the preview
    is guaranteed to match the rendered document."""
    from .charts import svg_chart

    nodes = {n["id"]: n for n in req.workflow.get("nodes", [])}
    node = nodes.get(req.nodeId)
    CHARTABLE = {"velocity.chart", "velocity.scatterplot"}
    if not node or node.get("toolId") not in CHARTABLE:
        raise HTTPException(400, "Not a chartable node.")
    cfg = node.get("config", {}) or {}
    if node["toolId"] == "velocity.scatterplot":
        cfg = {"type": "scatter", "x": cfg.get("x"), "y": cfg.get("y")}
    ins = [e for e in req.workflow.get("edges", []) if e["target"] == req.nodeId and e["targetAnchor"] == "input"]
    if not ins:
        raise HTTPException(400, "Chart has no input.")
    c = con()
    register_views(c, _wf_ids(req.workflow))
    try:
        register_makegroups(c, req.workflow)
        register_indb(c, req.workflow, req.nodeId)
        register_predictive(c, req.workflow, req.nodeId)
        cols, rows = _report_exec(c, req.workflow)(ins[0]["source"], ins[0]["sourceAnchor"], 5000)
    except (CompileError, VelError) as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()
    x = cfg.get("x") or (cols[0] if cols else "")
    y = cfg.get("y") or (cols[1] if len(cols) > 1 else "")
    return {"svg": svg_chart({**cfg, "x": str(x), "y": str(y)}, rows), "points": len(rows)}



_ADDR_SPLIT = re.compile(r"[;,]")


def _column_attach_outbox(c: duckdb.DuckDBPyConnection, workflow: dict, node_id: str, cfg: dict,
                          subject_tpl: str, addr_re: "re.Pattern[str]") -> tuple:
    """Alteryx 'attachment from a field': one email per record (or per address),
    body = the Report Text upstream with [Field] filled from the record, attachment
    = the file named in a column, fetched from a letters bundle.

    Built for volume: ONE SQL pass over just the columns the mail needs, the body
    rendered ONCE as a template and substituted per record, and each attachment
    resolved by an O(1) index lookup — 10,000 records compose in seconds.
    Returns (outbox, skipped, info) where info carries per-record status for the
    preview and the counts the Send button is gated on."""
    from . import report
    bid = str(cfg.get("bundleId") or "").strip()
    attach_field = str(cfg.get("attachField") or "").strip()
    to_field = str(cfg.get("toField") or "").strip()
    cc_field = str(cfg.get("ccField") or "").strip()
    bcc_field = str(cfg.get("bccField") or "").strip()
    per_record = cfg.get("perRecord", True) is not False
    if not to_field:
        raise HTTPException(400, "Set the To column (the column holding each record's address).")
    if not attach_field:
        raise HTTPException(400, "Set the Attachment column (the column naming each record's file).")
    if not bid:
        raise HTTPException(400, "Pick the letters folder (upload it once, or build it from this workflow's Render tool).")
    try:
        binfo = bundles.summary(DATA_DIR, bid)
    except KeyError:
        raise HTTPException(404, "That letters folder no longer exists — upload it again.") from None
    # The records are whatever feeds the Email tool: follow its input back through
    # report tools (a Report Text or Layout passes the record straight through,
    # adding only a snippet field) to the first data-bearing node. This is NOT
    # data_nodes(): that helper looks for snippet SOURCES and would walk past a
    # Formula sitting downstream of the report chain — exactly where a Designer
    # workflow computes the attachment name.
    nmap = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])

    def stream_of(nid: str, depth: int = 0) -> "tuple | None":
        ins = [e for e in edges if e["target"] == nid]
        if not ins or depth > 40:
            return None
        src, anchor = ins[0]["source"], ins[0].get("sourceAnchor") or "output"
        if (nmap.get(src) or {}).get("toolId") in report.REPORT_TOOLS:
            return stream_of(src, depth + 1)
        return (src, anchor)

    st = stream_of(node_id)
    if st is None:
        raise HTTPException(400, "The Email tool has no input records.")
    sn, sa = st
    probe = _make_probe(c)
    resolve = lambda s_: view_name(s_.replace("upload:", ""))     # noqa: E731
    sql = compile_workflow(workflow, sn, sa, resolve, probe=probe)
    cols0 = [m["name"] for m in probe(sql)]
    for f, what in ((to_field, "To"), (attach_field, "Attachment")):
        if f not in cols0:
            raise HTTPException(400, f"{what} column {f!r} is not in the incoming records.")

    # Body rendered ONCE with every field left as its own [Field] token, then
    # filled per record in Python. Column names are HTML-escaped inside markup,
    # so the per-record row also answers to the escaped spelling.
    token_row = {k: f"[{k}]" for k in cols0}

    def token_exec(nid: str, anchor: str, limit: int):
        return cols0, [dict(token_row)]
    token_exec.unscoped = token_exec  # type: ignore[attr-defined]
    # The body is the Report Text (or Layout) wired DIRECTLY into the Email tool —
    # Alteryx's "Body: from field". Rendering the whole chain would drag the entire
    # letter in through the Formula that names the attachment.
    direct = [e["source"] for e in edges if e["target"] == node_id]
    parts = [report.build_snippet(d, workflow, token_exec, solo=True) for d in direct
             if (nmap.get(d) or {}).get("toolId") in report.REPORT_TOOLS]
    body_inner = "".join(parts) or "<p>Please find the attached report.</p>"
    body_tpl = ("<!doctype html><html><head><meta charset='utf-8'><style>"
                "body{font-family:Barlow,Inter,'Segoe UI',Arial,sans-serif;color:#000;font-size:13px;line-height:1.45}"
                ".v-text p{margin:0}</style></head><body>" + body_inner + "</body></html>")

    # Only the columns the mail actually uses travel from the engine.
    need = {to_field, attach_field} | {f for f in (cc_field, bcc_field) if f}
    for m in re.finditer(r"\[([^\[\]]+)\]", subject_tpl + body_tpl):
        k = html.unescape(m.group(1))
        k = k if k in cols0 else k.rsplit(":", 1)[0]
        if k in cols0:
            need.add(k)
    cap = min(max(int(cfg.get("cap", 10000) or 10000), 1), 50000)
    sel = ", ".join('"' + k.replace('"', '""') + '"' for k in cols0 if k in need)
    arr = c.execute(f"SELECT {sel} FROM ({sql}) _m LIMIT {cap + 1}").arrow()
    cols = [f.name for f in arr.schema]
    data = {f.name: arr.column(i).to_pylist() for i, f in enumerate(arr.schema)}
    nrows = arr.num_rows
    if nrows > cap:
        raise HTTPException(400, f"More than {cap} records; raise 'Max emails per run' on the Email tool if intended.")

    def addrs(v: Any) -> tuple:
        good, bad = [], []
        for a in _ADDR_SPLIT.split(str(v or "")):
            a = a.strip()
            if not a:
                continue
            (good if addr_re.match(a) else bad).append(a)
        return good, bad

    outbox: list[dict] = []
    skipped: list[dict] = []
    records: list[dict] = []
    missing: list[dict] = []
    by_addr: dict[str, dict] = {}
    for i in range(nrows):
        row = {k: _jsonable(data[k][i]) for k in cols}
        label = str(i + 1)
        to_ok, _to_bad = addrs(row.get(to_field))
        if not to_ok:
            skipped.append({"group": label, "reason": f"invalid or missing address in {to_field!r}: {str(row.get(to_field) or '')[:60]!r}"})
            records.append({"row": i + 1, "to": str(row.get(to_field) or ""), "subject": "",
                            "attachment": str(row.get(attach_field) or ""), "status": "invalid"})
            continue
        cc_ok, _cc_bad = addrs(row.get(cc_field)) if cc_field else ([], [])
        bcc_ok, _bcc_bad = addrs(row.get(bcc_field)) if bcc_field else ([], [])
        cc_ok += addrs(cfg.get("cc"))[0]          # fixed CC / BCC typed on the tool
        bcc_ok += addrs(cfg.get("bcc"))[0]
        aval = row.get(attach_field)
        path = bundles.resolve(DATA_DIR, bid, aval)
        row_ext = dict(row)
        row_ext.update({html.escape(k): v for k, v in row.items()})
        subject = report.substitute(subject_tpl, row)
        if path is None:
            missing.append({"row": i + 1, "to": ", ".join(to_ok), "attachment": str(aval or "")})
            records.append({"row": i + 1, "to": ", ".join(to_ok), "subject": subject,
                            "attachment": str(aval or ""), "status": "missing"})
            continue
        att = {"name": path.name, "path": str(path), "type": path.suffix.lstrip(".").lower() or "bin"}
        records.append({"row": i + 1, "to": ", ".join(to_ok), "subject": subject, "attachment": path.name, "status": "ready"})
        key = ", ".join(to_ok).lower()
        if not per_record and key in by_addr:
            ex = by_addr[key]
            if att["path"] not in {a["path"] for a in ex["attachments"]}:
                ex["attachments"].append(att)
            continue
        item = {"group": label, "to": ", ".join(to_ok), "cc": ", ".join(cc_ok), "bcc": ", ".join(bcc_ok),
                "subject": subject, "html": report.substitute(body_tpl, row_ext, escape=True),
                "attach_name": att["name"], "attach_bytes": b"", "attach_type": att["type"],
                "attachments": [att]}
        outbox.append(item)
        by_addr.setdefault(key, item)
    info = {"attachMode": "column", "bundle": binfo,
            "counts": {"records": nrows, "ready": len(outbox), "missing": len(missing), "invalid": len(skipped)},
            "records": records[:2000], "missing": missing[:500],
            "bodyPreview": outbox[0]["html"] if outbox else body_tpl}
    return outbox, skipped, info


class EmailRequest(BaseModel):
    workflow: dict
    nodeId: str
    # optional overrides; defaults come from the node's config
    to: str = ""
    subject: str = ""
    dryRun: bool = False  # compose + report recipients WITHOUT sending


@app.post("/api/report/email")
def email_report(req: EmailRequest, request: Request) -> dict[str, Any]:
    security.assert_workflow_access(req.workflow, _user(request))
    security.audit("email.requested", _user(request),
                   {"dryRun": bool(getattr(req, "dryRun", True)),
                    "emailEnabled": os.environ.get("VELOCITY_ALLOW_EMAIL", "") == "1"},
                   request)
    """Email tool: render this node's report chain and send it via SMTP.
    SMTP settings live on the node config (smtpHost/smtpPort/smtpUser/smtpPass/
    fromAddr/encryption) — Alteryx-style 'runs as the last tool'."""
    import smtplib
    from email.mime.multipart import MIMEMultipart
    from email.mime.text import MIMEText
    from . import report

    from email.mime.application import MIMEApplication

    nodes = {n["id"]: n for n in req.workflow.get("nodes", [])}
    node = nodes.get(req.nodeId)
    if not node or node.get("toolId") != "velocity.emailsend":
        raise HTTPException(400, "Not an Email tool node.")
    cfg = node.get("config", {}) or {}
    # HARD KILL-SWITCH: outbound email is OFF unless VELOCITY_ALLOW_EMAIL=1.
    # When off, the endpoint always behaves as a dry run — it composes the
    # outbox and returns the recipients for review, but never opens an SMTP
    # session, no matter what the node config or the caller's dryRun flag says.
    # The .yxmd recipient lists are live D'Decor customers; this makes an
    # accidental send impossible by default.
    email_enabled = os.environ.get("VELOCITY_ALLOW_EMAIL", "") == "1"
    send = (not req.dryRun) and email_enabled
    mode = (cfg.get("mode") or "single").lower()
    gby = (cfg.get("groupBy") or "").strip()
    to_field = (cfg.get("toField") or "").strip()
    subject_tpl = (req.subject or cfg.get("subject") or "Velocity Report").strip()
    attach_report = bool(cfg.get("attachReport", mode == "pergroup"))
    attach_fmt = (cfg.get("attachFormat") or "html").lower()
    attach_tpl = (cfg.get("attachName") or "").strip()
    cap = min(max(int(cfg.get("cap", 200) or 200), 1), 1000)
    # SMTP settings: the tool's fields, else the server's environment
    # (VELOCITY_SMTP_HOST/PORT/USER/PASS/ENCRYPTION/FROM) — so credentials can
    # live in .env on the server instead of inside a workflow file.
    env = os.environ.get
    host = connectors._resolve_host((cfg.get("smtpHost") or env("VELOCITY_SMTP_HOST", "")).strip())
    if not host and send:
        raise HTTPException(400, "Set the SMTP server on the Email tool (or VELOCITY_SMTP_HOST on the server).")
    port = int(cfg.get("smtpPort") or env("VELOCITY_SMTP_PORT", "") or 25)
    user = (cfg.get("smtpUser") or env("VELOCITY_SMTP_USER", "")).strip()
    pw = cfg.get("smtpPass") or env("VELOCITY_SMTP_PASS", "")
    sender = (cfg.get("fromAddr") or env("VELOCITY_SMTP_FROM", "") or user or "velocity@ddecor.local").strip()
    enc = (cfg.get("encryption") or env("VELOCITY_SMTP_ENCRYPTION", "") or "none").lower()
    addr_re = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    # ---- compose every message (per group, or one) BEFORE touching SMTP ----
    outbox: list[dict] = []   # {group, to, subject, html, attach_name, attach_bytes, attach_type}
    skipped: list[dict] = []
    colinfo: "dict | None" = None
    attach_mode = str(cfg.get("attachMode") or "render").lower()
    c = con()
    register_views(c, _wf_ids(req.workflow))
    try:
        register_makegroups(c, req.workflow)
        register_indb(c, req.workflow, req.nodeId)
        register_predictive(c, req.workflow, req.nodeId)
        if attach_mode == "column":
            outbox, skipped, colinfo = _column_attach_outbox(c, req.workflow, req.nodeId, cfg, subject_tpl, addr_re)
            if send and colinfo["counts"]["missing"] and str(cfg.get("onMissing") or "block") != "skip":
                raise HTTPException(400, f"{colinfo['counts']['missing']} record(s) have no matching file in the "
                                         "letters folder. Fix the names, or set 'If a file is missing' to 'skip those records'.")
        elif mode == "pergroup":
            if not gby:
                raise HTTPException(400, "Per-group email: set the Group by field.")
            if not to_field:
                raise HTTPException(400, "Per-group email: set the To field (column holding each recipient's address).")
            _ecache: dict = {}   # compile once, materialise once, for the whole merge
            _estore: dict = {}
            groups = _report_groups(c, req.workflow, req.nodeId, gby, cap=1000,
                                    cache=_ecache, store=_estore)
            if len(groups) > cap:
                raise HTTPException(400, f"{len(groups)} groups exceeds the send cap ({cap}). Raise 'cap' on the Email tool if intended.")
            _edn = report.data_nodes(req.nodeId, req.workflow)
            _estream = _edn[0] if _edn else None
            for gv in groups:
                label = "(null)" if gv is None else str(gv)
                ctx = _group_context(c, req.workflow, req.nodeId, gby, gv, cache=_ecache, store=_estore)
                to = str(ctx.get(to_field) or "").strip()
                if not addr_re.match(to):
                    skipped.append({"group": label, "reason": f"invalid or missing address in '{to_field}': {to!r}"})
                    continue
                subject = report.substitute(subject_tpl, ctx)
                html_doc = report.render_document(
                    req.nodeId, req.workflow,
                    _report_exec(c, req.workflow, gby, gv, cache=_ecache, store=_estore,
                                 stream=_estream), subject,
                    nodes_of(req.workflow).get(req.nodeId, {}).get("config") or {})
                item = {"group": label, "to": to, "subject": subject, "html": html_doc,
                        "attach_name": "", "attach_bytes": b"", "attach_type": ""}
                if attach_report:
                    base = report.substitute(attach_tpl, ctx).strip() if attach_tpl else label
                    if attach_fmt == "pdf":
                        pdf = _html_to_pdf(html_doc)
                        if pdf:
                            item.update(attach_name=_safe_filename(base, "pdf"),
                                        attach_bytes=pdf, attach_type="pdf")
                    if not item["attach_bytes"]:  # pdf unavailable -> self-contained HTML
                        item.update(attach_name=_safe_filename(base, "html"),
                                    attach_bytes=html_doc.encode("utf-8"), attach_type="html")
                outbox.append(item)
        else:
            to = (req.to or cfg.get("to") or "").strip()
            # 'To field' in single mode: gather EVERY address in that column and
            # send one message to all of them (Alteryx 'email the whole list').
            if not to and to_field:
                addrs, bad = [], 0
                for v in _report_groups(c, req.workflow, req.nodeId, to_field, cap=5000):
                    a = str(v or "").strip()
                    if addr_re.match(a):
                        if a not in addrs:
                            addrs.append(a)
                    elif a:
                        bad += 1
                if not addrs:
                    raise HTTPException(400, f"No valid email addresses in column '{to_field}'.")
                if bad:
                    skipped.append({"group": "", "reason": f"{bad} invalid address(es) in '{to_field}' skipped"})
                to = ", ".join(addrs)
            if not to:
                raise HTTPException(400, "Set a To address, or pick a To field (column of addresses).")
            html_doc = report.render_document(req.nodeId, req.workflow, _report_exec(c, req.workflow), subject_tpl,
                                              nodes_of(req.workflow).get(req.nodeId, {}).get("config") or {})
            item = {"group": "", "to": to, "subject": subject_tpl, "html": html_doc,
                    "attach_name": "", "attach_bytes": b"", "attach_type": ""}
            if attach_report:
                base = attach_tpl or (req.subject or "report")
                if attach_fmt == "pdf":
                    pdf = _html_to_pdf(html_doc)
                    if pdf:
                        item.update(attach_name=_safe_filename(base, "pdf"), attach_bytes=pdf, attach_type="pdf")
                if not item["attach_bytes"]:
                    item.update(attach_name=_safe_filename(base, "html"),
                                attach_bytes=html_doc.encode("utf-8"), attach_type="html")
            outbox.append(item)
    except (CompileError, VelError) as e:
        raise HTTPException(400, str(e)) from e
    finally:
        c.close()

    if not send:
        return {"ok": True, "dryRun": True,
                "emailDisabled": not email_enabled,
                "reason": ("outbound email is disabled on this server "
                           "(set VELOCITY_ALLOW_EMAIL=1 to enable)")
                          if not email_enabled else "dry run requested",
                "wouldSend": len(outbox),
                "recipients": [{"group": m["group"], "to": m["to"], "subject": m["subject"],
                                "attachment": m["attach_name"]} for m in outbox[:5000]],
                "skipped": skipped[:2000], **(colinfo or {})}

    # ---- one SMTP session for the whole batch ----
    sent: list[dict] = []
    errors: list[dict] = []
    try:
        if enc in ("ssl", "ssl/tls"):
            smtp = smtplib.SMTP_SSL(host, port, timeout=30)
        else:
            smtp = smtplib.SMTP(host, port, timeout=30)
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"SMTP connection failed: {e}") from e
    try:
        if enc == "starttls":
            smtp.starttls()
        if user:
            smtp.login(user, pw)
        def _connect():
            sm = smtplib.SMTP_SSL(host, port, timeout=30) if enc in ("ssl", "ssl/tls") else smtplib.SMTP(host, port, timeout=30)
            if enc == "starttls":
                sm.starttls()
            if user:
                sm.login(user, pw)
            return sm

        for m in outbox:
            msg = MIMEMultipart("mixed")
            msg["Subject"], msg["From"], msg["To"] = m["subject"], sender, m["to"]
            if m.get("cc"):
                msg["Cc"] = m["cc"]
            alt = MIMEMultipart("alternative")
            alt.attach(MIMEText("This report is best viewed in an HTML-capable client.", "plain"))
            alt.attach(MIMEText(m["html"], "html"))
            msg.attach(alt)
            atts = m.get("attachments") or ([{"name": m["attach_name"], "bytes": m["attach_bytes"], "type": m["attach_type"]}]
                                            if m.get("attach_bytes") else [])
            for a in atts:
                data = a.get("bytes") or (Path(a["path"]).read_bytes() if a.get("path") else b"")
                if not data:
                    continue
                sub = {"pdf": "pdf",
                       "xlsx": "vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       "docx": "vnd.openxmlformats-officedocument.wordprocessingml.document"}.get(a.get("type", ""), "octet-stream")
                part = MIMEApplication(data, _subtype=sub)
                part.add_header("Content-Disposition", "attachment", filename=a["name"])
                msg.attach(part)
            rcpts = [x.strip() for f in ("to", "cc", "bcc") for x in str(m.get(f) or "").split(",") if x.strip()]
            try:
                try:
                    smtp.sendmail(sender, rcpts, msg.as_string())
                except smtplib.SMTPServerDisconnected:
                    smtp = _connect()          # long batches outlive idle windows: reconnect once
                    smtp.sendmail(sender, rcpts, msg.as_string())
                sent.append({"group": m["group"], "to": m["to"], "subject": m["subject"]})
            except Exception as e:  # noqa: BLE001 - keep sending the rest of the batch
                errors.append({"group": m["group"], "to": m["to"], "error": str(e)[:200]})
    finally:
        try:
            smtp.quit()
        except Exception:  # noqa: BLE001
            pass
    return {"ok": not errors, "sent": len(sent), "recipients": sent,
            "skipped": skipped, "errors": errors}


@app.post("/api/schema")
def schema_only(req: RunRequest, request: Request) -> dict[str, Any]:
    security.assert_workflow_access(req.workflow, _user(request))
    """Fast schema-only fetch for column pickers: compile the node and read its
    output columns via LIMIT 0 — NO count(*) and NO data scan, so dropdowns load
    instantly and never contend on the DB lock the way a full run does."""
    c = con()
    register_views(c, _wf_ids(req.workflow))
    schema: list[dict[str, str]] = []
    try:
        register_makegroups(c, req.workflow)
        register_indb(c, req.workflow, req.nodeId, schema_only=True)
        register_predictive(c, req.workflow, req.nodeId)
        sql = compile_workflow(req.workflow, req.nodeId, req.anchor, lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c))
        arr = c.execute(f"SELECT * FROM ({sql}) _q LIMIT 0").arrow()
        schema = [{"name": f.name, "type": _simple_type(str(f.type))} for f in arr.schema]
    except Exception:  # noqa: BLE001 - incomplete/invalid upstream -> empty schema, not an error
        schema = []
    finally:
        c.close()
    return {"schema": schema}


class QueryRequest(BaseModel):
    sql: str
    limit: int = 200
    offset: int = 0


@app.post("/api/query")
def query(req: QueryRequest) -> dict[str, Any]:
    c = con()
    register_views(c)
    try:
        arr = c.execute(f"SELECT * FROM ({req.sql}) _q LIMIT {int(req.limit)} OFFSET {int(req.offset)}").arrow()
    except Exception as e:  # noqa: BLE001
        c.close()
        raise HTTPException(400, str(e)) from e
    c.close()
    return _arrow_to_payload(arr, arr.num_rows)


@app.post("/api/profile")
def profile(req: RunRequest) -> dict[str, Any]:
    """Per-column stats computed over the ENTIRE result (not a preview sample):
    real distinct/unique counts, null/empty counts, min/max/mean, top values,
    and a numeric histogram."""
    c = con()
    register_views(c, _wf_ids(req.workflow))
    req.workflow = _expand_batch_macros(c, req.workflow)
    register_makegroups(c, req.workflow)
    try:
        register_indb(c, req.workflow, req.nodeId)
        register_predictive(c, req.workflow, req.nodeId)
        sql = compile_workflow(req.workflow, req.nodeId, req.anchor, lambda s: view_name(s.replace("upload:", "")), probe=_make_probe(c))
    except (CompileError, VelError) as e:
        c.close()
        raise HTTPException(400, str(e)) from e
    try:
        c.execute(f"CREATE OR REPLACE TEMP TABLE __prof AS SELECT * FROM ({sql}) _q")
        # DESCRIBE gives proper DuckDB SQL type names (BIGINT/DOUBLE/DATE/…);
        # cursor.description type codes do NOT and would misclassify every column.
        desc = c.execute("DESCRIBE __prof").fetchall()
        total = c.execute("SELECT count(*) FROM __prof").fetchone()[0]
        out: list[dict[str, Any]] = []
        for d in desc:
            name, coltype = d[0], str(d[1])
            qn = '"' + name.replace('"', '""') + '"'
            simple = _simple_type(coltype)
            numeric = simple in ("int", "float")
            extra = f", min({qn}), max({qn}), avg(TRY_CAST({qn} AS DOUBLE))" if numeric else ""
            row = c.execute(
                f"SELECT count({qn}), count(DISTINCT {qn}), "
                f"count(*) FILTER (WHERE {qn} IS NOT NULL AND trim(CAST({qn} AS VARCHAR)) = ''){extra} "
                f"FROM __prof"
            ).fetchone()
            nn, distinct, empties = row[0], row[1], row[2]
            mn = mx = mean = None
            if numeric:
                mn, mx, mean = row[3], row[4], row[5]
            top = c.execute(
                f"SELECT CAST({qn} AS VARCHAR), count(*) FROM __prof "
                f"WHERE {qn} IS NOT NULL GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 5"
            ).fetchall()
            hist: list[int] = []
            if numeric and mn is not None and mx is not None and float(mx) > float(mn):
                bins, lo, span = 16, float(mn), float(mx) - float(mn)
                hrows = c.execute(
                    f"SELECT least({bins - 1}, greatest(0, floor((TRY_CAST({qn} AS DOUBLE) - {lo}) / {span} * {bins})))::INT, count(*) "
                    f"FROM __prof WHERE {qn} IS NOT NULL GROUP BY 1"
                ).fetchall()
                hist = [0] * bins
                for b, ct in hrows:
                    if b is not None:
                        hist[int(b)] = ct
            out.append({
                "name": name, "type": simple, "count": total, "nonNull": nn,
                "nulls": total - nn, "empties": empties, "distinct": distinct,
                "min": float(mn) if mn is not None else None,
                "max": float(mx) if mx is not None else None,
                "mean": float(mean) if mean is not None else None,
                "top": [{"value": v if v is not None else "", "count": ct} for v, ct in top],
                "hist": hist,
            })
        c.execute("DROP TABLE IF EXISTS __prof")
        return {"total": total, "columns": out}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raise HTTPException(400, f"Profile error: {e}") from e
    finally:
        c.close()


def _arrow_to_payload(arr, total: int) -> dict[str, Any]:
    schema = [{"name": f.name, "type": _simple_type(str(f.type))} for f in arr.schema]
    cols = {f.name: arr.column(i).to_pylist() for i, f in enumerate(arr.schema)}
    n = arr.num_rows
    rows = [{f["name"]: _jsonable(cols[f["name"]][r]) for f in schema} for r in range(n)]
    return {"schema": schema, "rows": rows, "total": total}


def _jsonable(v: Any) -> Any:
    if v is None:
        return None
    if isinstance(v, bool) or isinstance(v, (int, float, str)):
        return v
    import decimal
    if isinstance(v, decimal.Decimal):
        # DuckDB HUGEINT (e.g. sum of ints) / DECIMAL arrive as Decimal — keep numeric,
        # not stringified. Integral -> int, else float.
        return int(v) if v == v.to_integral_value() else float(v)
    return str(v)
