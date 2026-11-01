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


def substitute(text: str, row: "dict | None", escape: bool = False) -> str:
    """Alteryx Report Text field embedding: [FieldName] -> value from the record.

    PCXML also writes the reference as [FieldName:A] — the trailing ':<token>' is
    a rendering modifier, so an exact miss falls back to the name before the last
    colon. Unknown names stay verbatim (they may be literal brackets).

    escape=True HTML-escapes the substituted value, for when the surrounding text
    is markup rather than plain text."""
    if not row:
        return text

    def _sub(m: "re.Match[str]") -> str:
        key = m.group(1)
        if key not in row and ":" in key:
            base = key.rsplit(":", 1)[0]
            if base in row:
                key = base
        if key in row:
            v = row[key]
            s = "" if v is None else str(v)
            return esc(s) if escape else s
        return m.group(0)

    return _PLACEHOLDER.sub(_sub, text)


def report_sources(nid: str, nodes: dict, edges: list, depth: int = 0,
                   seen: "set[str] | None" = None) -> list[str]:
    """Report-tool nodes reachable upstream through intervening DATA tools.

    Alteryx models a report snippet as a FIELD on the record, so Designer threads
    snippets through Join / Unique / Filter / Block Until Done to pair them up per
    customer before rendering. Velocity models reports as a tree of snippets, so
    those data tools carry nothing renderable of their own — but the chain must not
    dead-end at them. Treat such a tool as transparent and render the report tools
    behind it.

    The pairing those joins performed is implicit here: every snippet in the chain
    is filtered to the same group by the Render tool's group field. Row-level
    filtering applied to snippet records is therefore NOT reproduced — see the
    report chain notes in backend/tests/README.md.
    """
    if seen is None:
        seen = set()
    if nid in seen or depth > 20:
        return []
    seen.add(nid)
    out: list[str] = []
    for e in edges:
        if e["target"] != nid:
            continue
        s = e["source"]
        if nodes.get(s, {}).get("toolId") in REPORT_TOOLS:
            if s not in out:
                out.append(s)
        else:
            for k in report_sources(s, nodes, edges, depth + 1, seen):
                if k not in out:
                    out.append(k)
    return out


def snippet_fields(nid: str, nodes: dict, edges: list, depth: int = 0,
                   cache: "dict[str, dict] | None" = None) -> "dict[str, str]":
    """Map of report FIELD NAME -> the node that produces it, upstream of `nid`.

    An Alteryx Report Text with `Output: H1` puts its snippet in a field called H1;
    a Layout then names the fields it wants, in the order it wants them. Without
    this map a Layout can only take its inputs in graph order, which is not the
    order the report was authored in.

    Results are MEMOISED per node. Report graphs are diamonds — the same subtree
    is reached through several joins — and an earlier design returned {} on the
    second visit, silently dropping a node's fields on whichever path arrived
    later (the SALES layout's own 'Layout' output vanished that way).
    """
    if cache is None:
        cache = {}
    if nid in cache:
        return cache[nid]
    if depth > 40 or nid not in nodes:
        return {}
    cache[nid] = {}                      # cycle guard: in-progress marker
    ins = [e["source"] for e in edges if e["target"] == nid]
    # Join Multiple disambiguates same-named fields from different inputs with an
    # Input_#N_ prefix, and snippet fields are no exception — the Degrowth report
    # has two Report Texts both writing 'ACCOUNTS HEADER', and the layout downstream
    # asks for 'ACCOUNTS HEADER' and 'Input_#3_ACCOUNTS HEADER' by those names.
    this = nodes.get(nid) or {}
    is_jm = this.get("toolId") == "velocity.joinmulti"
    prefix = {s: f"Input_#{i + 1}_" for i, s in enumerate(ins)} if is_jm else {}
    out: dict[str, str] = {}
    for s in ins:
        field = _snippet_out_name(nodes.get(s) or {})
        sub = snippet_fields(s, nodes, edges, depth + 1, cache)
        if field:
            # A node's OWN output field maps to the node itself, overriding any
            # same-named field that bubbled up from deeper (a Layout's 'Layout'
            # output is the whole composed layout, not the inner layout it wraps).
            sub[field] = s
        for k, v in sub.items():
            # A child join's own Input_#N_ aliases are meaningful ONLY at that
            # join — bubbling them up lets an inner join's Input_#2_Layout hijack
            # an outer join's Input_#2_Layout (different inputs, same label). Drop
            # them here; THIS join re-derives its own Input_#N_ from its inputs.
            if k.startswith("Input_#"):
                continue
            out.setdefault(k, v)
            if s in prefix:
                out.setdefault(prefix[s] + k, v)
    # Apply this Join Multiple's SelectFields renames so a downstream Layout finds
    # the RENAMED snippet (Input_#1_Layout -> SALES1). Our input numbering need not
    # match Alteryx's, so match on the BASE field name too.
    if is_jm:
        rn = (this.get("config") or {}).get("renames", {})
        base_counts: dict[str, int] = {}
        for k in rn:
            base_counts[re.sub(r"^Input_#\d+_", "", k)] = base_counts.get(
                re.sub(r"^Input_#\d+_", "", k), 0) + 1
        for k, v in rn.items():
            base = re.sub(r"^Input_#\d+_", "", k)
            # exact Input_#N_ alias first; fall back to the bare base only when it
            # is unambiguous (one rename), so L1..L5 <- Input_#1..5_Layout don't
            # all collapse onto the same source node.
            src = out.get(k)
            if src is None and base_counts.get(base) == 1:
                src = out.get(base)
            if src is not None:
                out.setdefault(v, src)
    cache[nid] = out
    return out


