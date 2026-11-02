"""Results-window messages of Designer's Developer tools, worded exactly as Designer
prints them (wording taken from Alteryx's engine and checked against a real run in
backend/tests/test_tools_truth.py).

messages(con, compiler, node_id, prior_errors) -> [{"level": info|warn|conv|error, "text"}]
"""
from __future__ import annotations

import datetime as dt
import math

from .engine import Compiler, alteryx_field, q, vel_to_sql

LEVEL = {"Message": "info", "Warning": "warn", "FieldConversionError": "conv", "Error": "error",
         "ErrorStop": "error", "FileInput": "info", "FileOutput": "info", "FileOutputV2": "info"}
MAX_MESSAGES = 1000  # ponytail: a Filter message on millions of rows would flood the panel


def ayx_text(v) -> str:
    """A value as Designer writes it into a message."""
    if v is None:
        return "[Null]"
    if isinstance(v, bool):
        return "True" if v else "False"
    if isinstance(v, float):
        if math.isfinite(v) and v == int(v) and abs(v) < 1e15:
            return str(int(v))
        return f"{v:.15g}"
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, (bytes, bytearray, memoryview)):
        return bytes(v).hex().upper()
    return str(v)


def messages(con, comp: Compiler, node_id: str, prior_errors: int = 0) -> list[dict]:
    node = comp.nodes[node_id]
    fn = {"velocity.message": _message, "velocity.test": _test, "velocity.expectequal": _expect_equal,
          "velocity.dynamicreplace": _dynreplace}.get(node["toolId"])
    return fn(con, comp, node_id, node.get("config") or {}, prior_errors) if fn else []


def _message(con, comp, nid, cfg, _prior):
    inp = comp.one_input(nid)
    level = LEVEL.get(cfg.get("type") or "Message", "info")
    expr = vel_to_sql(cfg.get("expression") or "''")
    numbered = f"SELECT *, row_number() OVER () AS \"_RecordNumber_\" FROM ({inp}) _m"
    when = cfg.get("when") or "First"
    if when == "Filter":
        where = f"WHERE COALESCE(CAST(({vel_to_sql(cfg.get('filter') or '0')}) AS BOOLEAN), FALSE)"
        if cfg.get("type") == "ErrorStop":
            where += " ORDER BY \"_RecordNumber_\" LIMIT 1"
        else:
            where += f" ORDER BY \"_RecordNumber_\" LIMIT {MAX_MESSAGES}"
    elif when == "First":
        where = "ORDER BY \"_RecordNumber_\" LIMIT 1"
    else:  # Last, and All (AMP runs 'after all downstream tools' as 'after last record')
        where = "ORDER BY \"_RecordNumber_\" DESC LIMIT 1"
    rows = con.execute(f"SELECT CAST(({expr}) AS VARCHAR) FROM ({numbered}) _n {where}").fetchall()
    return [{"level": level, "text": r[0] if r[0] is not None else ""} for r in rows]


def _test(con, comp, nid, cfg, prior):
    if cfg.get("dontReportSubsequent", True) and prior:
        return []  # 'Don't report errors if there are other errors in the workflow'
    edges = [e for e in comp.edges if e["target"] == nid]
    conn = {e.get("name") or f"#{k + 1}": comp.sql_for(e["source"], e["sourceAnchor"]) for k, e in enumerate(edges)}
    count = lambda c: con.execute(f"SELECT count(*) FROM ({conn[c]}) _t").fetchone()[0]  # noqa: E731
    out, counts = [], []  # Designer reports record-count failures last: they are only known at the end
    for line in str(cfg.get("tests") or "").splitlines():
        if not line.strip():
            continue
        name, c, kind, val = ([p.strip() for p in line.split("|", 3)] + ["", "", ""])[:4]
        if c not in conn:
            out.append({"level": "error", "text": f"No tests are configured for input {c}"})
            continue
        if kind == "RecCountValue":
            n = count(c)
            if str(n) != str(val).strip():
                counts.append({"level": "error",
                            "text": f'The test "{name}" failed: ExpectedNumRecords=={val}, NumRecords({c})=={n}'})
        elif kind == "RecCountMatch":
            n, m = count(c), count(val) if val in conn else 0
            if n != m:
                counts.append({"level": "error", "text": f'The test "{name}" failed: TargetNumRecords({val})=={m}, '
                                                      f"NumRecords({c})=={n}"})
        elif kind in ("ExpAll", "ExpFirst"):
            cond = f"COALESCE(CAST(({vel_to_sql(val or '0')}) AS BOOLEAN), FALSE)"
            body = f"(SELECT * FROM ({conn[c]}) _t LIMIT 1)" if kind == "ExpFirst" else f"({conn[c]})"
            if con.execute(f"SELECT count(*) FROM {body} _u WHERE NOT {cond}").fetchone()[0]:
                out.append({"level": "error", "text": f'The test "{name}" failed'})
        else:
            out.append({"level": "error", "text": f'For test {name}, Unknown test type "{kind}"'})
    return out + counts


