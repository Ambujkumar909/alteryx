"""Reporting engine — Alteryx-style snippets, web-native output.

Reporting tools produce HTML snippets; Layout arranges them; Render composes a
self-contained, presentation-quality HTML document (print-to-PDF friendly).
Charts render as inline SVG so reports are fully portable (no JS, no CDN).

Batched reporting (Alteryx 'Group Data Into Separate Reports'): a groupBy field
on the Render/Email node produces ONE DOCUMENT PER GROUP — every data-bearing
snippet in the chain is filtered to the group, and Report Text substitutes
[FieldName] placeholders from the group's first row.
"""
from __future__ import annotations
import html
import re
from datetime import datetime, timezone
from typing import Any, Callable

from .charts import svg_chart

# exec_sql(node_id, anchor, limit) -> (columns: list[str], rows: list[dict])
ExecFn = Callable[[str, str, int], tuple[list[str], list[dict]]]

_PLACEHOLDER = re.compile(r"\[([^\[\]]{1,80})\]")


def substitute(text: str, row: "dict | None") -> str:
    """Alteryx Report Text field embedding: [FieldName] -> value from the record.
    Unknown names stay verbatim (they may be literal brackets)."""
    if not row:
        return text

    def _sub(m: "re.Match[str]") -> str:
        key = m.group(1)
        if key in row:
            v = row[key]
            return "" if v is None else str(v)
        return m.group(0)

    return _PLACEHOLDER.sub(_sub, text)


def data_nodes(node_id: str, workflow: dict) -> list[tuple[str, str]]:
    """(node_id, anchor) pairs for every DATA-bearing node the report chain reads:
    inputs of table/chart snippets, text-tool inputs, and plain data nodes feeding
    Render directly. Used for group discovery and mail-merge context."""
    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def walk(nid: str, depth: int = 0) -> None:
        if nid in seen or depth > 20 or nid not in nodes:
            return
        seen.add(nid)
        tool = nodes[nid].get("toolId", "")
        ins = [(e["source"], e["sourceAnchor"]) for e in edges
               if e["target"] == nid and e["targetAnchor"] == "input"]
        if tool in ("velocity.table", "velocity.chart", "velocity.textbox"):
            out.extend(ins)
        elif tool in REPORT_TOOLS:
            for s, _a in ins:
                walk(s, depth + 1)
        else:
            out.append((nid, "output"))

    walk(node_id)
    # dedupe, keep order
    uniq: list[tuple[str, str]] = []
    for p in out:
        if p not in uniq:
            uniq.append(p)
    return uniq

REPORT_TOOLS = {
    "velocity.table", "velocity.chart", "velocity.textbox", "velocity.image",
    "velocity.headerfooter", "velocity.layout", "velocity.render", "velocity.emailsend",
}

PALETTE = ["#7c3aed", "#a78bfa", "#5b21b6", "#c4b5fd", "#8b5cf6", "#ddd6fe", "#6d28d9", "#ede9fe"]


def esc(s: Any) -> str:
    return html.escape("" if s is None else str(s))


def _num(v: Any) -> float | None:
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return float(str(v).replace(",", "").replace("$", "").replace("₹", "").replace("€", "").replace("£", ""))
    except (TypeError, ValueError):
        return None