def _snippet_out_name(node: dict) -> "str | None":
    """The field name a report tool writes its snippet into (what a downstream
    Layout names). Textbox uses its configured output/attach field; Layout, Table
    and Header/Footer default to Layout / Table / Header when unnamed."""
    cfg = node.get("config") or {}
    tool = node.get("toolId", "")
    if tool == "velocity.textbox":
        return cfg.get("outputField") or cfg.get("attachField")
    if tool == "velocity.layout":
        return cfg.get("outputField") or "Layout"
    if tool == "velocity.table":
        return cfg.get("outputField") or "Table"
    if tool == "velocity.headerfooter":
        return cfg.get("outputField") or "Header"
    return cfg.get("outputField")


def first_data_node(nid: str, nodes: dict, edges: list, depth: int = 0,
                    seen: "set[str] | None" = None) -> "str | None":
    """Nearest node upstream that can actually be compiled to SQL.

    In Alteryx a Layout emits records (a snippet field, plus the source fields), so
    Designer happily runs a Select or a Join AFTER one. Those nodes have no SQL
    meaning here, so a snippet whose input sits downstream of a Layout must reach
    further up to find the real data. Returns the first node that is neither a
    report tool nor fed by one.
    """
    if seen is None:
        seen = set()
    if nid in seen or depth > 25 or nid not in nodes:
        return None
    seen.add(nid)
    if nodes[nid].get("toolId", "") not in REPORT_TOOLS and not report_sources(nid, nodes, edges):
        return nid
    for e in edges:
        if e["target"] != nid:
            continue
        found = first_data_node(e["source"], nodes, edges, depth + 1, seen)
        if found:
            return found
    return None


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
        if tool == "velocity.render":
            # Alteryx groups a Render into separate reports on a field of the
            # INCOMING stream (e.g. Input_#2_FileName), not on the composed
            # snippet fields. Expose that stream directly so group discovery and
            # mail-merge context find it, then still descend for snippet sources.
            for s, a in ins:
                if (s, a) not in out:
                    out.append((s, a))
                walk(s, depth + 1)
        elif tool in ("velocity.table", "velocity.chart", "velocity.textbox"):
            for s, _a in ins:
                real = first_data_node(s, nodes, edges)
                if real and (real, "output") not in out:
                    out.append((real, "output"))
        elif tool in REPORT_TOOLS:
            for s, _a in ins:
                walk(s, depth + 1)
        else:
            # A data tool with report tools behind it is a conduit, not a leaf.
            kids = report_sources(nid, nodes, edges)
            if kids:
                for k in kids:
                    walk(k, depth + 1)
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


# ----------------------------- table style rules -----------------------------
# Alteryx applies table styling in a documented precedence order, lowest first:
#   1 default table settings   2 per-column configuration
#   3 row rule (basic)         4 column rule (basic)
#   5 row rule (basic + override column rules)
#   6 row rule (formula)       7 column rule (formula)
#   8 row rule (formula + override)
# Level 1 is the stylesheet and level 2 is emitted alongside; 3-8 are computed here
# and merged in ascending order so the highest-priority declaration wins.
_RULE_TIER = {            # (is_row_rule, override, is_formula) -> tier
    (True, False, False): 3, (False, False, False): 4, (True, True, False): 5,
    (True, False, True): 6, (False, False, True): 7, (True, True, True): 8,
}


