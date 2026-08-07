"""Seed a LOCAL PostgreSQL with diverse dummy tables to test Velocity's
Input-from-Postgres connector.

Credentials (never hard-coded / never pasted in chat):
  Reads, in priority order:
    1. backend/scripts/pg.env   (a local, git-ignored file you create)
    2. environment variables PGHOST / PGPORT / PGUSER / PGPASSWORD / PGDATABASE

pg.env format (one KEY=VALUE per line):
    PGHOST=localhost
    PGPORT=5432
    PGUSER=postgres
    PGPASSWORD=your_password_here
    PGDATABASE=postgres

Run:  backend/.venv/Scripts/python.exe backend/scripts/seed_pg.py
"""
from __future__ import annotations
import os
import sys
from datetime import date, timedelta
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

HERE = Path(__file__).resolve().parent


def load_env() -> dict[str, str]:
    cfg = {"PGHOST": "localhost", "PGPORT": "5432", "PGUSER": "postgres",
           "PGPASSWORD": "", "PGDATABASE": "postgres"}
    envf = HERE / "pg.env"
    if envf.exists():
        for line in envf.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            cfg[k.strip().upper()] = v.strip()
    for k in cfg:
        if os.environ.get(k):
            cfg[k] = os.environ[k]
    return cfg


DDL = """
DROP SCHEMA IF EXISTS velocity_demo CASCADE;
CREATE SCHEMA velocity_demo;

CREATE TABLE velocity_demo.customers (
    customer_id   INTEGER PRIMARY KEY,
    name          TEXT,
    city          TEXT,
    country       TEXT,
    segment       TEXT,
    credit_limit  NUMERIC(12,2),
    active        BOOLEAN,
    created_at    DATE
);

CREATE TABLE velocity_demo.products (
    sku          TEXT PRIMARY KEY,
    name         TEXT,
    category     TEXT,
    price        NUMERIC(10,2),
    in_stock     INTEGER,
    launch_date  DATE
);

CREATE TABLE velocity_demo.orders (
    order_id      BIGINT PRIMARY KEY,
    customer_id   INTEGER,
    order_date    DATE,
    dispatch_date DATE,            -- deliberately NULL for un-dispatched orders
    status        TEXT,
    amount        NUMERIC(12,2)
);

CREATE TABLE velocity_demo.order_items (
    order_id   BIGINT,
    sku        TEXT,
    qty        INTEGER,
    unit_price NUMERIC(10,2)
);

-- adversarial table: unicode, nulls, empty strings, money-as-text, special chars
CREATE TABLE velocity_demo.edge_cases (
    id          INTEGER,
    label       TEXT,
    money_text  TEXT,
    notes       TEXT,
    ratio       DOUBLE PRECISION,
    ts          TIMESTAMP
);
"""

CITIES = [("Mumbai", "India"), ("Delhi", "India"), ("Bengaluru", "India"),
          ("London", "UK"), ("New York", "USA"), ("Dubai", "UAE"), ("Süd", "DE")]
SEGMENTS = ["Retail", "Wholesale", "Interior Designer", "Export"]
CATS = ["Curtains", "Upholstery", "Cushions", "Wallpaper", "Bed Linen"]
STATUSES = ["PLACED", "PACKED", "OUT_FOR_DELIVERY", "DELIVERED", "CANCELLED"]