# ------------------------------ snippet builder ------------------------------
def build_snippet(node_id: str, workflow: dict, exec_sql: ExecFn, depth: int = 0) -> str:
    if depth > 20:
        return '<div class="v-empty">Report too deeply nested.</div>'
    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])
    node = nodes.get(node_id)
    if not node:
        return ""
    tool = node.get("toolId", "")
    cfg = node.get("config", {}) or {}

    def inputs(anchor: str = "input") -> list[str]:
        return [e["source"] for e in edges if e["target"] == node_id and e["targetAnchor"] == anchor]

    def child_snippets() -> list[str]:
        return [build_snippet(s, workflow, exec_sql, depth + 1) for s in inputs()]

    if tool == "velocity.textbox":
        raw = cfg.get("text", "")
        srcs = inputs()
        if srcs and _PLACEHOLDER.search(raw or ""):
            # Alteryx Report Text: embed [FieldName] values from the first record
            _cols, rows = exec_sql(srcs[0], "output", 1)
            raw = substitute(raw, rows[0] if rows else None)
        txt = esc(raw).replace("\n", "<br/>")
        return f'<div class="v-text">{txt}</div>'

    if tool == "velocity.image":
        src = esc(cfg.get("src", ""))
        cap = esc(cfg.get("caption", ""))
        capel = f'<figcaption>{cap}</figcaption>' if cap else ""
        return f'<figure class="v-img"><img src="{src}" alt="{cap}"/>{capel}</figure>' if src else ""

    if tool == "velocity.headerfooter":
        hdr = esc(cfg.get("header", ""))
        ftr = esc(cfg.get("footer", ""))
        inner = "".join(child_snippets())
        out = ""
        if hdr:
            out += f'<div class="v-hdr">{hdr}</div>'
        out += inner
        if ftr:
            out += f'<div class="v-ftr">{ftr}</div>'
        return out

    if tool == "velocity.layout":
        kids = child_snippets()
        ori = cfg.get("orientation", "vertical")
        if ori == "horizontal":
            cells = "".join(f'<div class="v-cell">{k}</div>' for k in kids)
            return f'<div class="v-row">{cells}</div>'
        return "".join(f'<div class="v-stack">{k}</div>' for k in kids)

    if tool == "velocity.chart":
        srcs = inputs()
        if not srcs:
            return '<div class="v-empty">Chart has no input.</div>'
        cols, rows = exec_sql(srcs[0], "output", 500)
        x = cfg.get("x") or (cols[0] if cols else "")
        y = cfg.get("y") or (cols[1] if len(cols) > 1 else "")
        title = esc(cfg.get("title", ""))
        svg = svg_chart({**cfg, "x": str(x), "y": str(y)}, rows)
        t = f'<h3 class="v-ttl">{title}</h3>' if title else ""
        return f'<div class="v-chart">{t}{svg}</div>'

    if tool == "velocity.table":
        srcs = inputs()
        if not srcs:
            return '<div class="v-empty">Table has no input.</div>'
        max_rows = max(1, int(cfg.get("maxRows", 100) or 100))
        title = esc(cfg.get("title", ""))
        t = f'<h3 class="v-ttl">{title}</h3>' if title else ""

        def one_table(cols: list[str], rows: list[dict], more: bool) -> str:
            thead = "".join(f"<th>{esc(c)}</th>" for c in cols)
            body = "".join("<tr>" + "".join(f"<td>{esc(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows)
            note = f'<div class="v-more">… and more rows (showing first {max_rows:,})</div>' if more else ""
            return f'<table class="v-tbl"><thead><tr>{thead}</tr></thead><tbody>{body}</tbody></table>{note}'

        gby = (cfg.get("groupBy") or "").strip()
        if gby:
            # Alteryx Table 'Group By': one table per group value, headed by it
            cols, rows = exec_sql(srcs[0], "output", 100_000)
            if gby not in cols:
                return f'<div class="v-empty">Table group-by column "{esc(gby)}" not found.</div>'
            groups: dict[str, list[dict]] = {}
            for r in rows:
                groups.setdefault("(null)" if r.get(gby) is None else str(r.get(gby)), []).append(r)
            parts = [t]
            for gv in list(groups)[:100]:
                grows = groups[gv]
                parts.append(f'<h4 class="v-grp">{esc(gv)}</h4>'
                             + one_table(cols, grows[:max_rows], len(grows) > max_rows))
            return f'<div class="v-tblwrap">{"".join(parts)}</div>'

        cols, rows = exec_sql(srcs[0], "output", max_rows + 1)
        more = len(rows) > max_rows
        return f'<div class="v-tblwrap">{t}{one_table(cols, rows[:max_rows], more)}</div>'

    if tool in ("velocity.render", "velocity.emailsend"):
        return "".join(child_snippets())

    # any plain data node feeding Render directly -> auto table snippet
    cols, rows = exec_sql(node_id, "output", 101)
    more = len(rows) > 100
    rows = rows[:100]
    thead = "".join(f"<th>{esc(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{esc(r.get(c))}</td>" for c in cols) + "</tr>" for r in rows)
    note = '<div class="v-more">… and more rows (showing first 100)</div>' if more else ""
    return f'<div class="v-tblwrap"><table class="v-tbl"><thead><tr>{thead}</tr></thead><tbody>{body}</tbody></table>{note}</div>'


_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:Inter,'Segoe UI',Arial,sans-serif;color:#1c1830;background:#fff;padding:36px;max-width:960px;margin:0 auto}
.v-report>*+*{margin-top:22px}
.v-banner{border-bottom:3px solid #7c3aed;padding-bottom:12px;margin-bottom:26px}
.v-banner h1{font-size:24px;letter-spacing:-0.01em}
.v-banner .meta{color:#6b7280;font-size:12px;margin-top:4px}
.v-ttl{font-size:15px;margin-bottom:8px;color:#2a2350}
.v-text{font-size:14px;line-height:1.55}
.v-hdr{font-size:18px;font-weight:700;border-left:4px solid #7c3aed;padding:6px 12px;background:#f6f3ff;border-radius:4px}
.v-ftr{font-size:11px;color:#6b7280;border-top:1px solid #e5e7eb;padding-top:8px}
.v-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.v-tbl th{background:#7c3aed;color:#fff;text-align:left;padding:7px 10px;font-weight:600}
.v-tbl td{padding:6px 10px;border-bottom:1px solid #eee}
.v-tbl tr:nth-child(even) td{background:#faf9ff}
.v-more{font-size:11px;color:#8b8b9d;padding:6px 2px}
.v-grp{font-size:13px;margin:14px 0 6px;color:#4c3d8f;border-left:3px solid #a78bfa;padding-left:8px}
.v-row{display:flex;gap:18px;align-items:flex-start}
.v-row .v-cell{flex:1;min-width:0}
.v-stack+.v-stack{margin-top:18px}
.v-img img{max-width:100%;border-radius:6px}
.v-img figcaption{font-size:11px;color:#6b7280;margin-top:4px}
.v-empty{color:#9ca3af;font-style:italic;font-size:13px}
.v-foot{margin-top:40px;padding-top:10px;border-top:1px solid #e5e7eb;color:#9ca3af;font-size:11px}
@media print{body{padding:12px}}
"""


def render_document(node_id: str, workflow: dict, exec_sql: ExecFn, title: str = "") -> str:
    body = build_snippet(node_id, workflow, exec_sql)
    t = esc(title or "Velocity Report")
    stamp = datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{t}</title><style>{_CSS}</style></head><body>"
        f"<div class='v-banner'><h1>{t}</h1><div class='meta'>Generated {stamp} · Velocity</div></div>"
        f"<div class='v-report'>{body}</div>"
        "<div class='v-foot'>Velocity · D'Decor Data Platform</div>"
        "</body></html>"
    )