def _rule_matches(rule: dict, row: dict, header: bool) -> bool:
    """Rule Condition modes: Always (with a Data/Header/Both scope) and When."""
    test = (rule.get("test") or "always").lower()
    scope = (rule.get("scope") or "data").lower()
    if header and scope not in ("header", "both"):
        return False
    if not header and scope not in ("data", "both"):
        return False
    if test == "always":
        return True
    if test == "formula":
        # Formula-mode conditions are compiled to SQL by the caller and evaluated
        # per row into a boolean column; here we just read the verdict.
        return bool(row.get(f"__rule_{rule.get('id')}"))
    if test != "when":
        return False
    left, op, right = row.get(rule.get("var")), rule.get("op") or "==", rule.get("const")
    ln, rn = _num(left), _num(right)
    if ln is not None and rn is not None:
        a, b = ln, rn
    else:
        a, b = ("" if left is None else str(left)), ("" if right is None else str(right))
    try:
        return {"==": a == b, "=": a == b, "!=": a != b, "<>": a != b,
                ">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}.get(op, False)
    except TypeError:
        return False


def _style_css(style: dict) -> str:
    """The basic Styles section -> CSS declarations."""
    out = []
    if style.get("backColor"):
        out.append(f"background-color:{style['backColor']}")
    if style.get("textColor"):
        out.append(f"color:{style['textColor']}")
    if style.get("size"):
        out.append(f"font-size:{style['size']}px")
    font = style.get("font") or ""
    if font:
        # Alteryx stores the weight in the face name, e.g. '--Barlow SemiBold'.
        fam = font.lstrip("-").strip()
        low = fam.lower()
        if "bold" in low or "semibold" in low or "black" in low:
            out.append("font-weight:700")
        if "italic" in low:
            out.append("font-style:italic")
        if fam:
            out.append(f"font-family:'{fam}'")
    if style.get("bold"):
        out.append("font-weight:700")
    if style.get("italic"):
        out.append("font-style:italic")
    if style.get("align"):
        out.append(f"text-align:{style['align']}")
    return ";".join(out)


def _cell_styles(rules: list, col: str, _value: Any, row: dict, header: bool) -> list:
    """(tier, css) for every rule that fires on this cell."""
    out = []
    for rule in rules or []:
        is_row = bool(rule.get("row"))
        if not is_row and rule.get("field") != col:
            continue                      # a column rule targets one field
        if not _rule_matches(rule, row, header):
            continue
        override = bool(rule.get("override"))
        basic = _style_css(rule.get("style") or {})
        if basic:
            out.append((_RULE_TIER[(is_row, override, False)], basic))
        css = (rule.get("style") or {}).get("css")
        if css:
            out.append((_RULE_TIER[(is_row, override, True)], css.rstrip(";")))
    return out


def _eval_bool(sql_expr: str, cols: list, rows: list) -> list:
    """Evaluate a compiled VEL predicate against already-fetched rows.

    A Formula-condition style rule is an expression over the row, so it needs the
    same engine the rest of VEL uses rather than a second, divergent interpreter.
    The rows are already in memory, so run the predicate over them in DuckDB.
    """
    try:
        import duckdb
        import pyarrow as pa
    except ImportError:                                   # pragma: no cover
        return [False] * len(rows)
    try:
        tbl = pa.table({c: pa.array([r.get(c) for r in rows]) for c in cols})
        con = duckdb.connect()
        from .ayx_functions import register
        from .udfs import register_udfs
        register_udfs(con)
        register(con)
        con.register("_r", tbl)
        got = con.execute(f"SELECT COALESCE(({sql_expr}), FALSE) FROM _r").fetchall()
        con.close()
        return [bool(g[0]) for g in got]
    except Exception:  # noqa: BLE001 - a bad rule must not break the report
        return [False] * len(rows)


def _merge_styles(pairs: list) -> str:
    if not pairs:
        return ""
    return ";".join(css for _tier, css in sorted(pairs, key=lambda p: p[0])) + ";"


def _width_css(w: Any) -> str:
    w = str(w or "").strip()
    return f"width:{w};" if w else ""


def _col_is_numeric(rows: list, col: str) -> bool:
    """Alteryx right-aligns numeric columns by default; text stays left."""
    seen = 0
    for r in rows[:50]:
        v = r.get(col)
        if v is None or (isinstance(v, str) and not v.strip()):
            continue
        if _num(v) is None:
            return False
        seen += 1
    return seen > 0


def _fmt_cell(v: Any, cc: dict) -> str:
    """Per-column number format: Places (decimals), Prefix, Postfix.

    Alteryx Report Table groups a numeric column with thousands separators; a
    right-aligned numeric column with no explicit Places defaults to 0 decimals
    (its 'General' rendering), which is why the reference letters show 507,248
    rather than 507247.6. An explicit Places overrides that default."""
    if v is None:
        return ""
    n = _num(v)
    dec = cc.get("decimals")
    if n is not None and (dec not in (None, "") or str(cc.get("align")) == "right"):
        d = int(dec) if dec not in (None, "") else 0
        txt = f"{n:,.{d}f}"
    else:
        txt = str(v)
    return f"{cc.get('prefix') or ''}{txt}{cc.get('suffix') or ''}"


def _num(v: Any) -> float | None:
    try:
        if v is None or (isinstance(v, str) and not v.strip()):
            return None
        return float(str(v).replace(",", "").replace("$", "").replace("₹", "").replace("€", "").replace("£", ""))
    except (TypeError, ValueError):
        return None


# ------------------------------ snippet builder ------------------------------
def build_snippet(node_id: str, workflow: dict, exec_sql: ExecFn, depth: int = 0,
                  rendered: "set[str] | None" = None, solo: bool = False) -> str:
    """rendered: nodes already emitted in THIS document. Alteryx report graphs are
    diamonds — the same snippet chain is reached through several joins — and each
    snippet must appear once, not once per path."""
    if depth > 20:
        return '<div class="v-empty">Report too deeply nested.</div>'
    if rendered is None:
        rendered = set()
    if node_id in rendered:
        return ""
    rendered.add(node_id)
    nodes = {n["id"]: n for n in workflow.get("nodes", [])}
    edges = workflow.get("edges", [])
    node = nodes.get(node_id)
    if not node:
        return ""
    tool = node.get("toolId", "")
    cfg = node.get("config", {}) or {}

    def inputs(anchor: str = "input") -> list[str]:
        return [e["source"] for e in edges if e["target"] == node_id and e["targetAnchor"] == anchor]

    def data_inputs(anchor: str = "input") -> list[str]:
        """Inputs resolved to nodes that can actually be compiled — a snippet fed
        from downstream of a Layout has to reach past it for its records."""
        out: list[str] = []
        for s in inputs(anchor):
            real = first_data_node(s, nodes, edges)
            if real and real not in out:
                out.append(real)
        return out

    def child_snippets() -> list[str]:
        return [build_snippet(s, workflow, exec_sql, depth + 1, rendered) for s in inputs()]

    if tool == "velocity.textbox":
        # An imported Report Text carries `html` (its RTF flattened with run-level
        # bold/italic/underline/size/colour intact); a hand-written one has plain
        # `text`. Either way [FieldName] is substituted from the first record.
        rich = cfg.get("html")
        raw = rich if rich else cfg.get("text", "")
        srcs = data_inputs()
        if srcs and _PLACEHOLDER.search(raw or ""):
            _cols, rows = exec_sql(srcs[0], "output", 1)
            # Values are escaped as they go in: the surrounding markup is trusted,
            # the DATA never is.
            raw = substitute(raw, rows[0] if rows else None, escape=bool(rich))
        body = raw if rich else esc(raw).replace(chr(10), "<br/>")
        # PCXML's horizontal-line special tag arrives as a literal <hr/> token.
        body = body.replace("&lt;hr/&gt;", "<hr class='v-rule'/>").replace("<hr/>", "<hr class='v-rule'/>")
        own = f'<div class="v-text">{body}</div>'
        # 'Attach to existing field' mode: this text wraps the snippet already on
        # the record rather than replacing it.
        pos = str(cfg.get("attach") or "").lower() or "above"
        # solo (rendered as a named layout cell) normally suppresses the upstream
        # chain so a header textbox doesn't drag the whole report under one cell.
        # But an ATTACH-mode Report Text's wrapped content IS its value — a
        # downstream layout that names this field expects the attached body, so
        # keep the kids for attach mode (the `rendered` set still prevents dupes).
        attach_mode = bool(cfg.get("attachField") or cfg.get("attach"))
        kids = "" if (solo and not attach_mode) else "".join(
            build_snippet(k, workflow, exec_sql, depth + 1, rendered)
            for k in report_sources(node_id, nodes, edges))
        if kids:
            if pos in ("below", "bottom", "after"):
                return own + kids
            if pos in ("left", "right"):
                cells = (own + f'<div class="v-cell">{kids}</div>') if pos == "left"                     else (f'<div class="v-cell">{kids}</div>' + own)
                return f'<div class="v-row">{cells}</div>'
            return kids + own            # Above (the Alteryx default): this text
                                         # heads the report accumulated so far
        return own

    if tool == "velocity.image":
        src = esc(cfg.get("src", ""))
        cap = esc(cfg.get("caption", ""))
        capel = f'<figcaption>{cap}</figcaption>' if cap else ""
        # Alteryx's Image tool sizes and aligns the image on the page; width may be
        # a percentage or a fixed length, and NEITHER is a default we should invent.
        sty = []
        if cfg.get("width"):
            sty.append(f"width:{esc(cfg['width'])}")
        if cfg.get("maxHeight"):
            sty.append(f"max-height:{esc(cfg['maxHeight'])}")
        istyle = f' style="{";".join(sty)}"' if sty else ""
        align = str(cfg.get("align") or "left").lower()
        fstyle = f' style="text-align:{align}"' if align != "left" else ""
        if not src:
            return ""
        return (f'<figure class="v-img"{fstyle}>'
                f'<img src="{src}" alt="{cap}"{istyle}/>{capel}</figure>')

    if tool == "velocity.headerfooter":
        # Alteryx header/footer are edited Text tools, so they take [FieldName]
        # placeholders like any other report text.
        hraw, fraw = cfg.get("header", ""), cfg.get("footer", "")
        if _PLACEHOLDER.search(f"{hraw}{fraw}"):
            src = data_inputs()
            if src:
                _c, rws = exec_sql(src[0], "output", 1)
                row = rws[0] if rws else None
                hraw, fraw = substitute(hraw, row), substitute(fraw, row)
        hdr, ftr = esc(hraw), esc(fraw)
        inner = "".join(child_snippets())
        # An imported Alteryx header macro also carries a date and a logo; render
        # the full band (rules, title left, logo right) when either is present.
        date = ""
        if cfg.get("dateFormat"):
            date = datetime.now(timezone.utc).strftime(str(cfg["dateFormat"]))
        logo = cfg.get("logo") or ""
        out = ""
        if date or logo:
            # Logo height is a tool setting (default matches the reference letters).
            lh = str(cfg.get("logoHeight") or "").strip()
            lh = (lh + "px") if lh.isdigit() else lh
            lstyle = f" style='max-height:{esc(lh)}'" if lh else ""
            img = f"<img src='{esc(logo)}' alt=''{lstyle}/>" if logo else ""
            out += (f'<div class="v-rpthdr"><div><h1>{hdr}</h1>'
                    f'{f"<div class=meta>{esc(date)}</div>" if date else ""}</div>{img}</div>')
        elif hdr:
            out += f'<div class="v-hdr">{hdr}</div>'
        out += inner
        if ftr:
            out += f'<div class="v-ftr">{ftr}</div>'
        return out

    if tool == "velocity.layout":
        # Alteryx Layout arranges NAMED snippet fields. The grid lists which fields
        # to lay out and in what order, so resolve each name to the tool that
        # produced it; only when the grid names nothing does graph order apply.
        cells_cfg = {c.get("field"): c for c in (cfg.get("cells") or []) if c.get("field")}
        order = [c["field"] for c in (cfg.get("cells") or []) if c.get("field")]
        if str(cfg.get("mode") or "").lower() == "combined":
            # 'All Records Combined': this layout draws from every record, not just
            # the group the Render tool is currently emitting.
            exec_sql = getattr(exec_sql, "unscoped", exec_sql)
        fields = snippet_fields(node_id, nodes, edges)
        picked: list[tuple[str, str]] = []          # (field name, rendered html)
        for name in order:
            src = fields.get(name)
            if src is not None:
                picked.append((name, build_snippet(src, workflow, exec_sql, depth + 1,
                                                   rendered, solo=True)))
        if not picked:
            # The grid named fields no upstream tool produces (a hand-built layout,
            # or snippets that carry no output name). Fall back to graph order and
            # pair the per-cell settings positionally, which is what the grid rows
            # mean when the names cannot be resolved.
            kids = child_snippets()
            picked = [(order[i] if i < len(order) else "", k) for i, k in enumerate(kids)]
        else:
            # The grid resolved: it lists exactly the snippets to include, so a
            # DIRECTLY-wired snippet it does not name is left out ("Select the
            # snippets to include"). Only suppress the layout's own direct inputs —
            # marking deep transitive snippets rendered would delete tables a
            # nested layout still needs (the SALES table lives inside L1's subtree).
            direct = set(inputs())
            for name, src in fields.items():
                if name not in order and src in direct:
                    rendered.add(src)

        ori = str(cfg.get("orientation", "vertical")).lower()
        pad = _num(cfg.get("padding"))
        sep = str(cfg.get("separator") or "").lower()
        border = cfg.get("border")
        merge = bool(cfg.get("mergeIntoTable"))
        breaks = sep in ("sectionbreak", "section") or bool(cfg.get("sectionBreaks"))

        def cell(name: str, inner: str) -> str:
            c = cells_cfg.get(name, {})
            sty = []
            if c.get("width"):
                sty.append(f"width:{esc(c['width'])}")
            al = str(c.get("align") or "").lower()
            if al == "center":
                sty.append("margin-left:auto;margin-right:auto")
            elif al == "right":
                sty.append("margin-left:auto")
            if c.get("valign"):
                sty.append(f"vertical-align:{esc(c['valign'])}")
            if c.get("fill"):
                sty.append(f"background-color:{esc(c['fill'])}")
            if pad:
                sty.append(f"padding:{pad:g}px")
            st = f' style="{";".join(sty)}"' if sty else ""
            if merge:
                return f'<tr><td{st}>{inner}</td></tr>'
            klass = "v-cell" if ori == "horizontal" else "v-stack"
            return f'<div class="{klass}"{st}>{inner}</div>'

        body = [cell(n, k) for n, k in picked]
        if breaks and not merge:
            brk = '<div class="v-pagebreak"></div>'
            body = [b for pair in zip(body, [brk] * len(body)) for b in pair][:-1]
        elif sep == "line":
            col = esc(cfg.get("separatorColor") or "#000000")
            wid = _num(cfg.get("separatorWidth")) or 1
            rule = f'<div class="v-sep" style="border-top:{wid:g}px solid {col}"></div>'
            body = [b for pair in zip(body, [rule] * len(body)) for b in pair][:-1]

        wrap = []
        if cfg.get("width"):
            wrap.append(f"width:{esc(cfg['width'])}")
        if border:
            bw = _num(border.get("width")) or 1
            wrap.append(f"border:{bw:g}px solid {esc(border.get('color') or '#000')}")
        w = f' style="{";".join(wrap)}"' if wrap else ""
        if merge:
            # 'Merge contents to line up table columns': one table, so the columns
            # of adjacent tables share edges instead of each sizing independently.
            return f'<table class="v-merge"{w}>{"".join(body)}</table>'
        if ori == "horizontal":
            return f'<div class="v-row"{w}>{"".join(body)}</div>'
        return f'<div class="v-col"{w}>{"".join(body)}</div>'

    if tool == "velocity.chart":
        srcs = data_inputs()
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
        srcs = data_inputs()
        if not srcs:
            return '<div class="v-empty">Table has no input.</div>'
        max_rows = max(1, int(cfg.get("maxRows", 100) or 100))
        title = esc(cfg.get("title", ""))
        t = f'<h3 class="v-ttl">{title}</h3>' if title else ""
        show_header = cfg.get("showHeader", True) is not False
        colcfg = {c.get("field"): c for c in (cfg.get("columns") or []) if c.get("field")}
        order = [c["field"] for c in (cfg.get("columns") or []) if c.get("field")]
        rules = cfg.get("rules") or []
        twidth = str(cfg.get("width") or "100%").strip()
        pivot = str(cfg.get("mode") or "").lower() in ("pivot", "crosstab")
        bars = set(cfg.get("barColumns") or ([] if not cfg.get("barGraph") else ["*"]))

        def one_table(cols: list[str], rows: list[dict], more: bool) -> str:
            # Per-column configuration restricts and orders the fields; with none set
            # the table shows the incoming stream as-is.
            use = [c for c in order if c in cols] or cols
            numeric = {c: _col_is_numeric(rows, c) for c in use}
            th = []
            for c in use:
                cc = colcfg.get(c, {})
                sty = _merge_styles(_cell_styles(rules, c, None, {}, header=True))
                w = _width_css(cc.get("width"))
                al = cc.get("align") or ("right" if numeric[c] else "left")
                head = cc.get("rename") or c
                th.append(f'<th style="text-align:{al};{w}{sty}">{esc(head)}</th>')
            thead = f"<thead><tr>{''.join(th)}</tr></thead>" if show_header else ""
            body = []
            for r in rows:
                tds = []
                for c in use:
                    cc = colcfg.get(c, {})
                    al = cc.get("align") or ("right" if numeric[c] else "left")
                    sty = _merge_styles(_cell_styles(rules, c, r.get(c), r, header=False))
                    txt = _fmt_cell(r.get(c), cc)
                    inner = esc(txt)
                    if numeric[c] and ("*" in bars or c in bars):
                        # In-cell bar scaled to the column's largest absolute value.
                        peak = max((abs(_num(x.get(c)) or 0) for x in rows), default=0) or 1
                        pct = min(100.0, abs(_num(r.get(c)) or 0) / peak * 100.0)
                        inner = (f'<div class="v-bar"><span style="width:{pct:.1f}%"></span>'
                                 f'<em>{inner}</em></div>')
                    tds.append(f'<td style="text-align:{al};{sty}">{inner}</td>')
                body.append("<tr>" + "".join(tds) + "</tr>")
            note = (f'<div class="v-more">… and more rows (showing first {max_rows:,})</div>'
                    if more else "")
            if pivot:
                # Alteryx Table 'Pivot (Cross Tab)' mode: fields run DOWN the left
                # and records run ACROSS, for a table that is wider than it is tall.
                trs = []
                for c in use:
                    cc = colcfg.get(c, {})
                    head = esc(cc.get("rename") or c)
                    cells = []
                    for r in rows:
                        sty = _merge_styles(_cell_styles(rules, c, r.get(c), r, header=False))
                        al = cc.get("align") or ("right" if numeric[c] else "left")
                        cells.append(f'<td style="text-align:{al};{sty}">'
                                     f'{esc(_fmt_cell(r.get(c), cc))}</td>')
                    trs.append(f'<tr><th style="text-align:left">{head}</th>{"".join(cells)}</tr>')
                return (f'<table class="v-tbl v-pivot" style="width:{esc(twidth)}">'
                        f'<tbody>{"".join(trs)}</tbody></table>{note}')
            return (f'<table class="v-tbl" style="width:{esc(twidth)}">{thead}'
                    f'<tbody>{"".join(body)}</tbody></table>{note}')

        # Style rules with a Formula condition need the expression evaluated for
        # every row. Compile each to SQL once and fetch it as an extra boolean
        # column, so the renderer can read a verdict instead of guessing.
        fx = [(i, r) for i, r in enumerate(rules)
              if (r.get("test") or "").lower() == "formula" and r.get("formula")]
        for i, r in fx:
            r["id"] = i

        def with_rules(cols: list, rws: list) -> tuple:
            if fx and rws:
                from .vel import vel_to_sql, VelError
                for i, r in fx:
                    try:
                        expr = vel_to_sql(str(r["formula"]))
                    except VelError:
                        continue
                    verdicts = _eval_bool(expr, cols, rws)
                    for row, v in zip(rws, verdicts):
                        row[f"__rule_{i}"] = v
            return cols, rws

        def fetch(nid: str, limit: int):
            cols, rws = exec_sql(nid, "output", limit)
            return with_rules(cols, rws)

        gby = (cfg.get("groupBy") or "").strip()
        if gby:
            probe_cols, _ = fetch(srcs[0], 1)
            if gby not in probe_cols:
                # Alteryx keeps the grouping field through Arrange; a converted
                # chain may not. One table beats no table.
                gby = ""
        if gby:
            # Alteryx Table 'Group By': one table per group value, headed by it.
            # Rendering per group (Render 'separate reports'): Alteryx's join chain
            # paired each customer's table with that customer's record, so read only
            # the rows whose group key appears on THIS document's records — in SQL
            # when the exec layer offers it, else fetch and filter here.
            linked = getattr(exec_sql, "linked_rows", None)
            got = linked(srcs[0], "output", 100_000, gby) if linked else None
            if got is not None:
                cols, rows = with_rules(*got)
                if not rows:
                    return ""            # no table for this record (an outer join's blank)
            else:
                cols, rows = fetch(srcs[0], 100_000)
                link = getattr(exec_sql, "link_values", None)
                keys = link(gby) if link else None
                if keys is not None:
                    lk = exec_sql.link_key  # type: ignore[attr-defined]
                    rows = [r for r in rows if r.get(gby) not in (None, "") and lk(r.get(gby)) in keys]
                    if not rows:
                        return ""

            groups: dict[str, list[dict]] = {}
            for r in rows:
                groups.setdefault("(null)" if r.get(gby) is None else str(r.get(gby)), []).append(r)
            # Alteryx 'Group By' splits the records into one table per group; it
            # does NOT print the group KEY as a heading (the letter shows the
            # dealer's name from a Report Text, never the raw Cust ID). Only label
            # groups when there is more than one in this table.
            parts = [t]
            multi = len(groups) > 1
            for gv in list(groups)[:100]:
                grows = groups[gv]
                label = f'<h4 class="v-grp">{esc(gv)}</h4>' if multi else ""
                parts.append(label + one_table(cols, grows[:max_rows], len(grows) > max_rows))
            return f'<div class="v-tblwrap">{"".join(parts)}</div>'

        cols, rows = fetch(srcs[0], max_rows + 1)
        more = len(rows) > max_rows
        return f'<div class="v-tblwrap">{t}{one_table(cols, rows[:max_rows], more)}</div>'

    if tool in ("velocity.render", "velocity.emailsend"):
        return "".join(child_snippets())

    # A data tool sitting between report tools (Alteryx threads snippet FIELDS
    # through Join / Unique / Filter) is transparent: render what is behind it.
    conduit = report_sources(node_id, nodes, edges)
    if conduit:
        return "".join(build_snippet(k, workflow, exec_sql, depth + 1, rendered) for k in conduit)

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
body{font-family:Barlow,Inter,'Segoe UI',Arial,sans-serif;color:#000;background:#fff;padding:36px;max-width:960px;margin:0 auto}
.v-report>*+*{margin-top:6px}
.v-banner{border-bottom:3px solid #7c3aed;padding-bottom:12px;margin-bottom:26px}
.v-banner h1{font-size:24px;letter-spacing:-0.01em}
.v-banner .meta{color:#6b7280;font-size:12px;margin-top:4px}
.v-ttl{font-size:15px;margin-bottom:8px;color:#2a2350}
.v-text{font-size:13px;line-height:1.36}
.v-text p{margin:0}
.v-hdr{font-size:18px;font-weight:700;border-left:4px solid #7c3aed;padding:6px 12px;background:#f6f3ff;border-radius:4px}
.v-ftr{font-size:11px;color:#6b7280;border-top:1px solid #e5e7eb;padding-top:8px}
/* Default Table Settings — precedence level 1. Mirrors Alteryx's default table
   face (grey heading, hairline row rules, no zebra) so that per-column settings
   and style rules layer on top of the same baseline Designer starts from. */
.v-tbl{width:100%;border-collapse:collapse;font-size:12.5px}
.v-tbl th{background:#ececec;color:#000;padding:6px 10px;font-weight:400;
          border-top:1px solid #d8d8d8;border-bottom:1px solid #d8d8d8}
.v-tbl td{padding:5px 10px;border-bottom:1px solid #e8e8e8}
/* Imported header/footer band — a rule above and below, title left, logo right,
   the shape Alteryx's header macro produces. */
.v-rpthdr{display:flex;align-items:center;justify-content:space-between;gap:24px;
  border-top:1.5px solid #111;border-bottom:1.5px solid #111;padding:14px 0;margin-bottom:22px}
.v-rpthdr h1{font-size:20px;font-weight:400;letter-spacing:-0.01em;white-space:nowrap}
.v-rpthdr .meta{font-size:11px;color:#333;margin-top:3px}
.v-rpthdr img{max-height:74px;max-width:210px;object-fit:contain}
.v-rptftr{margin-top:28px;border-top:1.5px solid #111;padding-top:8px;font-size:11px;line-height:1.5}
/* An embedded stamp keeps its authored width but must not push the
   letter onto a second sheet. */
.v-rtfimg{max-width:100%;max-height:150px;vertical-align:middle}
.v-rule{border:0;border-top:1px solid #bbb;margin:6px 0}
.v-pagebreak{break-after:page;page-break-after:always;height:0}
.v-merge{width:100%;border-collapse:collapse}
.v-merge>tr>td{padding:0;vertical-align:top}
.v-pivot th{background:#ececec;font-weight:400;padding:5px 10px;border-top:1px solid #d8d8d8;border-bottom:1px solid #d8d8d8}
.v-bar{position:relative;display:block;min-width:60px}
.v-bar>span{position:absolute;left:0;top:2px;bottom:2px;background:#cfe3f5;border-radius:2px}
.v-bar>em{position:relative;font-style:normal}
.v-more{font-size:11px;color:#8b8b9d;padding:6px 2px}
.v-grp{font-size:13px;margin:14px 0 6px;color:#4c3d8f;border-left:3px solid #a78bfa;padding-left:8px}
.v-row{display:flex;gap:18px;align-items:flex-start}
.v-col{display:block}
.v-sep{margin:6px 0}
.v-row .v-cell{flex:1;min-width:0}
.v-stack+.v-stack{margin-top:18px}
.v-img img{max-width:100%}
.v-img figcaption{font-size:11px;color:#6b7280;margin-top:4px}
.v-empty{color:#9ca3af;font-style:italic;font-size:13px}
.v-foot{margin-top:40px;padding-top:10px;border-top:1px solid #e5e7eb;color:#9ca3af;font-size:11px}
@media print{body{padding:12px}}
"""


def _page_css(cfg: dict) -> str:
    """Render tool page setup: paper size, orientation and margins.

    Alteryx stores these in points (US Letter is 612x792, the default margin 36pt
    = 0.5in), which is exactly what @page takes, so they carry over unchanged."""
    w = _num(cfg.get("paperWidth")) or 612.0
    h = _num(cfg.get("paperHeight")) or 792.0
    if str(cfg.get("orientation") or "portrait").lower().startswith("land") and w < h:
        w, h = h, w
    m = {k: (_num(cfg.get(f"margin{k.capitalize()}")) if cfg.get(f"margin{k.capitalize()}") is not None else 36.0)
         for k in ("top", "right", "bottom", "left")}
    # Header and footer are PAGE furniture in Alteryx — they sit at the top and
    # foot of every page, not inline before the first and after the last paragraph.
    # Reserve space for each in the page margin and pin it there; a letter that
    # fills the page would otherwise push its own footer onto a second sheet, and
    # a multi-page report would show its header only once.
    edge = _num(cfg.get("headerFooterDistance"))
    gap = edge if edge is not None else 0.0
    foot = (46.0 + gap) if cfg.get("footerHtml") else 0.0
    head = (float(cfg.get("headerHeight") or 78.0) + gap) if cfg.get("pageHeader") else 0.0
    css = (f"@page{{size:{w:g}pt {h:g}pt;"
           f"margin:{m['top'] + head:g}pt {m['right']:g}pt {m['bottom'] + foot:g}pt {m['left']:g}pt}}"
           f"body{{padding:0;max-width:none}}")
    if foot:
        css += f".v-rptftr{{position:fixed;left:0;right:0;bottom:{-foot:g}pt;margin-top:0}}"
    if head:
        css += f".v-pagehdr{{position:fixed;left:0;right:0;top:{-head:g}pt;margin-bottom:0}}"
    return css


def render_document(node_id: str, workflow: dict, exec_sql: "ExecFn | None", title: str = "",
                    page: dict | None = None, bodies: "list[str] | None" = None,
                    separator: str = "") -> str:
    """One document. `bodies` supplies ready-made per-record letters (Alteryx
    renders its DataField once per record and only splits FILES by the group
    field), joined by `separator` — a page break by default."""
    if bodies is None:
        body = build_snippet(node_id, workflow, exec_sql)
    else:
        body = separator.join(bodies)
    # The report already carries its own header/footer band (an imported Alteryx
    # header macro) — a second Velocity banner on top of it is just noise.
    has_band = "v-rpthdr" in body
    t = esc(title or "Velocity Report")
    stamp = datetime.now(timezone.utc).strftime("%d %b %Y %H:%M UTC")
    p = dict(page or {})
    # The Render tool's Show Header / Show Footer switches govern the whole
    # document, whether the band came from a Header/Footer tool inside the report
    # or from the Render node's own configuration.
    # Show Header / Show Footer toggle the RENDER TOOL's own header and footer
    # slots. A Header/Footer TOOL upstream is body content that the author placed
    # in the report — switching the Render slots off must not erase it (an earlier
    # attempt did, and left the logo stranded at the top of the page).
    own_hdr = bool(p.get("headerText") or p.get("headerLogo") or p.get("headerDate"))
    show_hdr = p.get("showHeader") is not False
    # Only the Render tool's own band is page furniture; a Header/Footer tool
    # placed in the report is body content and stays in the flow.
    p["pageHeader"] = own_hdr and show_hdr

    # Alteryx's header macro puts a title, a date and the company logo above a rule.
    # When an import supplies those, mirror them; otherwise keep Velocity's own
    # banner so a hand-built report still identifies itself.
    head_text = esc(p.get("headerText") or "") or t
    logo = p.get("headerLogo") or ""
    if has_band or not show_hdr:
        banner = ""                      # the report supplies its own band
    elif own_hdr:
        date = esc(p.get("headerDate") or "")
        img = f"<img src='{esc(logo)}' alt=''/>" if logo else ""
        banner = (f"<div class='v-rpthdr v-pagehdr'><div><h1>{head_text}</h1>"
                  f"{f'<div class=meta>{date}</div>' if date else ''}</div>{img}</div>")
    else:
        banner = (f"<div class='v-banner'><h1>{t}</h1>"
                  f"<div class='meta'>Generated {stamp} · Velocity</div></div>")
    foot = None if p.get("showFooter") is False else p.get("footerHtml")
    footer = ("" if has_band and not foot else
              f"<div class='v-rptftr'>{foot}</div>" if foot
              else "<div class='v-foot'>Velocity · D'Decor Data Platform</div>")
    return (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<title>{t}</title><style>{_CSS}{_page_css(p)}</style></head><body>"
        f"{banner}<div class='v-report'>{body}</div>{footer}"
        "</body></html>"
    )