def seed(cfg: dict[str, str]) -> None:
    conn = psycopg2.connect(
        host=cfg["PGHOST"], port=int(cfg["PGPORT"]), user=cfg["PGUSER"],
        password=cfg["PGPASSWORD"], dbname=cfg["PGDATABASE"], connect_timeout=5,
    )
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(DDL)

    base = date(2024, 4, 1)

    # customers (200) — deterministic, some unicode names, some NULL city
    custs = []
    for i in range(1, 201):
        city, country = CITIES[i % len(CITIES)]
        custs.append((
            i,
            ["Aarav", "Diya", "café Décor", "日本 Interiors", "O'Brien & Co", "Zoë"][i % 6] + f" {i}",
            city if i % 17 else None,           # some NULL cities
            country,
            SEGMENTS[i % len(SEGMENTS)],
            round(10000 + (i * 137.5) % 90000, 2),
            (i % 5 != 0),                       # ~20% inactive
            base + timedelta(days=(i * 3) % 400),
        ))
    execute_values(cur,
        "INSERT INTO velocity_demo.customers VALUES %s", custs)

    # products (60)
    prods = []
    for i in range(1, 61):
        prods.append((
            f"SKU-{1000 + i}",
            f"{CATS[i % len(CATS)]} Model {i}",
            CATS[i % len(CATS)],
            round(299 + (i * 53.7) % 5000, 2),
            (i * 7) % 500,
            base + timedelta(days=(i * 11) % 300),
        ))
    execute_values(cur,
        "INSERT INTO velocity_demo.products VALUES %s", prods)

    # orders (5000) — ~25% NULL dispatch_date (un-dispatched), mixed statuses
    orders = []
    for i in range(1, 5001):
        od = base + timedelta(days=i % 400)
        dispatched = (i % 4 != 0)               # 25% not dispatched
        dd = (od + timedelta(days=(i % 6) + 1)) if dispatched else None
        orders.append((
            1_000_000 + i,
            (i % 200) + 1,
            od,
            dd,
            STATUSES[i % len(STATUSES)],
            round(500 + (i * 91.3) % 45000, 2),
        ))
    execute_values(cur,
        "INSERT INTO velocity_demo.orders VALUES %s", orders, page_size=1000)

    # order_items (~12000)
    items = []
    for i in range(1, 5001):
        for j in range((i % 3) + 1):            # 1..3 items per order
            items.append((
                1_000_000 + i,
                f"SKU-{1000 + ((i + j) % 60) + 1}",
                (j + 1) * ((i % 5) + 1),
                round(199 + ((i + j) * 37.1) % 4000, 2),
            ))
    execute_values(cur,
        "INSERT INTO velocity_demo.order_items VALUES %s", items, page_size=2000)

    # edge_cases (12) — the nasty stuff
    edge = [
        (1, "normal", "$1,234.56", "plain note", 0.5, "2026-01-15 10:30:00"),
        (2, "unicode", "₹9,999.00", "café ☕ 日本 façade", 1.25, "2026-02-01 00:00:00"),
        (3, "null money", None, None, None, None),
        (4, "empty", "", "", 0.0, "2026-03-03 23:59:59"),
        (5, "euro", "€2.300,50", "sep, with, commas", -3.14, "2026-04-04 12:00:00"),
        (6, "quote", "£500", "O'Brien said \"hi\"", 99.99, "2026-05-05 06:15:00"),
        (7, "big", "1234567.89", "x" * 500, 1e9, "2026-06-06 06:06:06"),
        (8, "neg", "-42", "negative ratio", -0.001, "2026-07-07 07:07:07"),
        (9, "zero", "0", "zero", 0.0, "2026-08-08 08:08:08"),
        (10, "tabby", "\t99\t", "has\ttabs", 2.0, "2026-09-09 09:09:09"),
        (11, "newline", "12", "line1\nline2", 3.5, "2026-10-10 10:10:10"),
        (12, None, "5", None, None, "2026-11-11 11:11:11"),
    ]
    execute_values(cur,
        "INSERT INTO velocity_demo.edge_cases VALUES %s", edge)

    # report
    for t in ["customers", "products", "orders", "order_items", "edge_cases"]:
        cur.execute(f"SELECT count(*) FROM velocity_demo.{t}")
        print(f"  velocity_demo.{t}: {cur.fetchone()[0]:,} rows")
    cur.close()
    conn.close()


def main() -> int:
    cfg = load_env()
    if not cfg["PGPASSWORD"]:
        print("ERROR: no password. Create backend/scripts/pg.env with PGPASSWORD=... "
              "(and PGUSER/PGDATABASE if not postgres/postgres), then re-run.")
        return 2
    try:
        seed(cfg)
    except psycopg2.OperationalError as e:
        print(f"CONNECTION FAILED ({cfg['PGUSER']}@{cfg['PGHOST']}:{cfg['PGPORT']}/{cfg['PGDATABASE']}): {e}")
        return 1
    print(f"\nDone. Schema 'velocity_demo' seeded in database '{cfg['PGDATABASE']}'.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