_FAMILY = {"Byte": "int", "Int16": "int", "Int32": "int", "Int64": "int", "Float": "float", "Double": "float",
           "String": "str", "WString": "str", "V_String": "str", "V_WString": "str"}


def _type_name(raw: str) -> str:
    t, size, scale = alteryx_field(raw)
    if t == "FixedDecimal":
        return f"{t} {size}.{scale}"
    return f"{t} {size}" if _FAMILY.get(t) == "str" else t


def _clip(e: str, a: str) -> tuple[str, str]:
    """Long strings show a little context around the first difference."""
    d = next((i for i, (x, y) in enumerate(zip(e, a)) if x != y), min(len(e), len(a)))
    lo = max(0, d - 12)

    def cut(s):
        return ("..." if lo else "") + s[lo:d + 12] + ("..." if d + 12 < len(s) else "")
    return cut(e), cut(a)


def _expect_equal(con, comp, nid, _cfg, _prior):
    side = {a: comp.inputs(nid, a) for a in ("expected", "actual")}
    if not side["expected"] or not side["actual"]:
        return [{"level": "error", "text": "Missing Incoming Connection"}]
    meta, rows = {}, {}
    for a in side:
        rel = con.sql(f"SELECT * FROM ({comp.sql_for(*side[a][0])}) _x")
        meta[a] = [(n, str(t)) for n, t in zip(rel.columns, rel.types)]
        rows[a] = rel.fetchall()
    errs: list[str] = []
    en = [n for n, _ in meta["expected"]]
    an = [n for n, _ in meta["actual"]]
    el, al = {n.lower(): i for i, n in enumerate(en)}, {n.lower(): i for i, n in enumerate(an)}
    errs += [f"Expected field was missing: {n}" for n in en if n.lower() not in al]
    errs += [f"Actual field was not expected: {n}" for n in an if n.lower() not in el]
    common_e = [n for n in en if n.lower() in al]
    common_a = [n for n in an if n.lower() in el]
    if [n.lower() for n in common_e] != [n.lower() for n in common_a]:
        k = next(i for i, (x, y) in enumerate(zip(common_e, common_a)) if x.lower() != y.lower())
        pre = "..., " if k else ""
        errs.append(f"Different field order. Expected: {pre}{', '.join(common_e[k:])}; "
                    f"Actual: {pre}{', '.join(common_a[k:])}")
    fields = []
    for n in common_e:
        et, at = meta["expected"][el[n.lower()]][1], meta["actual"][al[n.lower()]][1]
        ef, af = alteryx_field(et)[0], alteryx_field(at)[0]
        if _FAMILY.get(ef, ef) != _FAMILY.get(af, af):
            errs.append(f"Field {n} is expected to be type {_type_name(et)}, but is actually type {_type_name(at)}")
        else:
            fields.append((n, el[n.lower()], al[n.lower()], ef))
    for r, (er, ar) in enumerate(zip(rows["expected"], rows["actual"]), 1):
        for n, i, j, t in fields:
            e, a = er[i], ar[j]
            if e == a:
                continue
            if e is None:
                why = "Expected NULL, Actual is not NULL"
            elif a is None:
                why = "Expected not NULL, Actual is NULL"
            elif t == "Blob":
                why = "Expected Blob does not match Actual"
            elif _FAMILY.get(t) == "str":
                ce, ca = _clip(str(e), str(a))
                why = f'Expected "{ce}", Actual "{ca}"'
            else:
                why = f"Expected {ayx_text(e)}, Actual {ayx_text(a)}"
            errs.append(f"Record {r} field {n}: {why}")
    d = len(rows["actual"]) - len(rows["expected"])
    if d:
        errs.append(f"Actual had {'more' if d > 0 else 'fewer'} records than expected: {abs(d)}")
    out = [{"level": "error", "text": e} for e in errs[:4]]
    if len(errs) > 4:
        out.append({"level": "error", "text": f"Total errors: {len(errs)} (suppressed messages beyond limit 4)"})
    return out


def _dynreplace(con, comp, nid, cfg, _prior):
    if (cfg.get("unmatched") or "warn").lower() != "warn":
        return []
    inp, rules, _types = comp.dynreplace_rules(nid)
    out = []
    for name, rs in rules:
        hit = " OR ".join(f"COALESCE({c}, FALSE)" for c, _, _ in rs)
        for (v,) in con.execute(f"SELECT {q(name)} FROM ({inp}) _d WHERE NOT ({hit}) LIMIT {MAX_MESSAGES}").fetchall():
            out.append({"level": "warn", "text": f'Unmatched value "{ayx_text(v)}" in field "{name}".'})
    return out
