"""DuckDB Python UDFs for the Parse category.

These run row-wise inside the DuckDB pipeline (no materialization) and use only
the Python standard library, so no extra Docker dependencies are needed. XML is
converted to JSON so the rest of parsing can reuse DuckDB's native JSON functions.
"""
from __future__ import annotations
import json
import xml.etree.ElementTree as ET
from typing import Any


def _xml_to_obj(e: ET.Element) -> Any:
    d: dict[str, Any] = {}
    for k, v in e.attrib.items():
        d["@" + k] = v
    kids = list(e)
    for ch in kids:
        cj = _xml_to_obj(ch)
        tag = ch.tag
        if tag in d:
            if not isinstance(d[tag], list):
                d[tag] = [d[tag]]
            d[tag].append(cj)
        else:
            d[tag] = cj
    txt = (e.text or "").strip()
    if txt and not kids and not e.attrib:
        return txt
    if txt:
        d["#text"] = txt
    return d


def xml_to_json(s: str | None) -> str | None:
    """Parse an XML string to a JSON string. Returns NULL on blank/invalid."""
    if s is None:
        return None
    s2 = s.strip()
    if not s2:
        return None
    try:
        root = ET.fromstring(s2)
    except Exception:  # noqa: BLE001 - malformed XML must never crash the query
        return None
    return json.dumps({root.tag: _xml_to_obj(root)})


def json_flatten(s: str | None) -> list[dict[str, str | None]]:
    """Flatten a JSON string to Alteryx-style (name, value) leaf rows.

    Nested objects use dot paths; array elements use numeric indices
    (e.g. items.0.price). Returns [] on blank/invalid JSON (so an unnest of the
    result simply yields no rows for that record — never a NULL/crash).
    """
    if s is None:
        return []
    s2 = s.strip()
    if not s2:
        return []
    try:
        obj = json.loads(s2)
    except Exception:  # noqa: BLE001
        return []
    out: list[dict[str, str | None]] = []

    def walk(o: Any, path: str) -> None:
        if isinstance(o, dict):
            if not o:
                out.append({"name": path, "value": None})
            for k, v in o.items():
                walk(v, f"{path}.{k}" if path else str(k))
        elif isinstance(o, list):
            if not o:
                out.append({"name": path, "value": None})
            for i, v in enumerate(o):
                walk(v, f"{path}.{i}" if path else str(i))
        elif isinstance(o, bool):
            out.append({"name": path, "value": "True" if o else "False"})
        elif o is None:
            out.append({"name": path, "value": None})
        else:
            out.append({"name": path, "value": str(o)})

    walk(obj, "")
    return out


def title_case(s: str | None) -> str | None:
    """Alteryx Title Case: capitalize the 1st letter of every word (rest lowered).
    Matches Postgres initcap semantics — apostrophes split words (o'brien -> O'Brien)."""
    if s is None:
        return None
    import re
    return re.sub(r"[^\W_]+", lambda m: m.group(0)[0].upper() + m.group(0)[1:], s.lower())


def register_udfs(c) -> None:
    """Register the Parse UDFs on a DuckDB connection (idempotent)."""
    for name, fn, args, ret in (
        ("xml_to_json", xml_to_json, ["VARCHAR"], "VARCHAR"),
        ("json_flatten", json_flatten, ["VARCHAR"], "STRUCT(name VARCHAR, value VARCHAR)[]"),
        ("title_case", title_case, ["VARCHAR"], "VARCHAR"),
    ):
        try:
            # null_handling='special' lets the UDF receive NULL args and return NULL
            # (e.g. xml_to_json on malformed/blank XML) without a runtime error.
            c.create_function(name, fn, args, ret, null_handling="special")
        except Exception:  # noqa: BLE001 - already registered on this connection
            pass
