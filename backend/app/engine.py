"""Workflow (JSON) -> a single fused DuckDB SQL query.

Each node becomes a nested subquery; DuckDB's optimizer fuses and streams the
whole graph. No data is materialized between tools. Preview = wrap + LIMIT.
"""
from __future__ import annotations
import re
from typing import Callable
from .vel import CONSTANTS, vel_to_sql


_NUM_CELL = re.compile(r"^[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?$")


def text_input_sql(text: str) -> str:
    """Text Input rows (inline CSV, header first) as a VALUES query.

    Typed the way Designer's Text Input types them (seen in its Field Info output):
    whole numbers Int32 (Int64 past its range), other numbers Double, yyyy-mm-dd
    Date, True/False Bool, the rest V_String; a blank cell is Null."""
    import csv
    import io
    rows = [r for r in csv.reader(io.StringIO(text.replace("\r", ""))) if r]
    if not rows:
        return "SELECT NULL AS \"Field1\" WHERE FALSE"
    head, body = rows[0], rows[1:]
    cols = []
    for j, name in enumerate(head):
        cells = [(r[j] if j < len(r) else "").strip() for r in body]
        filled = [c for c in cells if c != ""]
        cols.append((name, _cell_type(filled)))
    if not body:
        return "SELECT " + ", ".join(f"CAST(NULL AS {t}) AS {q(n)}" for n, t in cols) + " WHERE FALSE"

    def cell(r, j, t):
        v = r[j] if j < len(r) else ""
        if (v.strip() if t != "VARCHAR" else v) == "":
            return f"CAST(NULL AS {t})"
        if t in ("VARCHAR", "DATE", "TIMESTAMP", "TIME", "BOOLEAN"):
            lit = "'" + (v if t == "VARCHAR" else v.strip()).replace("'", "''") + "'"
            return lit if t == "VARCHAR" else f"CAST({lit} AS {t})"
        return f"CAST({v.strip()} AS {t})"
    values = ", ".join("(" + ", ".join(cell(r, j, t) for j, (_, t) in enumerate(cols)) + ")" for r in body)
    names = ", ".join(q(n) for n, _ in cols)
    return f"SELECT * FROM (VALUES {values}) AS t({names})"


def _cell_type(filled: list[str]) -> str:
    if not filled:
        return "BOOLEAN"  # Designer types an all-blank column Bool
    if all(_NUM_CELL.match(c) for c in filled) and not any(re.match(r"[-+]?0\d", c) for c in filled):
        if all(re.fullmatch(r"[-+]?\d+", c) for c in filled):
            return "INTEGER" if all(-2**31 <= int(c) < 2**31 for c in filled) else "BIGINT"
        return "DOUBLE"
    for t, rx in (("DATE", r"\d{4}-\d\d-\d\d"), ("TIMESTAMP", r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d"),
                  ("TIME", r"\d\d:\d\d:\d\d")):
        if all(re.fullmatch(rx, c) for c in filled):
            return t
    if all(c.lower() in ("true", "false") for c in filled):
        return "BOOLEAN"
    return "VARCHAR"


def alteryx_field(raw: str) -> tuple[str, int, int]:
    """Engine column type (Arrow or DuckDB spelling) -> (Alteryx type, Size, Scale)."""
    r = (raw or "").lower()
    if r in ("bool", "boolean"):
        return ("Bool", 1, -1)
    if r in ("int8", "uint8", "tinyint", "utinyint"):
        return ("Byte", 1, -1)
    if r in ("int16", "smallint"):
        return ("Int16", 2, -1)
    if r in ("int32", "uint16", "integer", "usmallint"):
        return ("Int32", 4, -1)
    if r.startswith(("int", "uint", "bigint", "hugeint", "ubigint")):
        return ("Int64", 8, -1)
    if r in ("float", "halffloat", "real"):
        return ("Float", 4, -1)
    if r == "double":
        return ("Double", 8, -1)
    m = re.match(r"decimal\d*\((\d+), ?(\d+)\)", r)
    if m:
        return ("FixedDecimal", int(m.group(1)) + 2, int(m.group(2)))
    if r.startswith("date"):
        return ("Date", 10, -1)
    if r.startswith("timestamp"):
        return ("DateTime", 19, -1)
    if r.startswith("time"):
        return ("Time", 8, -1)
    if "binary" in r:
        return ("Blob", 2147483647, -1)
    return ("V_String", 2147483647, -1)  # what Text Input and Formula strings report


_NUMERIC_T = {"Byte", "Int16", "Int32", "Int64", "FixedDecimal", "Float", "Double"}
_STRING_T = {"String", "V_String", "WString", "V_WString"}
_DATE_T = {"Date", "DateTime", "Time"}


def field_meta_sql(fields: list[dict]) -> str:
    """One row per field: Field Info's columns plus Dynamic Select's test flags."""
    cols = ('"Name", "Type", "Size", "Scale", "Source", "Description", "IsNumeric", "IsString", "IsFloat", '
            '"IsInteger", "IsStringOrDate", "IsDateOrTime", "IsBinary", "IsSpatialObj", "FieldNumber"')
    if not fields:
        return (f"SELECT * FROM (SELECT ''::VARCHAR, ''::VARCHAR, 0::INTEGER, 0::SMALLINT, ''::VARCHAR, ''::VARCHAR, "
                f"FALSE, FALSE, FALSE, FALSE, FALSE, FALSE, FALSE, FALSE, 0) t({cols}) WHERE FALSE")
    rows = []
    for k, f in enumerate(fields, 1):
        t, size, scale = alteryx_field(f.get("raw") or "")
        lit = lambda v: "'" + str(v).replace("'", "''") + "'"  # noqa: E731
        flags = [t in _NUMERIC_T, t in _STRING_T, t in ("Float", "Double"), t in ("Byte", "Int16", "Int32", "Int64"),
                 t in _STRING_T | _DATE_T, t in _DATE_T, t == "Blob", t == "SpatialObj"]
        rows.append(f"({lit(f['name'])}, {lit(t)}, {size}::INTEGER, {scale if scale >= 0 else "NULL"}::SMALLINT, {lit(f.get('source') or '')}, '', "
                    + ", ".join("TRUE" if x else "FALSE" for x in flags) + f", {k})")
    return f"SELECT * FROM (VALUES {', '.join(rows)}) t({cols})"


def selected_fields(cfg: dict, names: list[str]) -> list[str]:
    """Fields a Dynamic tool acts on: the ticked ones, plus every field Designer
    never saw when *Unknown (Dynamic or Unknown Fields) is ticked."""
    known = set(cfg.get("known") or [])
    picked = set(cfg.get("fields") or [])
    return [n for n in names if n in picked or (cfg.get("unknown") and n not in known)]


def null_first_row_names(n_fields: int, count: int) -> list[str]:
    """Names Designer gives fields whose first-row value is Null (help example: 7
    fields -> Field_8, Field_9, Field_9_2, Field_9_3)."""
    out = []
    for k in range(1, count + 1):
        out.append(f"Field_{n_fields + k}" if k <= 2 else f"Field_{n_fields + 2}_{k - 1}")
    return out


def q(name: str) -> str:
    return '"' + str(name).replace('"', '""') + '"'


def safe_ident(prefix: str, node_id: str) -> str:
    """Sanitize a (possibly hyphenated) node id into a valid SQL identifier."""
    import re
    return prefix + re.sub(r"[^A-Za-z0-9_]", "_", str(node_id))


def mg_names(node_id: str) -> tuple[str, str]:
    """Make Group materialized view + mapping table names. Must match register_makegroups()."""
    return safe_ident("mgout_", node_id), safe_ident("mgmap_", node_id)


def sqltype(t: str) -> str:
    """Velocity type name -> DuckDB type. Alteryx's own type vocabulary is accepted
    too, so a converted .yxmd keeps its declared field types instead of silently
    collapsing every Double/Int32/V_WString to VARCHAR."""
    # Alteryx "Float" is a 4-byte single: the SM workflow retypes Weight to it,
    # so every weight is rounded to float32 before the Summarize sums it (3.2+4.7+2.1
    # = 9.99999976 < 10 -> the group is dropped) and its output prints 6739.4399.
    # Velocity's own "float" is DOUBLE; only the exact Alteryx spelling (or the
    # explicit float32/real words) selects REAL.
    if (t or "").strip() == "Float":
        return "REAL"
    return {
        # Velocity vocabulary (what the Select grid emits)
        "string": "VARCHAR", "int": "BIGINT", "float": "DOUBLE",
        "float32": "REAL", "real": "REAL",
        "decimal": "DECIMAL(38,4)", "bool": "BOOLEAN", "date": "DATE",
        "datetime": "TIMESTAMP",
        # Alteryx vocabulary (what a .yxmd SelectField/FormulaField declares)
        "byte": "UTINYINT", "int16": "SMALLINT", "int32": "INTEGER", "int64": "BIGINT",
        "fixeddecimal": "DECIMAL(38,4)", "double": "DOUBLE",
        "v_string": "VARCHAR", "wstring": "VARCHAR", "v_wstring": "VARCHAR",
        "time": "TIME", "blob": "BLOB", "spatialobj": "VARCHAR",
    }.get((t or "").strip().lower(), "VARCHAR")


# coerce a possibly-formatted numeric column ($1,234.56 / 1 234) to DOUBLE for math.
# A numeric column is cast directly: the old VARCHAR round-trip printed a REAL
# (Alteryx Float) 3.2f back as '3.2' and re-read it as the double 3.2, silently
# undoing the single-precision rounding Designer applies before it sums. Only a
# value that is not a plain number falls back to stripping currency marks.
def numx(c: str) -> str:
    col = q(c)
    return (f"COALESCE(TRY_CAST({col} AS DOUBLE), "
            f"TRY_CAST(regexp_replace(CAST({col} AS VARCHAR), '[$,€£₹\\s]', '', 'g') AS DOUBLE))")


# supported explicit date layouts -> strptime pattern
DATE_FMT = {
    "yyyy-mm-dd": "%Y-%m-%d",
    "dd-mm-yyyy": "%d-%m-%Y",
    "mm-dd-yyyy": "%m-%d-%Y",
    "yyyy-dd-mm": "%Y-%d-%m",
}


def _expand_delims(raw: str) -> list[str]:
    """Expand delimiter escapes (\\t \\n \\r \\s \\\\) into literal chars."""
    esc = {"t": "\t", "n": "\n", "r": "\r", "s": " ", "\\": "\\"}
    out, i, s = [], 0, str(raw)
    while i < len(s):
        if s[i] == "\\" and i + 1 < len(s):
            out.append(esc.get(s[i + 1], s[i + 1]))
            i += 2
        else:
            out.append(s[i])
            i += 1
    return [c for c in out if c != ""]


def _delim_class(raw: str) -> str:
    """Build a regex character class matching any of the delimiter characters."""
    chars = _expand_delims(raw) or [","]
    parts = []
    for ch in dict.fromkeys(chars):  # dedupe, preserve order
        if ch in "\\^]-":
            parts.append("\\" + ch)
        elif ch == "\t":
            parts.append("\\t")
        elif ch == "\n":
            parts.append("\\n")
        elif ch == "\r":
            parts.append("\\r")
        else:
            parts.append(ch)
    return "[" + "".join(parts) + "]"


def _str_lit(s) -> str:
    """A quoted SQL string literal."""
    return "'" + str(s).replace("'", "''") + "'"


def _sql_lit(s: str) -> str:
    return str(s).replace("\\", "\\\\").replace("'", "''")


def _rx_lit(s: str) -> str:
    """Escape a regex/replacement for a DuckDB single-quoted literal.

    DuckDB does NOT process backslash escapes inside single quotes, so '\\d'
    is already the regex \\d — only single quotes must be doubled. Escaping
    backslashes here would corrupt the pattern.
    """
    return str(s).replace("'", "''")


def _count_groups(pat: str) -> int:
    """Count capturing groups '(' — ignoring escaped '\\(' and non-capturing '(?'."""
    n, i, s = 0, 0, str(pat)
    while i < len(s):
        if s[i] == "\\":
            i += 2
            continue
        if s[i] == "(" and s[i + 1:i + 2] != "?":
            n += 1
        i += 1
    return n


def _dollar_to_backslash(s: str) -> str:
    """Alteryx replacement backrefs ($1) -> DuckDB/Boost (\\1)."""
    import re
    return re.sub(r"\$(\d+)", r"\\\1", str(s))


SPATIAL_TOOLS = {"velocity.createpoints", "velocity.distance", "velocity.spatialinfo", "velocity.buffer",
                 "velocity.tradearea", "velocity.polybuild", "velocity.polysplit", "velocity.spatialmatch",
                 "velocity.findnearest", "velocity.generalize", "velocity.smooth", "velocity.makegrid",
                 "velocity.spatialprocess"}

_ALTERYX_FMT_TOK = {
    "Month": "%B", "Mon.": "%b", "Mon": "%b", "day": "%A", "dy.": "%a", "dy": "%a",
    "yyyy": "%Y", "yy": "%y", "MM": "%m", "dd": "%d", "HH": "%H", "hh": "%H",
    "mm": "%M", "ss": "%S", "ffff": "%f", "fff": "%f", "ff": "%f", "tt": "%p",
    "M": "%m", "d": "%d", "H": "%H", "h": "%I", "s": "%S", "y": "%y",
}


def alteryx_fmt(fmt: str) -> str:
    """Convert an Alteryx pattern-style datetime format (e.g. 'dd/MM/yyyy HH:mm:ss')
    to a strptime/strftime %-format. If it already contains '%', pass through."""
    import re
    fmt = str(fmt or "")
    if "%" in fmt:
        return fmt
    rx = re.compile("|".join(sorted((re.escape(k) for k in _ALTERYX_FMT_TOK), key=len, reverse=True)))
    return rx.sub(lambda m: _ALTERYX_FMT_TOK[m.group(0)], fmt)


def date_parse(col_sql: str, fmt: str | None) -> str:
    """Null-safe parse of a date column to DATE.

    fmt None/"auto" -> DuckDB auto-detect (ISO etc.). An explicit layout parses
    with try_strptime after normalizing separators (/, ., space -> '-'), so
    dd/mm/yyyy, dd.mm.yyyy and dd-mm-yyyy all work. Blank / malformed -> NULL.
    """
    iso = f"TRY_CAST({col_sql} AS DATE)"  # already-DATE columns + ISO strings
    if not fmt or fmt == "auto" or fmt not in DATE_FMT:
        return iso
    norm = f"regexp_replace(CAST({col_sql} AS VARCHAR), '[/.\\s]', '-', 'g')"
    strp = f"TRY_CAST(try_strptime({norm}, '{DATE_FMT[fmt]}') AS DATE)"
    # explicit layout wins when the raw string is still present; otherwise fall back
    # to the ISO cast (DuckDB may have already parsed the column to DATE at ingest).
    return f"COALESCE({strp}, {iso})"


AGG = {
    "sum": lambda c: f"sum({numx(c)})",
    "avg": lambda c: f"avg({numx(c)})",
    "mean": lambda c: f"avg({numx(c)})",
    "min": lambda c: f"min({q(c)})",
    "max": lambda c: f"max({q(c)})",
    "count": lambda c: "count(*)",
    "countnonnull": lambda c: f"count({q(c)})",
    "countdistinct": lambda c: f"count(DISTINCT {q(c)})",
    "median": lambda c: f"median({numx(c)})",
    "p25": lambda c: f"quantile_cont({numx(c)}, 0.25)",
    "p75": lambda c: f"quantile_cont({numx(c)}, 0.75)",
    "p90": lambda c: f"quantile_cont({numx(c)}, 0.90)",
    "std": lambda c: f"stddev_samp({numx(c)})",
    "variance": lambda c: f"var_samp({numx(c)})",
    "product": lambda c: f"product({numx(c)})",
    "mode": lambda c: f"mode({q(c)})",
    "countnull": lambda c: f"(count(*) - count({q(c)}))",
    "countblank": lambda c: f"count(*) FILTER (WHERE {q(c)} IS NULL OR trim(CAST({q(c)} AS VARCHAR)) = '')",
    "countnonblank": lambda c: f"count(*) FILTER (WHERE {q(c)} IS NOT NULL AND trim(CAST({q(c)} AS VARCHAR)) <> '')",
    "first": lambda c: f"first({q(c)})",
    "last": lambda c: f"last({q(c)})",
    "longest": lambda c: f"arg_max(CAST({q(c)} AS VARCHAR), length(CAST({q(c)} AS VARCHAR)))",
    "shortest": lambda c: f"arg_min(CAST({q(c)} AS VARCHAR), length(CAST({q(c)} AS VARCHAR)))",
    "concat": lambda c: f"string_agg(CAST({q(c)} AS VARCHAR), ', ')",
    "concatdistinct": lambda c: f"string_agg(DISTINCT CAST({q(c)} AS VARCHAR), ', ')",
}


class CompileError(Exception):
    pass


def DATASET_NAME(source: str) -> str:      # noqa: N802 - replaced by the app
    """The original file name of an uploaded dataset, for the file-name column a
    Dynamic Input adds. The app installs the real lookup at import; on its own the
    engine has no catalogue, so the id stands in."""
    return ""


def BLOB_FILES(source: str) -> "list[tuple[str, str]]":      # noqa: N802 - replaced by the app
    """[(file name, server path)] of an uploaded file bundle, for Blob Input. The app
    installs the real lookup (access is checked with the workflow's other sources)."""
    return []


class Compiler:
    def __init__(self, workflow: dict, resolve_source: Callable[[str], str],
                 probe: "Callable[[str, bool], list[dict]] | None" = None,
                 overrides: "dict[tuple[str, str], str] | None" = None):
        self.nodes = {n["id"]: n for n in workflow.get("nodes", [])}
        self.edges = workflow.get("edges", [])
        self.resolve = resolve_source
        # probe(sql, stats) -> [{"name","type","nonnull"?}] — lets schema-aware tools
        # (Data Cleansing) know column types / all-null columns at compile time.
        self.probe = probe
        # overrides[(node_id, anchor)] = SQL to use INSTEAD of compiling that
        # node — the graph runner materialises each node once as a temp table
        # and points downstream compiles at it, so a 127-node chain costs the
        # sum of its nodes instead of recompiling every prefix.
        self.overrides = overrides or {}
        self._stack: set[tuple[str, str]] = set()
        # Compiled SQL per (node, anchor). Real workflows are diamonds — the same
        # upstream chain is reached through several joins — and without this every
        # reach recompiled (and re-probed) the whole prefix. Compilation is a pure
        # function of the workflow, so the first result is the only one needed.
        self._memo: dict[tuple[str, str], str] = {}

    def inputs(self, node_id: str, anchor: str) -> list[tuple[str, str]]:
        out = []
        for e in self.edges:
            if e["target"] == node_id and e["targetAnchor"] == anchor:
                out.append((e["source"], e["sourceAnchor"]))
        return out

    def one_input(self, node_id: str, anchor: str = "input") -> str:
        srcs = self.inputs(node_id, anchor)
        if not srcs:
            raise CompileError(f"Node {node_id} has no '{anchor}' input")
        return self.sql_for(*srcs[0])

    def _joinmulti_select(self, sqls: list[str], keys, n: int,
                          renames: "dict | None" = None,
                          drops: "set | None" = None) -> str:
        """Join Multiple projection: keys COALESCE'd across all inputs; every other
        column kept, with an input-number suffix when its name repeats (Alteryx
        marks duplicates for manual deselection — auto-renaming is safer).

        renames/drops apply the tool's embedded SelectFields (keyed on the
        Input_#N_<field> names Alteryx exposes) so a Layout downstream finds the
        renamed field (Input_#1_Layout -> SALES1) instead of losing that section."""
        renames = renames or {}
        drops = drops or set()
        # SelectFields name columns as Input_#N_<field>. The exact alias is applied
        # in the alias loop below. As a fallback we also match the BASE field name
        # (Input_#1_Layout -> Layout -> SALES1) for the case our input numbering
        # differs from Alteryx's — but ONLY when that base maps to a single rename,
        # so a join that renames Input_#1..5_Layout -> L1..L5 does not collide.
        _bases: dict[str, list[str]] = {}
        for _k, _v in renames.items():
            _b = re.sub(r"^Input_#\d+_", "", _k)
            _bases.setdefault(_b, []).append(_v)
        base_ren = {b: vs[0] for b, vs in _bases.items() if len(vs) == 1}
        # keys arrives either as one shared list or per-input lists
        kbi = keys if keys and isinstance(keys[0], list) else [list(keys)] * n
        while len(kbi) < n:
            kbi.append(kbi[0])
        schemas: list[list[str]] = []
        if self.probe is not None:
            try:
                schemas = [[m["name"] for m in self.probe(s)] for s in sqls]
            except Exception:  # noqa: BLE001
                schemas = []
        if not schemas or any(not s for s in schemas):
            return "*"  # schema unknown (probe-less compile): raw star
        keyset = {kbi[i][p].lower() for i in range(min(n, len(kbi)))
                  for p in range(len(kbi[i]))}
        parts = []
        npos = min(len(k) for k in kbi[:n] if k) if any(kbi[:n]) else 0
        for p in range(npos):
            refs = ", ".join(f"j{i}.{q(kbi[i][p])}" for i in range(n))
            parts.append(f"COALESCE({refs}) AS {q(kbi[0][p])}")
        seen = set(keyset)
        for i, cols in enumerate(schemas):
            for c in cols:
                if c.lower() in keyset or c == "__rn":
                    continue
                name = base_ren.pop(c, c)         # apply SelectFields rename by base name
                if name.lower() in seen:
                    base, k2 = f"{c}_{i + 1}", 2
                    name = base
                    while name.lower() in seen:
                        name = f"{base}_{k2}"
                        k2 += 1
                seen.add(name.lower())
                parts.append(f"j{i}.{q(c)} AS {q(name)}")
        # Alteryx's own output vocabulary: Input_#N_<field>. The imported
        # workflows reference these names in later joins, uniques and filters, so
        # emit them as aliases alongside the friendly names above. A column that
        # is ALREADY Input_#N_-prefixed (it came from an upstream join) is carried
        # forward verbatim by the friendly pass, so re-prefixing it here would only
        # manufacture Input_#1_Input_#2_<field> junk that compounds at every
        # downstream join -- skip it.
        for i, cols in enumerate(schemas):
            for c in cols:
                if c == "__rn" or re.match(r"^Input_#\d+_", c):
                    continue
                alias = f"Input_#{i + 1}_{c}"
                if alias.lower() in seen:
                    continue
                if alias in drops:
                    continue                      # deselected in the tool's SelectFields
                out_name = renames.get(alias, alias)
                seen.add(alias.lower())
                parts.append(f"j{i}.{q(c)} AS {q(out_name)}")
        return ", ".join(parts) if parts else "*"

    def sql_for(self, node_id: str, anchor: str) -> str:
        key = (node_id, anchor)
        if key in self.overrides:
            return self.overrides[key]
        if key in self._memo:
            return self._memo[key]
        if key in self._stack:
            raise CompileError("Cycle detected")
        self._stack.add(key)
        try:
            sql = self._dispatch(node_id, anchor)
        finally:
            self._stack.discard(key)
        self._memo[key] = sql
        return sql

    def field_sources(self, node_id: str, depth: int = 0) -> dict[str, str]:
        """Field Info's Source column: where each field (lower-cased name) was made.
        A Text Input says 'TextInput:', a Formula 'Formula: <expr>', a file input
        'File: <path>'; every other tool passes its inputs' sources through."""
        node = self.nodes.get(node_id) or {}
        tool, cfg = node.get("toolId", ""), node.get("config") or {}
        if tool == "velocity.textinput":
            return {"*": "TextInput:"}
        if tool in ("velocity.input", "velocity.dynamicinput"):
            return {"*": f"File: {cfg.get('sourcePath') or cfg.get('source') or ''}"}
        out: dict[str, str] = {}
        if depth < 200:
            for e in self.edges:
                if e["target"] == node_id:
                    for k, v in self.field_sources(e["source"], depth + 1).items():
                        out.setdefault(k, v)
        if tool == "velocity.formula":
            for fd in cfg.get("formulas") or [{"target": cfg.get("target"), "expression": cfg.get("expression")}]:
                if fd.get("target"):
                    out[str(fd["target"]).lower()] = f"Formula: {fd.get('expression') or ''}"
        return out

    def detoured(self, node_id: str, depth: int = 0) -> bool:
        """True when the node sits on the side of a Detour that is switched off — Designer
        does not run those tools at all. A Detour End is live while any input is."""
        tool = (self.nodes.get(node_id) or {}).get("toolId", "")
        ins = [e for e in self.edges if e["target"] == node_id]
        if depth > 500 or not ins:
            return False
        dead = []
        for e in ins:
            src = self.nodes.get(e["source"]) or {}
            if src.get("toolId") == "velocity.detour":
                on = "right" if (src.get("config") or {}).get("right") else "left"
                dead.append(e["sourceAnchor"] != on or self.detoured(e["source"], depth + 1))
            else:
                dead.append(self.detoured(e["source"], depth + 1))
        return all(dead) if tool == "velocity.detourend" else any(dead)

    def _spatial(self, node_id: str, anchor: str, tool: str, cfg: dict) -> str:
        """The Spatial tools. Objects are GeoJSON text; the maths is in spatial.py (ayx_st_*)."""
        units = str(cfg.get("units") or "Miles")
        ul = _str_lit(units)

        def keep_source(fld: str, new: str, expr: str, inp: str) -> str:
            body = f"SELECT *, {expr} AS {q(new)} FROM ({inp}) _s"
            return body if cfg.get("includeSource", True) else f"SELECT * EXCLUDE ({q(fld)}) FROM ({body}) _k"

        if tool == "velocity.createpoints":
            x, y = cfg.get("x") or cfg.get("lng"), cfg.get("y") or cfg.get("lat")
            if not x or not y:
                raise CompileError("Create Points: choose the X (longitude) and Y (latitude) fields")
            if x == y:
                raise CompileError("Different fields must be specified for X and Y.")
            div = " / 1000000.0" if str(cfg.get("mode") or "").lower() == "int" else ""
            return (f"SELECT *, ayx_st_point(TRY_CAST({q(x)} AS DOUBLE){div}, TRY_CAST({q(y)} AS DOUBLE){div}) "
                    f"AS \"Centroid\" FROM ({self.one_input(node_id)}) _s")

        if tool in ("velocity.spatialmatch", "velocity.findnearest"):
            tins, uins = self.inputs(node_id, "target") or self.inputs(node_id, "input"), self.inputs(node_id, "universe")
            if not tins or not uins:
                raise CompileError("Connect both the Target (T) and Universe (U) inputs")
            t_sql, u_sql = self.sql_for(*tins[0]), self.sql_for(*uins[0])
            tf, uf = cfg.get("targetField") or "SpatialObj", cfg.get("universeField") or "SpatialObj"
            tcols = [m["name"] for m in self.probe(t_sql)] if self.probe else []
            ucols = [m["name"] for m in self.probe(u_sql)] if self.probe else []
            tl = {c.lower() for c in tcols}
            # A Universe field whose name the Target already has comes through as Universe_<name>.
            usel = ", ".join(f"u.{q(c)} AS {q('Universe_' + c if c.lower() in tl else c)}" for c in ucols) or "u.*"
            numbered = f"SELECT *, row_number() OVER () AS _t_rn FROM ({t_sql}) _a"
            if tool == "velocity.spatialmatch":
                hit = f"ayx_st_match(t.{q(tf)}, u.{q(uf)}, {_str_lit(cfg.get('method') or 'Intersects')})"
                # ponytail: every Target x Universe pair is tested; add a bounding-box index for big layers
                if anchor == "unmatched":
                    return (f"SELECT * EXCLUDE (_t_rn) FROM ({numbered}) t WHERE NOT EXISTS (SELECT 1 FROM ({u_sql}) u "
                            f"WHERE COALESCE({hit}, FALSE))")
                return (f"SELECT t.* EXCLUDE (_t_rn), {usel} FROM ({numbered}) t, ({u_sql}) u "
                        f"WHERE COALESCE({hit}, FALSE) ORDER BY t._t_rn")
            unit_name = "Kilometers" if units.lower().startswith("k") else "Miles"
            dcol = f"Distance{unit_name}"
            maxd = float(cfg.get("maxDistance") or 0)
            ignore0 = " AND _d > 0" if cfg.get("ignore0") else ""
            within = f" AND _d <= {maxd}" if maxd > 0 else ""
            pairs = (f"SELECT t.*, {usel}, ayx_st_distance(t.{q(tf)}, u.{q(uf)}, {_str_lit(unit_name)}, FALSE) "
                     f"AS {q(dcol)}, ayx_st_cardinal(t.{q(tf)}, u.{q(uf)}) AS \"Direction\" "
                     f"FROM ({numbered}) t, ({u_sql}) u")
            # Designer's columns end: FindNearestRank (Int16), Distance<Units>, Direction (target -> match)
            ranked = (f"SELECT * EXCLUDE ({q(dcol)}, \"Direction\"), CAST(row_number() OVER (PARTITION BY _t_rn "
                      f"ORDER BY {q(dcol)}) AS SMALLINT) AS \"FindNearestRank\", {q(dcol)}, \"Direction\" "
                      f"FROM ({pairs}) p WHERE {q(dcol)} IS NOT NULL"
                      + within.replace("_d", q(dcol)) + ignore0.replace("_d", q(dcol)))
            best = f"SELECT * FROM ({ranked}) r WHERE \"FindNearestRank\" <= {int(cfg.get('howMany') or 1)}"
            if anchor == "unmatched":
                return (f"SELECT * EXCLUDE (_t_rn) FROM ({numbered}) t WHERE _t_rn NOT IN "
                        f"(SELECT _t_rn FROM ({best}) b)")
            return f"SELECT * EXCLUDE (_t_rn) FROM ({best}) b ORDER BY _t_rn, \"FindNearestRank\""

        inp = self.one_input(node_id)
        fld = cfg.get("field") or "SpatialObj"
        g = q(fld)

        if tool == "velocity.spatialprocess":
            f1, f2, action = cfg.get("field1") or "", cfg.get("field2") or "", cfg.get("action") or "Combine"
            if not f1 or not f2 or f1 == f2:
                raise CompileError("Different fields must be specified for field1 and field2.")
            body = (f"SELECT *, ayx_st_process({q(f1)}, {q(f2)}, {_str_lit(action)}) AS \"SpatialObj_Process\" "
                    f"FROM ({inp}) _s")
            return f"SELECT * FROM ({body}) _p WHERE \"SpatialObj_Process\" IS NOT NULL" if cfg.get("noEmpty") else body

        if tool == "velocity.distance":
            src, dst = cfg.get("source") or "", cfg.get("dest") or ""
            if not src or not dst:
                raise CompileError("Distance: choose the Source and Destination spatial fields")
            if src == dst:
                raise CompileError(f"Tool configured to compute the distance between {src} and itself.")
            unit_name = {"k": "Kilometers", "m": "Meters" if units.lower().startswith("me") else "Miles",
                         "f": "Feet"}.get(units[:1].lower(), "Miles")
            cols = []
            if cfg.get("outputDistance", True):
                cols.append(f"ayx_st_distance({q(src)}, {q(dst)}, {_str_lit(unit_name)}, "
                            f"{'TRUE' if cfg.get('insideEdge') else 'FALSE'}) AS {q('Distance' + unit_name)}")
            if cfg.get("cardinal"):
                cols.append(f"ayx_st_cardinal({q(src)}, {q(dst)}) AS \"Direction\"")
            if cfg.get("degrees"):
                cols.append(f"CAST(ayx_st_degrees({q(src)}, {q(dst)}) AS FLOAT) AS \"DirectionDegrees\"")
            if not cols:
                raise CompileError("Tool configured to do no calculations and have no output.")
            return f"SELECT *, {', '.join(cols)} FROM ({inp}) _s"

        if tool == "velocity.spatialinfo":
            taken = {m["name"].lower() for m in self.probe(inp)} if self.probe else set()

            def fresh(n: str) -> str:  # Designer renames a clashing new field to <name>2, <name>3...
                k, cand = 2, n
                while cand.lower() in taken:
                    cand, k = f"{n}{k}", k + 1
                taken.add(cand.lower())
                return cand
            out = []
            for item in cfg.get("items") or ["AreaMi"]:
                num = {"AreaMi": ["AreaSqMi"], "AreaKm": ["AreaSqKm"], "LengthMi": ["LengthMi"],
                       "LengthKm": ["LengthKm"], "NumParts": ["NumParts"], "NumPoints": ["NumPoints"],
                       "CentroidXY": ["CentroidX", "CentroidY"], "RectXY": ["BR_Left", "BR_Top", "BR_Right", "BR_Bottom"],
                       "EndPointsXY": ["Start_X", "Start_Y", "End_X", "End_Y"]}.get(item)
                obj = {"CentroidObj": ["Centroid"], "RectPolygon": ["BR_Polygon"], "RectObj": ["BR_TopLeft", "BR_BottomRight"],
                       "EndPointsObj": ["Start", "End"]}.get(item)
                if num:
                    cast = "INTEGER" if item in ("NumParts", "NumPoints") else "DOUBLE"
                    out += [f"CAST(ayx_st_info({g}, '{n}') AS {cast}) AS {q(fresh(n))}" for n in num]
                elif obj:
                    out += [f"ayx_st_info_obj({g}, '{n}') AS {q(fresh(n))}" for n in obj]
                elif item == "ObjType":
                    out.append(f"ayx_st_type({g}) AS {q(fresh('ObjType'))}")
                else:
                    raise CompileError(f'Unknown SpatialInfo Item: "{item}"')
            return f"SELECT *, {', '.join(out)} FROM ({inp}) _s"

        if tool in ("velocity.buffer", "velocity.generalize", "velocity.smooth"):
            if tool == "velocity.buffer":
                size = (f"TRY_CAST({q(cfg.get('sizeField'))} AS DOUBLE)" if cfg.get("sizeFromField")
                        else str(float(cfg.get("size") or 1)))
                expr, suffix = f"ayx_st_buffer({g}, {size}, {ul})", "_Buffer"
            elif tool == "velocity.generalize":
                expr, suffix = f"ayx_st_generalize({g}, {float(cfg.get('threshold') or 1)}, {ul})", "_Generalize"
            else:
                expr = f"ayx_st_smooth({g}, {int(cfg.get('passes') or 2)}, {float(cfg.get('maxRadius') or 1)}, {ul})"
                suffix = "_Smooth"
            return keep_source(fld, fld + suffix, expr, inp)

        if tool == "velocity.tradearea":
            if cfg.get("radiusFromField"):
                radii = [f"TRY_CAST({q(cfg.get('radiusField'))} AS DOUBLE)"]
            else:
                try:
                    radii = [str(float(r)) for r in str(cfg.get("radii") or "").replace(";", ",").split(",") if r.strip()]
                except ValueError as e:
                    raise CompileError(f"There is a syntax error in the Radii: {cfg.get('radii')}.") from e
            if not radii:
                raise CompileError("A radius is required for this tool.")
            numbered = f"SELECT *, row_number() OVER () AS _rn FROM ({inp}) _a"
            parts = [f"SELECT *, ayx_st_buffer({g}, {r}, {ul}) AS \"SpatialObject_TradeArea\", {r} AS \"RadiusSize\", "
                     f"{k} AS _rk FROM ({numbered}) _s" for k, r in enumerate(radii)]
            body = ("SELECT * EXCLUDE (_rn, _rk) FROM (" + " UNION ALL ".join(f"({p})" for p in parts)
                    + ") _u ORDER BY _rn, _rk")
            return body if cfg.get("includeSource", True) else f"SELECT * EXCLUDE ({g}) FROM ({body}) _k"

        if tool == "velocity.polybuild":
            grp, seq = cfg.get("groupField"), cfg.get("sequenceField")
            order = f" ORDER BY {q(seq)}" if seq else " ORDER BY _rn"
            built = f"ayx_st_build(list({g}{order}), {_str_lit(cfg.get('buildType') or 'SequencePolygon')}) AS \"SpatialObj_Built\""
            numbered = f"(SELECT *, row_number() OVER () AS _rn FROM ({inp}) _r) _s"
            if not grp:
                return f"SELECT {built} FROM {numbered}"
            # ponytail: groups come out in first-appearance order. AMP's own order is deterministic
            # but follows no rule found in three truth runs (A,C,B -> B,A,C; six names tried).
            return f"SELECT {q(grp)}, {built} FROM {numbered} GROUP BY {q(grp)} ORDER BY min(_rn)"

        if tool == "velocity.polysplit":
            how = str(cfg.get("splitTo") or "Point")
            extra = ', p.n AS "Split_SequenceNum"' if how.lower() == "point" else ""
            return (f"SELECT s.* EXCLUDE (_parts, _rn, {g}), p.g AS \"Split_SpatialObj\"{extra} "
                    f"FROM (SELECT *, ayx_st_split({g}, {_str_lit(how)}) AS _parts, row_number() OVER () AS _rn "
                    f"FROM ({inp}) _a) s, UNNEST(s._parts) AS u(p) ORDER BY s._rn, p.n")

        if tool == "velocity.makegrid":
            size = float(cfg.get("size") or 1)
            clip = "TRUE" if cfg.get("clip") else "FALSE"
            if cfg.get("perObject"):
                return (f"SELECT s.* EXCLUDE (_cells, _rn, {g}), c.name AS \"GridName\", c.g AS \"Grid\" FROM "
                        f"(SELECT *, ayx_st_grid({g}, {size}, {ul}, {clip}) AS _cells, row_number() OVER () AS _rn "
                        f"FROM ({inp}) _a) s, UNNEST(s._cells) AS u(c) ORDER BY s._rn, c.k")
            return (f"SELECT c.name AS \"GridName\", c.g AS \"Grid\" FROM (SELECT ayx_st_grid(ayx_st_union(list({g})), "
                    f"{size}, {ul}, {clip}) AS _cells FROM ({inp}) _a) s, UNNEST(s._cells) AS u(c)")

        raise CompileError(f"{tool} is not available")

    def dynreplace_rules(self, node_id: str):
        """Dynamic Replace's R rows -> (D sql, [(field, [(condition, value, label)])], {field: sql type}).
        Rules apply in R order and the first true condition wins."""
        cfg = self.nodes[node_id].get("config") or {}
        if self.probe is None:
            raise CompileError("Dynamic Replace needs the engine (it reads the R input's rules)")
        inp = self.one_input(node_id)
        rins = self.inputs(node_id, "right")
        if not rins:
            raise CompileError("Dynamic Replace: connect the R (Expressions) input")
        right = self.sql_for(*rins[0])
        fcol, ecol, vcol = (cfg.get(k) or "" for k in ("nameField", "exprField", "valueField"))
        rows = self.probe.fetchrow(
            f"SELECT list(struct_pack(n := CAST({q(fcol)} AS VARCHAR), e := CAST({q(ecol)} AS VARCHAR), "
            f"v := CAST({q(vcol)} AS VARCHAR))) FROM ({right}) _r")[0] or []
        types = {f["name"]: f.get("raw") or "VARCHAR" for f in self.probe(inp)}
        by_lower = {n.lower(): n for n in types}
        rules: dict[str, list] = {}
        for r in rows:
            name = by_lower.get(str(r["n"] or "").lower())
            if name is None:
                continue
            fix = lambda s: s.replace('"_CurrentField_"', q(name)).replace(  # noqa: E731
                '"_CurrentFieldName_"', _str_lit(name))
            cond = fix(vel_to_sql(r["e"] or "0"))
            val = fix(vel_to_sql(r["v"] or "")) if cfg.get("valueIsExpression") else \
                (_str_lit(r["v"]) if r["v"] is not None else "NULL")
            rules.setdefault(name, []).append((f"CAST(({cond}) AS BOOLEAN)", val, r["v"]))
        return inp, list(rules.items()), types

    def _dispatch(self, node_id: str, anchor: str) -> str:
        node = self.nodes.get(node_id)
        if not node:
            raise CompileError(f"Unknown node {node_id}")
        tool = node["toolId"]
        cfg = node.get("config", {}) or {}

        if cfg.get("disabled"):
            # Alteryx does not run a tool inside a disabled container, and neither
            # does anything downstream of it. Say so rather than quietly producing
            # results the original workflow never would.
            raise CompileError(
                "This tool is switched off (it sits in a disabled container in the "
                "imported workflow). Enable it to include it in the run.")

        if tool in ("velocity.input", "velocity.dbinput", "velocity.s3input",
                    "velocity.restinput", "velocity.deltaread", "velocity.directory",
                    "velocity.gsheets"):
            if not str(cfg.get("source", "")).strip():
                # Every input of a freshly imported workflow starts unbound, so this
                # is the first error most users will meet. Say what to do instead of
                # letting it surface as 'Table with name ds_ does not exist'.
                orig = cfg.get("sourcePath")
                where = f" (originally {orig})" if orig else ""
                raise CompileError(
                    f"This Input has no data source{where}. Pick an uploaded dataset "
                    f"or upload the file to bind it.")
            src = self.resolve(cfg.get("source", ""))
            if anchor == "quarantine":
                # malformed rows are dropped at ingest; nothing to quarantine at query time
                return f"SELECT * FROM {src} WHERE FALSE"
            ff = cfg.get("filenameField")
            if ff:
                fname = str(cfg.get("source", "")).replace("'", "")
                sql = f"SELECT *, '{fname}' AS {q(ff)} FROM {src}"
            else:
                sql = f"SELECT * FROM {src}"
            lim = int(cfg.get("limit", 0) or 0)
            if lim > 0:
                sql = f"SELECT * FROM ({sql}) LIMIT {lim}"
            return sql

        if tool == "velocity.dynamicinput":
            # Alteryx Dynamic Input / a "read every file" batch macro: many uploaded
            # files read as ONE stream. Designer's batch macros over a Directory
            # listing do exactly this, and a .yxmd cannot carry the macro itself.
            srcs = [s_ for s_ in (cfg.get("sources") or []) if str(s_).strip()]
            if not srcs:
                raise CompileError(
                    "Dynamic Input has no files. Add the files it should read "
                    "(the folder the original workflow enumerated).")
            cfg_names = cfg.get("names") if isinstance(cfg.get("names"), dict) else {}
            names = [str(cfg_names.get(s_) or DATASET_NAME(str(s_)) or s_) for s_ in srcs]
            ff = cfg.get("filenameField")
            by_name = str(cfg.get("unionBy") or "position").lower() == "name"
            parts: list[str] = []
            canon: list[str] = []
            for i, s_ in enumerate(srcs):
                src = self.resolve(str(s_))
                cols: list[str] = []
                if self.probe is not None:
                    try:
                        cols = [m["name"] for m in self.probe(f"SELECT * FROM {src}")]
                    except Exception:  # noqa: BLE001 - unreadable: let the union try
                        cols = []
                if by_name or not cols:
                    sel = "*"
                else:
                    # POSITIONAL union, which is what a file-fixer macro does: the
                    # first file's headings are canonical, so a month whose 14th
                    # column is spelled differently still lands in the same field.
                    if not canon:
                        canon = cols
                    pick = [f"{q(c)} AS {q(canon[j])}" for j, c in enumerate(cols[:len(canon)])]
                    pick += [f"NULL AS {q(canon[j])}" for j in range(len(cols), len(canon))]
                    sel = ", ".join(pick) if pick else "*"
                one = f"SELECT {sel} FROM {src}"
                if ff:
                    lit = (names[i] or str(s_)).replace("'", "''")
                    one = f"SELECT *, '{lit}' AS {q(ff)} FROM ({one})"
                parts.append(one)
            glue = " UNION ALL BY NAME " if by_name else " UNION ALL "
            sql = glue.join(f"({p_})" for p_ in parts) if len(parts) > 1 else parts[0]
            lim = int(cfg.get("limit", 0) or 0)
            return f"SELECT * FROM ({sql}) LIMIT {lim}" if lim > 0 else sql

        if tool in ("velocity.python", "velocity.r", "velocity.runcommand"):
            # Run before compiling by main.register_code_tools (policy-gated); read its result here.
            k = int(re.sub(r"\D", "", anchor) or 1)
            view = f"{safe_ident('codeout_', node_id)}_{k}"
            if self.probe is not None:
                try:
                    self.probe(f"SELECT * FROM {view}")
                except Exception as e:  # noqa: BLE001
                    raise CompileError(f"{tool.split('.')[-1]} output {k} has no data: the tool did not run "
                                       f"or did not write that output.") from e
            return f"SELECT * FROM {view}"

        if tool == "velocity.download":
            inp = self.one_input(node_id)
            url = q(cfg.get("urlField") or "URL")
            consts = {str(h.get("name")): str(h.get("value") or "") for h in cfg.get("headers") or [] if h.get("name")}
            hdr_parts = [f"{_str_lit(k)}, {_str_lit(v)}" for k, v in consts.items()]
            hdr_parts += [f"{_str_lit(f)}, CAST({q(f)} AS VARCHAR)" for f in cfg.get("headerFields") or []]
            headers = f"CAST(json_object({', '.join(hdr_parts)}) AS VARCHAR)" if hdr_parts else "NULL"
            comp = [f"{_str_lit(n.get('name'))}, {_str_lit(n.get('value') or '')}" for n in cfg.get("compose") or []
                    if n.get("name")]
            comp += [f"{_str_lit(f)}, CAST({q(f)} AS VARCHAR)" for f in cfg.get("composeFields") or []]
            mode = (cfg.get("bodyMode") or "compose").lower()
            if mode == "field" and cfg.get("bodyField"):
                body = f"CAST({q(cfg['bodyField'])} AS VARCHAR)"
            elif mode == "text":
                body = _str_lit(cfg.get("bodyText") or "")
            else:
                body = "NULL"
            compose = f"CAST(json_object({', '.join(comp)}) AS VARCHAR)" if comp and mode == "compose" else "NULL"
            blob = str(cfg.get("outputMode") or "String").lower() == "blob"
            call = (f"ayx_download(CAST({url} AS VARCHAR), {_str_lit((cfg.get('method') or 'GET').upper())}, "
                    f"{body}, {headers}, {'TRUE' if blob else 'FALSE'}, "
                    f"{'FALSE' if cfg.get('encodeUrls') is False else 'TRUE'}, {compose})")
            data = "_dl.blob" if blob else "_dl.data"
            return (f"SELECT * EXCLUDE (_dl), {data} AS \"DownloadData\", COALESCE(_dl.headers, _dl.error) "
                    f"AS \"DownloadHeaders\" FROM (SELECT *, {call} AS _dl FROM ({inp}) _i) _d")

        if tool == "velocity.apioutput":
            return f"SELECT * FROM ({self.one_input(node_id)})"

        if tool == "velocity.controlcontainer":
            # The Log anchor: the run (main.run_graph) replaces this with the real log of the
            # contained tools; compiled on its own it shows the container's own two lines.
            if anchor != "log" and anchor != "output":
                raise CompileError("A Control Container only has a Log output")
            tid = int(node_id) if str(node_id).isdigit() else 0
            return (f"SELECT * FROM (VALUES ({tid}, 'Info', 'Control Container Activated.'), "
                    f"({tid}, 'Info', 'Control Container Completed.')) t(\"ToolID\", \"MessageType\", \"Message\")")

        if tool == "velocity.bloboutput":
            # Records pass through; the run writes each Blob to a file bundle (main._blob_output).
            return f"SELECT * FROM ({self.one_input(node_id)})"

        if tool == "velocity.macrooutput":
            return f"SELECT * FROM ({self.one_input(node_id)})"

        if tool in ("velocity.textinput", "velocity.macroinput"):
            if tool == "velocity.macroinput" and not str(cfg.get("csv") or "").strip():
                raise CompileError("Macro Input has no template data. Add template rows, or use the macro inside a workflow.")
            sql = text_input_sql(str(cfg.get("csv") or ""))
            lim = int(cfg.get("limit", 0) or 0)
            return f"SELECT * FROM ({sql}) LIMIT {lim}" if lim > 0 else sql

        if tool in ("velocity.browse", "velocity.output", "velocity.chart"):
            return f"SELECT * FROM ({self.one_input(node_id)})"

        if tool == "velocity.select":
            inp = self.one_input(node_id)
            grid = cfg.get("grid") or {}
            colcfg = grid.get("cols") or {}
            order = grid.get("order") or []
            if not order:
                keep = cfg.get("keep") or []  # legacy
                sel = ", ".join(q(c) for c in keep) if keep else "*"
                return f"SELECT {sel} FROM ({inp})"
            # A Select carried over from another workflow routinely lists fields that
            # are not in the incoming data (renamed upstream, or the config outlived
            # the schema). Alteryx flags those as missing and carries on, so resolve
            # against the real schema and skip what is not there rather than letting
            # the whole workflow fail on a binder error.
            avail: dict[str, str] = {}
            if self.probe is not None:
                try:
                    avail = {m["name"].lower(): m["name"] for m in self.probe(inp)}
                except Exception:  # noqa: BLE001 - no probe, trust the config
                    avail = {}
            if cfg.get("orderChanged") is False and avail:
                # Designer's OrderChanged="False": fields keep their INCOMING order (seen in
                # a real run); the list only says keep / rename / retype.
                by_low = {n.lower(): n for n in order}
                order = [by_low.get(low, real) for low, real in avail.items()
                         if low in by_low or cfg.get("unknown")]
            parts, taken = [], set()
            for name in order:
                c = colcfg.get(name, {})
                if c.get("keep") is False:
                    continue
                real = avail.get(name.lower(), name) if avail else name
                if avail and name.lower() not in avail:
                    continue                      # missing field -> skipped, not fatal
                taken.add(real.lower())
                # TRY_CAST: a type override on dirty values yields NULL, never a crash.
                expr = f"TRY_CAST({q(real)} AS {sqltype(c['type'])})" if c.get("type") else q(real)
                alias = c.get("rename") or name
                parts.append(f"{expr} AS {q(alias)}")
            # Alteryx's '*Unknown' row: let fields the config never mentioned through.
            if cfg.get("unknown") and avail:
                for low, real in avail.items():
                    if low not in taken and real not in order:
                        parts.append(q(real))
            return f"SELECT {', '.join(parts) if parts else '*'} FROM ({inp})"

        if tool == "velocity.filter":
            inp = self.one_input(node_id)
            cond = self._filter_cond(cfg)
            if anchor == "false":
                return f"SELECT * FROM ({inp}) WHERE NOT COALESCE(({cond}), FALSE)"
            return f"SELECT * FROM ({inp}) WHERE COALESCE(({cond}), FALSE)"

        if tool == "velocity.formula":
            sql = self.one_input(node_id)
            formulas = cfg.get("formulas")
            if formulas is None:
                formulas = [{"target": cfg.get("target", "NewField"), "type": cfg.get("type", "auto"), "expression": cfg.get("expression", "NULL")}]
            # Probe the INPUT schema once and track the column set in Python as
            # each expression lands. Probing after every expression re-planned the
            # whole upstream chain per row of the tool (45 probes for the Performa
            # formula alone) and was most of a preview's latency.
            present: "dict[str, str] | None" = None
            if self.probe is not None:
                try:
                    present = {m["name"].lower(): m["name"] for m in self.probe(sql)}
                except Exception:  # noqa: BLE001 - probe unavailable, fall back to append
                    present = None
            for fd in formulas:
                if not fd.get("expression"):
                    continue
                if fd.get("enabled") is False:      # Alteryx keeps disabled rows in the XML
                    continue
                expr = vel_to_sql(fd["expression"])
                if fd.get("type") and fd["type"] != "auto":
                    expr = f"TRY_CAST({expr} AS {sqltype(fd['type'])})"
                target = fd.get("target", "NewField")
                # Writing to an EXISTING field must overwrite it in place, not append a
                # second column of the same name (which SELECT *, .. silently does and
                # which then resolves to the ORIGINAL value downstream). Alteryx's
                # Formula tool overwrites and keeps the field's position -> * REPLACE.
                existing = present.get(target.lower()) if present is not None else None
                if existing is not None:
                    sql = f"SELECT * REPLACE (({expr}) AS {q(existing)}) FROM ({sql})"
                else:
                    sql = f"SELECT *, ({expr}) AS {q(target)} FROM ({sql})"
                    if present is not None:
                        present[target.lower()] = target
            return sql

        if tool == "velocity.sort":
            inp = self.one_input(node_id)
            keys = cfg.get("keys")
            if keys is None and cfg.get("column"):
                keys = [{"column": cfg["column"], "dir": cfg.get("dir", "asc")}]
            keys = [k for k in (keys or []) if k.get("column")]
            if not keys:
                return f"SELECT * FROM ({inp})"
            order = ", ".join(f"{q(k['column'])} {'DESC' if k.get('dir') == 'desc' else 'ASC'} NULLS LAST" for k in keys)
            return f"SELECT * FROM ({inp}) ORDER BY {order}"

        if tool == "velocity.sample":
            inp = self.one_input(node_id)
            n = int(cfg.get("n", 100) or 100)
            method = cfg.get("method", "first")
            grp = cfg.get("groupBy") or []
            part = f"PARTITION BY {', '.join(q(g) for g in grp)} " if grp else ""
            if method == "chance":
                seed = int(cfg.get("seed", 42) or 42)
                pct = max(0.0, min(100.0, 100.0 / max(1, n)))
                return f"SELECT * FROM ({inp}) USING SAMPLE {pct}% (bernoulli, {seed})"
            if method == "first" and not grp:
                return f"SELECT * FROM ({inp}) LIMIT {n}"
            base = f"SELECT *, row_number() OVER ({part}ORDER BY 1) AS __rn, count(*) OVER ({part}) AS __cnt FROM ({inp})"
            if method == "last":
                where = f"__rn > __cnt - {n}"
            elif method == "skip":
                where = f"__rn > {n}"
            elif method == "everyn":
                where = f"(__rn - 1) % {n} = 0"
            elif method == "firstpct":
                where = f"__rn <= ceil(__cnt * {n} / 100.0)"
            else:
                where = f"__rn <= {n}"
            return f"SELECT * EXCLUDE(__rn, __cnt) FROM ({base}) WHERE {where}"

        if tool == "velocity.randpct":
            inp = self.one_input(node_id)
            pct = float(cfg.get("pct", 10) or 10)
            seed = int(cfg.get("seed", 42) or 42)
            return f"SELECT * FROM ({inp}) USING SAMPLE {pct}% (bernoulli, {seed})"

        if tool == "velocity.recordid":
            inp = self.one_input(node_id)
            name = cfg.get("name", "RecordID")
            start = int(cfg.get("start", 1) or 1)
            return f"SELECT (row_number() OVER () + {start - 1}) AS {q(name)}, * FROM ({inp})"

        if tool == "velocity.unique":
            inp = self.one_input(node_id)
            keys = cfg.get("keys") or []
            if keys:
                part = ", ".join(q(k) for k in keys)
                op = "= 1" if anchor != "dupe" else "> 1"
                # Alteryx: "The first record of each group is shown" on U, "the
                # remaining records" on D. An unordered row_number() picks an
                # arbitrary member of the group, so stamp the arrival order first
                # and rank by it — U is then genuinely the first occurrence.
                seq = f"SELECT *, row_number() OVER () AS __seq FROM ({inp})"
                return (f"SELECT * EXCLUDE(__seq) FROM ({seq}) "
                        f"QUALIFY row_number() OVER (PARTITION BY {part} ORDER BY __seq) {op}")
            return f"SELECT DISTINCT * FROM ({inp})" if anchor != "dupe" else f"SELECT * FROM ({inp}) WHERE FALSE"

        if tool == "velocity.summarize":
            inp = self.one_input(node_id)
            group = cfg.get("groupBy") or []
            aggs = [a for a in (cfg.get("aggs") or []) if a.get("column") and a.get("fn")]
            sel = []
            for g in group:
                sel.append(q(g))
            for a in aggs:
                fn = AGG.get(a["fn"], AGG["sum"])
                alias = a.get("as") or f"{a['fn']}_{a['column']}"
                sel.append(f"{fn(a['column'])} AS {q(alias)}")
            if not sel:
                sel = ["count(*) AS \"Count\""]
            gb = f" GROUP BY {', '.join(q(g) for g in group)}" if group else ""
            return f"SELECT {', '.join(sel)} FROM ({inp}){gb}"

        if tool == "velocity.countrecords":
            return f'SELECT count(*) AS "Count" FROM ({self.one_input(node_id)})'

        if tool == "velocity.makecolumns":
            inp = self.one_input(node_id)
            n = int(cfg.get("num", 3) or 3)
            if cfg.get("layout") == "vertical":
                base = f"SELECT *, (row_number() OVER () - 1) AS __rn, count(*) OVER () AS __cnt FROM ({inp})"
                idx = (f"SELECT * EXCLUDE(__rn, __cnt), "
                       f"(__rn % CAST(ceil(__cnt::DOUBLE / {n}) AS INT)) AS __grp, "
                       f"(__rn // CAST(ceil(__cnt::DOUBLE / {n}) AS INT)) AS __pos FROM ({base})")
            else:
                idx = (f"SELECT * EXCLUDE(__rn), (__rn % {n}) AS __pos, (__rn // {n}) AS __grp "
                       f"FROM (SELECT *, (row_number() OVER () - 1) AS __rn FROM ({inp}))")
            return f"SELECT * EXCLUDE(__grp) FROM (PIVOT ({idx}) ON __pos USING first(COLUMNS(* EXCLUDE (__grp, __pos))) GROUP BY __grp ORDER BY __grp)"

        if tool == "velocity.union":
            srcs = self.inputs(node_id, "input")
            if not srcs:
                raise CompileError("Union has no inputs")
            parts = [f"SELECT * FROM ({self.sql_for(s, a)})" for s, a in srcs]
            joiner = " UNION ALL " if cfg.get("by") == "position" else " UNION ALL BY NAME "
            return joiner.join(parts)

        if tool in ("velocity.join", "velocity.semijoin"):
            left = self.sql_for(*self.inputs(node_id, "left")[0])
            right = self.sql_for(*self.inputs(node_id, "right")[0])
            # key pairs: cfg.keys=[{left,right}] or legacy leftKey/rightKey
            pairs = cfg.get("keys") or ([{"left": cfg["leftKey"], "right": cfg.get("rightKey") or cfg["leftKey"]}] if cfg.get("leftKey") else [])
            pairs = [p for p in pairs if p.get("left")]

            if cfg.get("mode") == "position" and tool == "velocity.join":
                lp = f"SELECT *, row_number() OVER () AS __rn FROM ({left})"
                rp = f"SELECT *, row_number() OVER () AS __rn FROM ({right})"
                if anchor == "left":
                    return f"SELECT * EXCLUDE(__rn) FROM ({lp}) l WHERE __rn > (SELECT count(*) FROM ({right}))"
                if anchor == "right":
                    return f"SELECT * EXCLUDE(__rn) FROM ({rp}) r WHERE __rn > (SELECT count(*) FROM ({left}))"
                return f"SELECT l.* EXCLUDE(__rn), r.* EXCLUDE(__rn) FROM ({lp}) l JOIN ({rp}) r ON l.__rn = r.__rn"

            on = " AND ".join(f"l.{q(p['left'])} = r.{q(p['right'])}" for p in pairs) or "TRUE"
            rkeys = ", ".join(q(p["right"]) for p in pairs)
            if tool == "velocity.semijoin":
                verb = "NOT EXISTS" if cfg.get("mode") == "anti" else "EXISTS"
                return f"SELECT l.* FROM ({left}) l WHERE {verb} (SELECT 1 FROM ({right}) r WHERE {on})"
            # Alteryx sorts every Join output by the join fields (documented on
            # help.alteryx.com); without an ORDER BY a hash join's row order is
            # nondeterministic run to run.
            lord = ", ".join(f"l.{q(p['left'])}" for p in pairs)
            rord = ", ".join(f"r.{q(p['right'])}" for p in pairs)
            if anchor == "left":
                return (f"SELECT l.* FROM ({left}) l WHERE NOT EXISTS (SELECT 1 FROM ({right}) r WHERE {on})"
                        + (f" ORDER BY {lord}" if lord else ""))
            if anchor == "right":
                return (f"SELECT r.* FROM ({right}) r WHERE NOT EXISTS (SELECT 1 FROM ({left}) l WHERE {on})"
                        + (f" ORDER BY {rord}" if rord else ""))
            excl = f" EXCLUDE ({rkeys})" if rkeys else ""
            return (f"SELECT l.*, r.*{excl} FROM ({left}) l JOIN ({right}) r ON {on}"
                    + (f" ORDER BY {lord}" if lord else ""))

        if tool in ("velocity.fieldinfo", "velocity.dynamicselect", "velocity.dynamicrename"):
            if self.probe is None:
                raise CompileError(f"{tool.split('.')[-1]} needs the engine (it reads the incoming field list)")
            inp = self.one_input(node_id)
            fields = self.probe(inp)
            names = [f["name"] for f in fields]

            if tool == "velocity.fieldinfo":
                src = self.field_sources(node_id)
                fields = [{**f, "source": src.get(f["name"].lower(), src.get("*", ""))} for f in fields]
                return f'SELECT "Name", "Type", "Size", "Scale", "Source", "Description" FROM ({field_meta_sql(fields)}) m'

            if tool == "velocity.dynamicselect":
                if (cfg.get("mode") or "types") == "formula":
                    expr = vel_to_sql(cfg.get("expression") or "FALSE")
                    keep = self.probe.fetchrow(
                        f'SELECT list("Name" ORDER BY "FieldNumber") FROM ({field_meta_sql(fields)}) m '
                        f"WHERE TRY_CAST(({expr}) AS BOOLEAN)")[0] or []
                else:
                    want = {t.strip().lower() for t in (cfg.get("types") or [])}
                    keep = [f["name"] for f in fields if alteryx_field(f.get("raw") or "")[0].lower() in want]
                if not keep:  # Designer passes no fields; SQL needs one column, so pass none of the rows
                    return 'SELECT NULL AS "(no fields selected)" WHERE FALSE'
                return "SELECT " + ", ".join(q(n) for n in keep) + f" FROM ({inp}) _ds"

            # ---- Dynamic Rename
            mode = cfg.get("mode") or "formula"
            sel = selected_fields(cfg, names)
            new = {n: n for n in names}
            body = inp
            if mode == "formula":
                if sel:
                    vals = ", ".join("('" + n.replace("'", "''") + f"', {k})" for k, n in enumerate(sel))
                    expr = vel_to_sql(cfg.get("expression") or "[_CurrentField_]")
                    got = self.probe.fetchrow(
                        f'SELECT list(CAST(({expr}) AS VARCHAR) ORDER BY _k) FROM (VALUES {vals}) '
                        f't("_CurrentField_", _k)')[0] or []
                    new.update({o: (g if g not in (None, "") else o) for o, g in zip(sel, got)})
            elif mode in ("add", "remove"):
                text = str(cfg.get("text") or "")
                suffix = (cfg.get("affix") or "prefix") == "suffix"
                for n in sel:
                    if mode == "add":
                        new[n] = n + text if suffix else text + n
                    elif text and (n.endswith(text) if suffix else n.startswith(text)):
                        new[n] = n[: len(n) - len(text)] if suffix else n[len(text):]
            elif mode == "firstrow":
                first = self.probe.fetchrow(
                    "SELECT " + (", ".join(f"CAST({q(n)} AS VARCHAR)" for n in names) or "1")
                    + f" FROM ({inp}) _fr LIMIT 1") or [None] * len(names)
                values = dict(zip(names, first))
                nulls = iter(null_first_row_names(len(names), sum(1 for n in sel if values.get(n) is None)))
                for n in sel:
                    new[n] = values[n] if values.get(n) is not None else next(nulls)
                body = (f"SELECT * EXCLUDE (_dr_rn) FROM (SELECT *, row_number() OVER () AS _dr_rn "
                        f"FROM ({inp}) _a) _b WHERE _dr_rn > 1")
            elif mode in ("rightmeta", "rightrows"):
                rins = self.inputs(node_id, "right")
                if not rins:
                    raise CompileError("Dynamic Rename: connect the R input")
                right = self.sql_for(*rins[0])
                if mode == "rightmeta":
                    repl = [m["name"] for m in self.probe(right)]
                    new.update(dict(zip(sel, repl)))
                else:
                    newc = cfg.get("newCol") or ""
                    if (cfg.get("inputMode") or "positional") == "mapped":
                        olds, news = self.probe.fetchrow(
                            f"SELECT list(CAST({q(cfg.get('oldCol') or '')} AS VARCHAR)), "
                            f"list(CAST({q(newc)} AS VARCHAR)) FROM ({right}) _r")
                        mp = dict(zip(olds or [], news or []))
                        new.update({n: mp[n] for n in sel if mp.get(n)})
                    else:
                        repl = self.probe.fetchrow(f"SELECT list(CAST({q(newc)} AS VARCHAR)) FROM ({right}) _r")[0] or []
                        new.update({o: r for o, r in zip(sel, repl) if r})
            return "SELECT " + ", ".join(f"{q(n)} AS {q(new[n])}" for n in names) + f" FROM ({body}) _dn" \
                if names else body

        if tool == "velocity.dynamicreplace":
            inp, rules, fields = self.dynreplace_rules(node_id)
            if anchor == "counts":
                parts = []
                for name, rs in rules:
                    idx = "CASE " + " ".join(f"WHEN {c} THEN {k}" for k, (c, _, _) in enumerate(rs)) + " END"
                    labels = list(dict.fromkeys(lb for _, _, lb in rs))
                    for lb in labels + [None]:
                        ks = [str(k) for k, r in enumerate(rs) if r[2] == lb]
                        cond = f"_i IN ({', '.join(ks)})" if lb is not None else "_i IS NULL"
                        parts.append(f"SELECT {_str_lit(name)} AS \"FieldName\", "
                                     f"{_str_lit(lb) if lb is not None else 'NULL'}::VARCHAR AS \"OutputValue\", "
                                     f"count(*) FILTER (WHERE {cond}) AS \"Count\" FROM (SELECT {idx} AS _i FROM ({inp}) _d)")
                return " UNION ALL ".join(parts) if parts else \
                    'SELECT NULL::VARCHAR AS "FieldName", NULL::VARCHAR AS "OutputValue", 0::BIGINT AS "Count" WHERE FALSE'
            mode = (cfg.get("typeMode") or "autofield").lower()
            reps = []
            for name, rs in rules:
                vals = [v for _, v, _ in rs]
                if mode == "keep":
                    vals = [f"TRY_CAST({v} AS {fields[name]})" for v in vals]
                elif mode == "change":
                    vals = [f"TRY_CAST({v} AS {sqltype(cfg.get('outputType') or 'string')})" for v in vals]
                elif len(rs) > 1:  # Autofield: mixed branch types settle on text
                    vals = [f"CAST({v} AS VARCHAR)" for v in vals]
                case = "CASE " + " ".join(f"WHEN {c} THEN {v}" for (c, _, _), v in zip(rs, vals)) + " ELSE NULL END"
                reps.append(f"{case} AS {q(name)}")
            if (cfg.get("unmatched") or "warn").lower() == "error" and self.probe is not None and rules:
                for name, rs in rules:
                    miss = self.probe.fetchrow(
                        f"SELECT CAST({q(name)} AS VARCHAR) FROM ({inp}) _d WHERE NOT COALESCE("
                        + " OR ".join(f"COALESCE({c}, FALSE)" for c, _, _ in rs) + ", FALSE) LIMIT 1")
                    if miss:
                        v = "[Null]" if miss[0] is None else miss[0]
                        raise CompileError(f'Unmatched value "{v}" in field "{name}".')
            return f"SELECT * REPLACE ({', '.join(reps)}) FROM ({inp})" if reps else f"SELECT * FROM ({inp})"

        if tool == "velocity.detour":
            on = "right" if cfg.get("right") else "left"
            return f"SELECT * FROM ({self.one_input(node_id)})" + ("" if anchor == on else " WHERE FALSE")

        if tool == "velocity.detourend":
            live = [s for a in ("left", "right") for s in self.inputs(node_id, a) if not self.detoured(s[0])]
            if len(live) != 1:
                raise CompileError("The DetourEnd tool must be combined with a Detour tool and can only accept 1 live input.")
            return f"SELECT * FROM ({self.sql_for(*live[0])})"

        if tool in ("velocity.message", "velocity.throttle"):
            inp = self.one_input(node_id)
            if tool == "velocity.message" and cfg.get("type") == "ErrorStop":
                # 'Error - And Stop Passing Records': records after the message are not passed on.
                when = cfg.get("when") or "First"
                if when == "First":
                    return f"SELECT * FROM ({inp}) WHERE FALSE"
                if when == "Filter":
                    flt = vel_to_sql(cfg.get("filter") or "FALSE")
                    return (f"SELECT * EXCLUDE (_m_rn, _m_hit) FROM (SELECT *, bool_or(COALESCE({flt}, FALSE)) OVER "
                            f"(ORDER BY _m_rn ROWS UNBOUNDED PRECEDING) AS _m_hit FROM (SELECT *, row_number() OVER () "
                            f"AS _m_rn FROM ({inp}) _a) _b) _c WHERE NOT _m_hit")
            # ponytail: Throttle passes records straight through. AMP itself refuses the tool
            # ("AMP does not support the Throttle tool"); a rate limit belongs on Download.
            return f"SELECT * FROM ({inp})"

        if tool in ("velocity.test", "velocity.expectequal"):
            # No output anchor in Designer; the run reports this tool's messages.
            ins = self.inputs(node_id, "actual" if tool == "velocity.expectequal" else "input")
            return f"SELECT * FROM ({self.sql_for(*ins[0])})" if ins else 'SELECT NULL AS "_" WHERE FALSE'

        if tool == "velocity.blobconvert":
            inp = self.one_input(node_id)
            fld = cfg.get("field") or ""
            if not fld:
                raise CompileError("Blob Convert: choose the field to convert")
            mode = (cfg.get("mode") or "base64").lower()
            cp = str(cfg.get("codePage") or "65001").upper()
            enc = "'utf-16-le'" if cp.startswith("UTF16") or cp in ("1200",) else "'utf8'"
            c = q(fld)
            if cfg.get("toBlob"):
                expr = {"base64": f"from_base64({c})", "hex": f"unhex({c})",
                        "text": f"ayx_encode({c}, {enc})"}.get(mode)
            else:
                expr = {"base64": f"to_base64({c})", "hex": f"upper(hex({c}))", "md5": f"md5({c})",
                        "sha256": f"sha256({c})", "text": f"ayx_decode({c}, {enc})",
                        "reportsnippet": c}.get(mode)
            if expr is None:
                raise CompileError(f'Unknown mode "{cfg.get("mode")}"')
            return f"SELECT * REPLACE ({expr} AS {c}) FROM ({inp})"

        if tool == "velocity.base64":
            fld = cfg.get("field") or ""
            if not fld:
                raise CompileError("Base64 Encoder: choose the text field")
            return f'SELECT *, ayx_base64_macro(CAST({q(fld)} AS VARCHAR)) AS "Base64_encoded" FROM ({self.one_input(node_id)})'

        if tool in SPATIAL_TOOLS:
            return self._spatial(node_id, anchor, tool, cfg)

        if tool == "velocity.blobinput":
            files = BLOB_FILES(str(cfg.get("source") or ""))
            if not files:
                orig = cfg.get("sourcePath")
                raise CompileError("Blob Input has no files. Upload the files (as a file bundle) and pick it"
                                   + (f" — the workflow read {orig}" if orig else "") + ".")
            by_name = {n.lower(): p for n, p in files}

            def pick(v):
                v = str(v or "")
                return by_name.get(v.lower()) or by_name.get(re.split(r"[\\/]", v)[-1].lower())
            if cfg.get("fromField") or self.inputs(node_id, "input"):
                # ponytail: the field holds the whole file name (Designer's "Path" mode); Prefix/Suffix not yet
                inp = self.one_input(node_id)
                fld = q(cfg.get("field") or "FileName")
                vals = (self.probe.fetchrow(f"SELECT list(DISTINCT CAST({fld} AS VARCHAR)) FROM ({inp}) _v")[0]
                        if self.probe else []) or []
                pairs = [(v, pick(v)) for v in vals if pick(v)]
                if not pairs:
                    return f'SELECT *, NULL::BLOB AS "Blob" FROM ({inp}) _i'
                lut = ", ".join(f"({_str_lit(v)}, {_str_lit(p)})" for v, p in pairs)
                blobs = f"SELECT m._v, b.content FROM (VALUES {lut}) m(_v, _p) JOIN read_blob([{', '.join(_str_lit(p) for _, p in pairs)}]) b ON b.filename = m._p"
                return (f"SELECT i.* EXCLUDE (_rn), x.content AS \"Blob\" FROM "
                        f"(SELECT *, row_number() OVER () AS _rn FROM ({inp}) _a) i "
                        f"LEFT JOIN ({blobs}) x ON x._v = CAST(i.{fld} AS VARCHAR) ORDER BY i._rn")
            want = str(cfg.get("file") or "").strip()
            chosen = [(n, p) for n, p in files if not want or pick(want) == p]
            if not chosen:
                raise CompileError(f"Cannot access file: {want}")
            lut = ", ".join(f"({k}, {_str_lit(n)}, {_str_lit(p)})" for k, (n, p) in enumerate(chosen))
            return (f"SELECT b.content AS \"Blob\" FROM (VALUES {lut}) m(_k, \"FileName\", _p) "
                    f"JOIN read_blob([{', '.join(_str_lit(p) for _, p in chosen)}]) b ON b.filename = m._p ORDER BY m._k")

        if tool == "velocity.datetimenow":
            # The stock Date Time Now macro: DateTimeNow() through the DateTime tool -> text.
            fmt = _rx_lit(alteryx_fmt(cfg.get("format") or "yyyy-MM-dd"))
            return f"SELECT strftime(CAST(now() AS TIMESTAMP), '{fmt}') AS \"DateTimeNow\""

        if tool == "velocity.appendfields":
            t = self.sql_for(*self.inputs(node_id, "target")[0])
            s = self.sql_for(*self.inputs(node_id, "source")[0])
            return f"SELECT * FROM ({t}) t CROSS JOIN ({s}) s"

        if tool == "velocity.findreplace":
            # Alteryx Find Replace: F input looked up against R. ONE match per F
            # row: the LONGEST find value, and among equal values the LAST R row —
            # the SM consignee mapping lists 'DE DOT ARCHITECTS ...' twice and
            # Alteryx's output carries the second one's customer. Matching is
            # literal (contains/starts_with, no LIKE wildcards).
            #
            # Shape: candidates are gathered by hash joins wherever the mode allows
            # — an exact-equality pass (the whole field IS a find value, always the
            # longest possible match) and, for whole-word 'any part', a token pass
            # (split the field on non-word characters and join the tokens) — and
            # only the F rows still unmatched go through a per-row substring scan
            # against the find values a hash join cannot serve. An AWB table of a
            # million numbers therefore joins in seconds instead of scanning
            # 2.3M x 1M pairs.
            inp = self.sql_for(*self.inputs(node_id, "input")[0])
            lk = self.sql_for(*self.inputs(node_id, "lookup")[0])
            fld = q(cfg.get("field"))
            fval = q(cfg.get("findValue") or cfg.get("field"))
            ci = bool(cfg.get("caseInsensitive", True))
            ww = bool(cfg.get("wholeWord"))
            mm = cfg.get("matchMode", "entire")
            if mm == "any":          # older imports wrote Alteryx's FindAny as "any"
                mm = "anypart"
            mode = cfg.get("mode", "append")

            fcols: list[str] = []
            rcols: list[str] = []
            ftypes: dict[str, str] = {}
            rtypes: dict[str, str] = {}
            if self.probe is not None:
                try:
                    fm = self.probe(inp)
                    rm = self.probe(lk)
                    fcols = [m["name"] for m in fm]
                    rcols = [m["name"] for m in rm]
                    ftypes = {m["name"].lower(): str(m.get("type") or "") for m in fm}
                    rtypes = {m["name"].lower(): str(m.get("type") or "") for m in rm}
                except Exception:  # noqa: BLE001
                    fcols, rcols = [], []

            def as_text(expr: str, typ: str) -> str:
                # Alteryx renders a whole-number Double as '1003013', never
                # '1003013.0' — an AWB stored as a number in one month's Excel and
                # as text in another must still find the same mapping row.
                if typ in ("float", "double", "decimal"):
                    return (f"CASE WHEN {expr} IS NULL THEN NULL "
                            f"WHEN {expr} = trunc({expr}) AND abs({expr}) < 1e15 "
                            f"THEN CAST(CAST({expr} AS BIGINT) AS VARCHAR) "
                            f"ELSE CAST({expr} AS VARCHAR) END")
                return f"CAST({expr} AS VARCHAR)"

            fstr = as_text(f"f.{fld}", ftypes.get((cfg.get("field") or "").lower(), ""))
            rstr = as_text(f"r.{fval}", rtypes.get((cfg.get("findValue") or cfg.get("field") or "").lower(), ""))
            fold = (lambda x: f"lower({x})") if ci else (lambda x: x)

            def rx_escape(expr: str) -> str:
                esc = expr
                for ch in "\\.^$*+?()[]{}|":
                    if ch == "\\":
                        esc = f"replace({esc}, '\\', '\\\\')"
                    else:
                        esc = f"replace({esc}, '{ch}', '\\{ch}')"
                return esc

            NW = "[^A-Za-z0-9_]"
            # The match depends only on the field TEXT, so it is resolved once per
            # DISTINCT value (__v) and joined back by that value. Nothing here
            # relies on a row number surviving two evaluations of a CTE — DuckDB
            # may inline a CTE per reference and renumber it — and the consignee
            # lookup resolves ~50k texts instead of 446k rows.
            r_all = (f"SELECT *, row_number() OVER () AS __ord, {rstr} AS __fv, {fold(rstr)} AS __fk "
                     f"FROM ({lk}) r WHERE {rstr} IS NOT NULL AND {rstr} <> ''")
            f_all = f"SELECT *, row_number() OVER () AS __fr_rn, {fold(fstr)} AS __ff FROM ({inp}) f"
            v_all = "SELECT DISTINCT __ff FROM __f WHERE __ff IS NOT NULL"
            exact = "SELECT v.__ff, r.* FROM __v v JOIN __r r ON r.__fk = v.__ff"
            cands = [exact]
            unmatched = "SELECT v.__ff FROM __v v WHERE NOT EXISTS (SELECT 1 FROM __r r WHERE r.__fk = v.__ff)"
            if mm == "anypart":
                if ww:
                    simple = "regexp_matches(r.__fk, '^[A-Za-z0-9_]+$')"
                    cands.append(
                        "SELECT t.__ff, r.* FROM (SELECT v.__ff, "
                        f"unnest(regexp_split_to_array(v.__ff, '{NW}+')) AS w "
                        f"FROM ({unmatched}) v) t JOIN __r r ON r.__fk = t.w AND {simple}")
                    cands.append(
                        f"SELECT v.__ff, r.* FROM ({unmatched}) v, __r r WHERE NOT {simple} AND "
                        f"regexp_matches(v.__ff, '(^|{NW})' || {rx_escape('r.__fk')} || '($|{NW})')")
                else:
                    cands.append(f"SELECT v.__ff, r.* FROM ({unmatched}) v, __r r "
                                 f"WHERE contains(v.__ff, r.__fk)")
            elif mm == "beginning":
                if ww:
                    cands.append(
                        f"SELECT v.__ff, r.* FROM ({unmatched}) v, __r r WHERE "
                        f"regexp_matches(v.__ff, '^' || {rx_escape('r.__fk')} || '($|{NW})')")
                else:
                    cands.append(f"SELECT v.__ff, r.* FROM ({unmatched}) v, __r r "
                                 f"WHERE starts_with(v.__ff, r.__fk)")
            best = (f"SELECT * FROM ({' UNION ALL '.join(cands)}) c "
                    f"QUALIFY row_number() OVER (PARTITION BY c.__ff "
                    f"ORDER BY length(c.__fv) DESC, c.__ord DESC) = 1")
            # __r MATERIALIZED: read once, so __ord (the last-wins tie-break) is
            # the lookup's real row order in every pass.
            # __f MATERIALIZED too: it is referenced twice (__v and the final join)
            # and DuckDB inlines a plain CTE per reference — three chained lookups
            # then re-ran an 80-second upstream pipeline 2^3 times.
            base = (f"WITH __r AS MATERIALIZED ({r_all}), __f AS MATERIALIZED ({f_all}), "
                    f"__v AS ({v_all}), __m AS ({best})")
            frm = "FROM __f f LEFT JOIN __m m ON m.__ff = f.__ff"
            tail = "ORDER BY f.__fr_rn"
            # Two Find Replace tools in one chain nest these CTEs inside each
            # other, and DuckDB rejects a duplicate alias — so the names carry the
            # node id. Column names (__ff, __fv, __ord ...) are scoped per SELECT.
            import re as _re
            _tag = _re.sub(r"\W", "_", str(node_id))
            for _n in ("__r", "__f", "__v", "__m"):
                _pat = r"\b" + _n + r"\b"
                base = _re.sub(_pat, f"{_n}_{_tag}", base)
                frm = _re.sub(_pat, f"{_n}_{_tag}", frm)

            if mode == "replace":
                rep = q(cfg.get("replaceField") or cfg.get("findValue"))
                repv = f"CAST(m.{rep} AS VARCHAR)"
                mfld = f"CAST(f.{fld} AS VARCHAR)"
                if mm == "entire":
                    val = f"CASE WHEN m.__fv IS NOT NULL THEN {repv} ELSE {mfld} END"
                elif mm == "beginning":
                    val = (f"CASE WHEN m.__fv IS NOT NULL THEN {repv} || "
                           f"substr({mfld}, length(m.__fv) + 1) ELSE {mfld} END")
                else:  # anypart
                    multi = bool(cfg.get("multiFound"))
                    if ww:
                        pat = (("'(?i)' || " if ci else "")
                               + f"'(^|{NW})' || {rx_escape('m.__fv')} || '($|{NW})'")
                        flags = "'g'" if multi else "''"
                        val = (f"CASE WHEN m.__fv IS NOT NULL THEN "
                               f"regexp_replace({mfld}, {pat}, '\\1' || {repv} || '\\2', {flags}) "
                               f"ELSE {mfld} END")
                    elif multi:
                        if ci:
                            val = (f"CASE WHEN m.__fv IS NOT NULL THEN "
                                   f"regexp_replace({mfld}, '(?i)' || {rx_escape('m.__fv')}, {repv}, 'g') "
                                   f"ELSE {mfld} END")
                        else:
                            val = (f"CASE WHEN m.__fv IS NOT NULL THEN "
                                   f"replace({mfld}, m.__fv, {repv}) ELSE {mfld} END")
                    else:  # first occurrence only
                        pos = (f"strpos(lower({mfld}), lower(m.__fv))" if ci
                               else f"strpos({mfld}, m.__fv)")
                        val = (f"CASE WHEN m.__fv IS NOT NULL AND {pos} > 0 THEN "
                               f"substr({mfld}, 1, {pos} - 1) || {repv} || "
                               f"substr({mfld}, {pos} + length(m.__fv)) ELSE {mfld} END")
                return f"{base} SELECT f.* EXCLUDE (__fr_rn, __ff) REPLACE ({val} AS {fld}) {frm} {tail}"

            # append mode: chosen R fields (or all but the find column), collision-safe
            want_raw = cfg.get("appendFields") or []
            if isinstance(want_raw, str):
                want_raw = [x.strip() for x in want_raw.split(",")]
            want = [c for c in want_raw if c]
            if not want:
                fv_name = (cfg.get("findValue") or cfg.get("field") or "").lower()
                want = [c for c in rcols if c.lower() != fv_name] if rcols else []
            if not want:
                raise CompileError("Find Replace: pick at least one lookup column to append.")
            taken = {c.lower() for c in fcols}
            sels = []
            for c in want:
                name = c
                if name.lower() in taken:
                    name = f"{c}_r"
                    k2 = 2
                    while name.lower() in taken:
                        name = f"{c}_r{k2}"
                        k2 += 1
                taken.add(name.lower())
                sels.append(f"m.{q(c)} AS {q(name)}")
            return f"{base} SELECT f.* EXCLUDE (__fr_rn, __ff), {', '.join(sels)} {frm} {tail}"

        if tool == "velocity.joinmulti":
            # Alteryx Join Multiple: FULL OUTER by default ("only output records that
            # join from all inputs" = inner), join by fields or by record position,
            # duplicate non-key columns auto-renamed with an input suffix.
            srcs = self.inputs(node_id, "input")
            if not srcs:
                raise CompileError("Join Multiple needs at least 1 input.")
            if len(srcs) == 1:
                # Alteryx accepts a single connection: the output is that input,
                # sorted by the join fields (the Degrowth workflow wires exactly
                # this — Join Multiple 155 with one feed). The tool's SelectFields
                # still apply, so a lone-input join renames/deselects and exposes
                # the Input_#1_<field> aliases exactly like a multi-input one.
                one = self.sql_for(*srcs[0])
                kbi1 = cfg.get("keysByInput") or [cfg.get("keys") or []]
                keys1 = [k for k in (kbi1[0] if kbi1 else []) if k]
                sel = self._joinmulti_select(
                    [one], [keys1] if keys1 else [], 1,
                    cfg.get('renames'), set(cfg.get('drops') or []))
                okeys = ", ".join(q(k) for k in keys1)
                return f"SELECT {sel} FROM ({one}) j0" + (f" ORDER BY {okeys}" if okeys else "")
            inner = bool(cfg.get("innerOnly"))
            jkind = "JOIN" if inner else "FULL OUTER JOIN"
            sqls = [self.sql_for(sid, sa) for sid, sa in srcs]

            if (cfg.get("mode") or "fields").lower() == "position":
                parts = [f"(SELECT *, row_number() OVER () AS __rn FROM ({s}))" for s in sqls]
                frm = f"{parts[0]} j0"
                for i in range(1, len(parts)):
                    prev = " , ".join(f"j{k}.__rn" for k in range(i))
                    on = f"j{i}.__rn = COALESCE({prev})" if i > 1 else f"j{i}.__rn = j0.__rn"
                    frm += f" {jkind} {parts[i]} j{i} ON {on}"
                sel = self._joinmulti_select(sqls, [], len(srcs),
                                             cfg.get('renames'), set(cfg.get('drops') or []))
                rord = "COALESCE(" + ", ".join(f"j{i}.__rn" for i in range(len(parts))) + ")"
                return f"SELECT {sel} FROM {frm} ORDER BY {rord}"

            # Alteryx joins each input by ITS OWN field list, matched positionally
            # across inputs (#1 on 'Input_#1_Cust ID', #2 on 'Cust ID', ...).
            kbi = cfg.get("keysByInput") or []
            keys = [k for k in (cfg.get("keys") or []) if k]
            if not kbi and keys:
                kbi = [keys] * len(sqls)
            if not kbi:
                raise CompileError("Join Multiple: pick at least one key column (or use record-position mode).")
            # pad with the first input's keys when the config lists fewer inputs
            while len(kbi) < len(sqls):
                kbi.append(kbi[0])
            npos = min(len(k) for k in kbi if k) if any(kbi) else 0
            if npos == 0:
                raise CompileError("Join Multiple: pick at least one key column (or use record-position mode).")
            frm = f"({sqls[0]}) j0"
            for i in range(1, len(sqls)):
                conds = []
                for p in range(npos):
                    prev = ", ".join(f"j{x}.{q(kbi[x][p])}" for x in range(i))
                    lhs = f"COALESCE({prev})" if i > 1 else f"j0.{q(kbi[0][p])}"
                    conds.append(f"j{i}.{q(kbi[i][p])} = {lhs}")
                frm += f" {jkind} ({sqls[i]}) j{i} ON {' AND '.join(conds)}"
            sel = self._joinmulti_select(sqls, kbi, len(srcs),
                                         cfg.get('renames'), set(cfg.get('drops') or []))
            # Alteryx sorts Join Multiple output by the join fields; order by the
            # COALESCE'd key so full-outer rows from any input sort together.
            oexprs = ", ".join(
                "COALESCE(" + ", ".join(f"j{x}.{q(kbi[x][p])}" for x in range(len(sqls))) + ")"
                for p in range(npos))
            return f"SELECT {sel} FROM {frm} ORDER BY {oexprs}"

        if tool == "velocity.makegroup":
            # Connected components are a GLOBAL graph op that does not fit streaming SQL:
            # the transitive-closure approach is O(N^2) on dense graphs (order/material data
            # forms giant components and hangs). The backend pre-computes components with
            # union-find (near-linear) and materializes the result as a temp view; we just
            # read it here. See register_makegroups() in main.py.
            out, _ = mg_names(node_id)
            return f'SELECT * FROM "{out}"'

        if tool == "velocity.fuzzy":
            srcs = self.inputs(node_id, "input")
            inp = self.sql_for(*srcs[0])
            fld = q(cfg.get("field"))
            thr = float(cfg.get("threshold", 80) or 80) / 100.0
            af = f"lower(CAST(a.{fld} AS VARCHAR))"
            bf = f"lower(CAST(b.{fld} AS VARCHAR))"
            if cfg.get("mode") == "merge" and len(srcs) >= 2:
                a = self.sql_for(*srcs[0])
                b = self.sql_for(*srcs[1])
                block = f"left({af},1) = left({bf},1)"
                sim = f"jaro_winkler_similarity({af}, {bf}) >= {thr}"
                if anchor == "unmatched":
                    return f"SELECT a.* FROM ({a}) a WHERE NOT EXISTS (SELECT 1 FROM ({b}) b WHERE {block} AND {sim})"
                return f"SELECT DISTINCT a.* FROM ({a}) a JOIN ({b}) b ON {block} AND {sim}"
            # self-join with first-char blocking, jaro-winkler similarity
            base = f"SELECT *, row_number() OVER () AS __rid FROM ({inp})"
            if anchor == "unmatched":
                return (f"WITH t AS ({base}) SELECT * EXCLUDE(__rid) FROM t a WHERE NOT EXISTS "
                        f"(SELECT 1 FROM t b WHERE a.__rid <> b.__rid AND lower(left(CAST(a.{fld} AS VARCHAR),1))=lower(left(CAST(b.{fld} AS VARCHAR),1)) "
                        f"AND jaro_winkler_similarity(lower(CAST(a.{fld} AS VARCHAR)), lower(CAST(b.{fld} AS VARCHAR))) >= {thr})")
            return (f"WITH t AS ({base}) SELECT DISTINCT a.* EXCLUDE(__rid) FROM t a JOIN t b "
                    f"ON a.__rid < b.__rid AND lower(left(CAST(a.{fld} AS VARCHAR),1))=lower(left(CAST(b.{fld} AS VARCHAR),1)) "
                    f"AND jaro_winkler_similarity(lower(CAST(a.{fld} AS VARCHAR)), lower(CAST(b.{fld} AS VARCHAR))) >= {thr}")

        if tool == "velocity.rank":
            inp = self.one_input(node_id)
            col = q(cfg.get("column"))
            d = "DESC" if cfg.get("dir", "desc") == "desc" else "ASC"
            fn = {"dense": "dense_rank", "standard": "rank", "rownumber": "row_number"}.get(cfg.get("method", "dense"), "dense_rank")
            alias = q(cfg.get("as", "Rank"))
            return f"SELECT *, {fn}() OVER (ORDER BY {col} {d}) AS {alias} FROM ({inp})"

        if tool == "velocity.grouprank":
            inp = self.one_input(node_id)
            part = ", ".join(q(g) for g in (cfg.get("groupBy") or []))
            order = q(cfg.get("order"))
            d = "DESC" if cfg.get("dir", "desc") == "desc" else "ASC"
            alias = q(cfg.get("as", "Rank"))
            over = (f"PARTITION BY {part} " if part else "") + f"ORDER BY {order} {d}"
            return f"SELECT *, dense_rank() OVER ({over}) AS {alias} FROM ({inp})"

        if tool == "velocity.tile":
            inp = self.one_input(node_id)
            n = int(cfg.get("tiles", 4) or 4)
            col = q(cfg.get("column"))
            method = cfg.get("method", "equalrecords")
            grp = cfg.get("groupBy") or []
            part = f"PARTITION BY {', '.join(q(g) for g in grp)} " if grp else ""
            if method == "uniquevalue":
                tile = f"dense_rank() OVER ({part}ORDER BY {col})"
            elif method == "smarttile":
                nc = numx(cfg.get("column"))
                pw = f"PARTITION BY {', '.join(q(g) for g in grp)}" if grp else ""
                z = f"(({nc}) - avg({nc}) OVER ({pw})) / nullif(stddev_samp({nc}) OVER ({pw}), 0)"
                tile = (f"CASE WHEN {z} < -1.5 THEN -2 WHEN {z} < -0.5 THEN -1 "
                        f"WHEN {z} <= 0.5 THEN 0 WHEN {z} <= 1.5 THEN 1 ELSE 2 END")
            elif method == "manual":
                cuts = [x.strip() for x in str(cfg.get("cutoffs", "")).split(",") if x.strip()]
                whens = " ".join(f"WHEN {numx(cfg.get('column'))} <= {c} THEN {i + 1}" for i, c in enumerate(cuts))
                tile = f"CASE {whens} ELSE {len(cuts) + 1} END" if cuts else "1"
            elif method == "equalsum":
                # approximate equal-sum: ntile over cumulative sum ordering
                tile = f"ntile({n}) OVER ({part}ORDER BY {col})"
            else:  # equalrecords
                tile = f"ntile({n}) OVER ({part}ORDER BY {col})"
            base = f"SELECT *, {tile} AS \"Tile_Num\", row_number() OVER () AS __rn FROM ({inp})"
            # sequence number resets within each (group, tile) so it's correct when grouped
            seqpart = ", ".join(q(g) for g in grp)
            seqpart = (seqpart + ', ' if seqpart else '') + '"Tile_Num"'
            return (f'SELECT * EXCLUDE(__rn), row_number() OVER (PARTITION BY {seqpart} ORDER BY __rn) '
                    f'AS "Tile_SequenceNum" FROM ({base})')

        if tool == "velocity.binning":
            inp = self.one_input(node_id)
            cols = cfg.get("columns") or []
            n = int(cfg.get("bins", 5) or 5)
            if not cols:
                return f"SELECT * FROM ({inp})"
            extra = ", ".join(f"ntile({n}) OVER (ORDER BY {q(c)}) AS {q(c + '_Tile')}" for c in cols)
            return f"SELECT *, {extra} FROM ({inp})"

        if tool == "velocity.runningtotal":
            inp = self.one_input(node_id)
            cols = cfg.get("columns") or ([cfg["column"]] if cfg.get("column") else [])
            grp = cfg.get("groupBy") or []
            part = f"PARTITION BY {', '.join(q(g) for g in grp)} " if grp else ""
            adds = ", ".join(
                f'sum({numx(c)}) OVER ({part}ORDER BY __rn ROWS UNBOUNDED PRECEDING) AS {q("RunTot_" + str(c))}'
                for c in cols
            ) or "NULL AS __x"
            return f"SELECT * EXCLUDE(__rn), {adds} FROM (SELECT *, row_number() OVER () AS __rn FROM ({inp}))"

        if tool == "velocity.cumstats":
            inp = self.one_input(node_id)
            c = cfg.get("column")
            grp = cfg.get("groupBy") or []
            part = f"PARTITION BY {', '.join(q(g) for g in grp)} " if grp else ""
            win = f"{part}ORDER BY __rn ROWS UNBOUNDED PRECEDING"
            return (
                f'SELECT * EXCLUDE(__rn), '
                f'avg({numx(c)}) OVER ({win}) AS "CumAvg", '
                f'min({numx(c)}) OVER ({win}) AS "CumMin", '
                f'max({numx(c)}) OVER ({win}) AS "CumMax", '
                f'stddev_samp({numx(c)}) OVER ({win}) AS "CumStd" '
                f"FROM (SELECT *, row_number() OVER () AS __rn FROM ({inp}))"
            )

        if tool == "velocity.weightedavg":
            inp = self.one_input(node_id)
            v = numx(cfg.get("value"))
            w = numx(cfg.get("weight"))
            grp = cfg.get("groupBy") or []
            wexpr = f'sum({v} * {w}) / nullif(sum({w}), 0) AS "WeightedAvg"'
            if grp:
                gcols = ", ".join(q(g) for g in grp)
                return f'SELECT {gcols}, {wexpr} FROM ({inp}) GROUP BY {gcols}'
            return f'SELECT {wexpr} FROM ({inp})'

        if tool == "velocity.window":
            inp = self.one_input(node_id)
            part = cfg.get("partition") or []
            order = cfg.get("order")
            pc = f"PARTITION BY {', '.join(q(p) for p in part)} " if part else ""
            oc = f"ORDER BY {q(order)}" if order else ""
            fn = cfg.get("fn", "row_number")
            fnsql = {
                "rank": "rank()", "dense_rank": "dense_rank()", "row_number": "row_number()",
                "lag": f"lag({q(order)})", "lead": f"lead({q(order)})",
                "rolling_avg": f"avg({q(order)}) OVER ({pc}{oc} ROWS 2 PRECEDING)",
            }.get(fn, "row_number()")
            if fn == "rolling_avg":
                return f'SELECT *, {fnsql} AS "Window" FROM ({inp})'
            return f'SELECT *, {fnsql} OVER ({pc}{oc}) AS "Window" FROM ({inp})'

        if tool == "velocity.multifield":
            inp = self.one_input(node_id)
            cols = cfg.get("columns") or []
            if not cols:
                return f"SELECT * FROM ({inp})"
            base = vel_to_sql(cfg.get("expression", "_"))
            reps = ", ".join(f'({base.replace(chr(34) + "_" + chr(34), q(c))}) AS {q(c)}' for c in cols)
            return f"SELECT * REPLACE ({reps}) FROM ({inp})"

        if tool == "velocity.selectrecords":
            inp = self.one_input(node_id)
            spec = str(cfg.get("ranges", "")).strip()
            conds = []

            def _int(x: str):
                try:
                    return int(str(x).strip())
                except (TypeError, ValueError):
                    return None

            for part in [p.strip() for p in spec.split(",") if p.strip()]:
                if part.endswith("+"):
                    a = _int(part[:-1])
                    if a is not None:
                        conds.append(f"__rn >= {a}")
                elif "-" in part.strip("-"):  # a genuine a-b range, not a trailing/leading dash
                    lo, hi = (part.split("-", 1) + [""])[:2]
                    a, b = _int(lo), _int(hi)
                    if a is not None and b is not None:
                        conds.append(f"__rn BETWEEN {a} AND {b}")
                    elif a is not None:
                        conds.append(f"__rn >= {a}")
                else:
                    a = _int(part)
                    if a is not None:
                        conds.append(f"__rn = {a}")
            where = " OR ".join(conds) or "FALSE"
            return f"SELECT * EXCLUDE(__rn) FROM (SELECT *, row_number() OVER () AS __rn FROM ({inp})) WHERE {where}"

        if tool == "velocity.crosstab":
            inp = self.one_input(node_id)
            group = cfg.get("group") or []
            header = q(cfg.get("header"))
            value = q(cfg.get("value"))
            agg = cfg.get("agg", "sum")
            gb = f" GROUP BY {', '.join(q(g) for g in group)}" if group else ""
            return f"PIVOT ({inp}) ON {header} USING {agg}({value}){gb}"

        if tool == "velocity.transpose":
            inp = self.one_input(node_id)
            keys = cfg.get("keys") or []
            data = cfg.get("data") or []
            if not data:
                return f"SELECT * FROM ({inp})"
            datacols = ", ".join(q(d) for d in data)
            keysel = (", ".join(q(k) for k in keys) + ", ") if keys else ""
            proj = ", ".join(q(x) for x in [*keys, *data])
            return f'SELECT {keysel}"Name", "Value" FROM (SELECT {proj} FROM ({inp})) UNPIVOT ("Value" FOR "Name" IN ({datacols}))'

        if tool == "velocity.arrange":
            # Alteryx Arrange: each record becomes one output row PER row of the
            # output-fields grid. Any number of value column sets align by index;
            # the description column carries the authored row label. Order kept.
            inp = self.one_input(node_id)
            keys = [k for k in (cfg.get("keys") or []) if k]
            sets, heads = [], []
            for n in range(1, 21):
                key = "fields" if n == 1 else f"fields{n}"
                alt = cfg.get("data") if n == 1 else None
                # Entries are POSITIONAL: Alteryx writes [none] ('') when a grid
                # row has no field for this column, so blanks must stay in place
                # as NULL cells — filtering them out shifted every later field up
                # a row (the Overdue ageing bucket landed on the Outstanding row).
                cols = list(cfg.get(key) or alt or [])
                if not any(cols):
                    if n == 1:
                        continue
                    break
                sets.append(cols)
                hkey = "header" if n == 1 else f"header{n}"
                heads.append((cfg.get(hkey) or (f"Value{n}" if n > 1 else "Value")).strip()
                             or f"Value{n}")
            if not sets:
                return f"SELECT * FROM ({inp})"
            desc_mode = (cfg.get("descMode") or "fieldnames").lower()
            desc_hdr = (cfg.get("descHeader") or "Description").strip() or "Description"
            labels = cfg.get("labels") or []
            nrows = max(len(c) for c in sets)
            branches = []
            for i in range(nrows):
                cells = [f"t.{q(k)}" for k in keys]
                if desc_mode != "none":
                    if desc_mode == "labels" and i < len(labels):
                        label = labels[i]
                    else:
                        label = next((c[i] for c in sets if i < len(c) and c[i]), "")
                    cells.append(f"'{_sql_lit(label)}' AS {q(desc_hdr)}")
                for cols, hdr in zip(sets, heads):
                    v = (f"CAST(t.{q(cols[i])} AS VARCHAR)"
                         if i < len(cols) and cols[i] else "NULL")
                    cells.append(f"{v} AS {q(hdr)}")
                branches.append(f"SELECT t.__rn, {i} AS __seq, {', '.join(cells)} FROM __arr t")
            union = " UNION ALL ".join(branches)
            return (f"WITH __arr AS (SELECT *, row_number() OVER () AS __rn FROM ({inp})) "
                    f"SELECT * EXCLUDE (__rn, __seq) FROM ({union}) ORDER BY __rn, __seq")

        if tool == "velocity.createsamples":
            inp = self.one_input(node_id)
            est = float(cfg.get("estimation", 60) or 60)
            val = float(cfg.get("validation", 20) or 20)
            base = f"SELECT *, (abs(hash(__rn)) % 100) AS __b FROM (SELECT *, row_number() OVER () AS __rn FROM ({inp}))"
            if anchor == "validation":
                where = f"__b >= {est} AND __b < {est + val}"
            elif anchor == "holdout":
                where = f"__b >= {est + val}"
            else:
                where = f"__b < {est}"
            return f"SELECT * EXCLUDE(__rn, __b) FROM ({base}) WHERE {where}"

        if tool == "velocity.autofield":
            # Alteryx Auto Field: scan every value and assign the smallest type that
            # fits. Values with leading zeros stay STRING (the documented Alteryx
            # rule — '007' is an identifier, not the number 7). Needs a live data
            # scan, so it uses probe.fetchrow; without a probe it passes through.
            inp = self.one_input(node_id)
            fetch = getattr(self.probe, "fetchrow", None) if self.probe else None
            if fetch is None:
                return f"SELECT * FROM ({inp})"
            try:
                meta = self.probe(inp)
            except Exception:  # noqa: BLE001
                return f"SELECT * FROM ({inp})"
            want = [c for c in (cfg.get("columns") or []) if c]
            cands = [m["name"] for m in meta if m.get("type") == "string"
                     and (not want or m["name"] in want)]
            if not cands:
                return f"SELECT * FROM ({inp})"
            aggs = []
            for c in cands:
                s = f"trim(CAST({q(c)} AS VARCHAR))"
                nb = f"({q(c)} IS NOT NULL AND {s} != '')"
                aggs += [
                    f"count(*) FILTER (WHERE {nb})",                                    # non-blank
                    f"count(*) FILTER (WHERE {nb} AND TRY_CAST({s} AS BIGINT) IS NULL)",   # int misses
                    f"count(*) FILTER (WHERE {nb} AND TRY_CAST({s} AS DOUBLE) IS NULL)",   # num misses
                    f"count(*) FILTER (WHERE {nb} AND TRY_CAST({s} AS DATE) IS NULL)",     # date misses
                    f"count(*) FILTER (WHERE {nb} AND regexp_matches({s}, '^-?0[0-9]'))",  # leading zeros
                ]
            try:
                row = fetch(f"SELECT {', '.join(aggs)} FROM ({inp}) _af")
            except Exception:  # noqa: BLE001
                return f"SELECT * FROM ({inp})"
            reps = []
            for i, c in enumerate(cands):
                nonblank, int_bad, num_bad, date_bad, lead0 = row[i * 5:i * 5 + 5]
                if not nonblank:
                    continue  # all blank -> leave as string
                s = f"nullif(trim(CAST({q(c)} AS VARCHAR)), '')"
                if int_bad == 0 and lead0 == 0:
                    reps.append(f"TRY_CAST({s} AS BIGINT) AS {q(c)}")
                elif num_bad == 0 and lead0 == 0:
                    reps.append(f"TRY_CAST({s} AS DOUBLE) AS {q(c)}")
                elif date_bad == 0:
                    reps.append(f"TRY_CAST({s} AS DATE) AS {q(c)}")
            if not reps:
                return f"SELECT * FROM ({inp})"
            return f"SELECT * REPLACE ({', '.join(reps)}) FROM ({inp})"

        if tool == "velocity.blockuntildone":
            # Alteryx Block Until Done: holds records until upstream completes, then
            # releases outputs 1 -> 2 -> 3. Velocity's engine is pull-based (each
            # anchor compiles the full upstream on demand), so ordering is inherent;
            # every anchor is a passthrough.
            return f"SELECT * FROM ({self.one_input(node_id)})"

        if tool == "velocity.imputation":
            inp = self.one_input(node_id)
            cols = cfg.get("columns") or []
            if not cols:
                return f"SELECT * FROM ({inp})"
            strat = cfg.get("strategy", "mean")
            reps = []
            for c in cols:
                qc = q(c)
                if strat == "zero":
                    fill = "0"
                elif strat == "constant":
                    fill = "'" + str(cfg.get("constant", "")).replace("'", "''") + "'"
                elif strat == "median":
                    fill = f"(SELECT median({numx(c)}) FROM t)"
                elif strat == "mode":
                    fill = f"(SELECT mode({qc}) FROM t)"
                else:
                    fill = f"(SELECT avg({numx(c)}) FROM t)"
                reps.append(f"COALESCE({qc}, {fill}) AS {qc}")
            return f"WITH t AS ({inp}) SELECT * REPLACE ({', '.join(reps)}) FROM t"

        if tool == "velocity.cleanse":
            # Alteryx Data Cleansing parity. Schema-aware via self.probe:
            #  - numeric columns keep their TYPE (only 'replace nulls with 0' applies)
            #  - string columns get the text pipeline (+ 'replace nulls with blanks')
            #  - remove-null-rows / remove-null-columns operate like Alteryx.
            inp = self.one_input(node_id)
            cols = list(cfg.get("columns") or [])
            meta: list[dict] = []
            if self.probe is not None:
                try:
                    meta = self.probe(inp, bool(cfg.get("removeNullCols")))
                except Exception:  # noqa: BLE001 - degrade to schema-blind behavior
                    meta = []
            allcols = [m["name"] for m in meta]
            types = {m["name"]: m.get("type", "string") for m in meta}
            if not cols:
                cols = allcols  # nothing selected -> cleanse everything (Alteryx 'All')
            if not cols:
                return f"SELECT * FROM ({inp})"

            sql = f"SELECT * FROM ({inp})"
            # 1) remove null ROWS (on ORIGINAL nulls, before any replacement — doc order)
            rn = cfg.get("removeNullRows", "none")
            scope = cols if cfg.get("columns") else (allcols or cols)
            if rn in ("all", "any") and scope:
                joiner = " AND " if rn == "all" else " OR "
                conds = joiner.join(f"{q(c)} IS NULL" for c in scope)
                sql = f"SELECT * FROM ({sql}) WHERE NOT ({conds})"
            # 2) remove null COLUMNS (columns that are null in every row)
            dropped: set[str] = set()
            if cfg.get("removeNullCols") and meta:
                dropped = {m["name"] for m in meta if (m.get("nonnull") or 0) == 0}
                if dropped:
                    sql = f"SELECT * EXCLUDE({', '.join(q(d) for d in sorted(dropped))}) FROM ({sql})"
            # 3) per-column cleansing
            NUMERIC = {"int", "float", "decimal"}
            # Alteryx's exact punctuation set: ! " # $ % & ' ( ) * + , \ - . / : ; < = > ? @ [ ] ^ _ ` { | } ~
            PUNCT = "[!\"#$%&''()*+,./:;<=>?@\\[\\]^_`{|}~\\\\-]"
            reps = []
            for c in cols:
                if c in dropped:
                    continue
                t = types.get(c, "string" if not meta else types.get(c, "string"))
                if meta and t in NUMERIC:
                    if cfg.get("replaceZero", True):
                        reps.append(f"COALESCE({q(c)}, 0) AS {q(c)}")
                    continue  # string ops don't apply to numeric fields (type preserved)
                e = f"CAST({q(c)} AS VARCHAR)"
                if cfg.get("replaceNulls", True):
                    e = f"COALESCE({e}, '')"
                if cfg.get("tabsLinebreaks"):
                    e = f"regexp_replace({e}, '\\s+', ' ', 'g')"
                if cfg.get("removeLetters"):
                    e = f"regexp_replace({e}, '\\p{{L}}', '', 'g')"  # incl. non-Latin letters
                if cfg.get("removeNumbers"):
                    e = f"regexp_replace({e}, '[0-9]', '', 'g')"
                if cfg.get("removePunct"):
                    e = f"regexp_replace({e}, '{PUNCT}', '', 'g')"
                if cfg.get("allWhitespace"):
                    e = f"regexp_replace({e}, '\\s', '', 'g')"
                elif cfg.get("trim", True):
                    e = f"trim({e})"
                case = cfg.get("case", "none")
                if case == "upper":
                    e = f"upper({e})"
                elif case == "lower":
                    e = f"lower({e})"
                elif case == "title":
                    e = f"title_case({e})"  # UDF: DuckDB 1.1.3 has no initcap
                if cfg.get("nullEmpty", False):  # Velocity extra: blanks -> NULL
                    e = f"nullif(trim({e}), '')" if not cfg.get("trim", True) else f"nullif({e}, '')"
                reps.append(f"{e} AS {q(c)}")
            if reps:
                sql = f"SELECT * REPLACE ({', '.join(reps)}) FROM ({sql})"
            return sql

        if tool == "velocity.generate":
            target = cfg.get("target", "i")
            init = float(cfg.get("init", 1) or 1)
            to = float(cfg.get("to", 10) or 10)
            step = float(cfg.get("step", 1) or 1)
            srcs = self.inputs(node_id, "input")
            seq = f"SELECT unnest(generate_series(CAST({init} AS BIGINT), CAST({to} AS BIGINT), CAST({step} AS BIGINT))) AS {q(target)}"
            if srcs:
                return f"SELECT * FROM ({self.sql_for(*srcs[0])}) CROSS JOIN ({seq})"
            return seq

        if tool == "velocity.multirow":
            inp = self.one_input(node_id)
            col = cfg.get("column")
            op = cfg.get("op", "difference")
            target = cfg.get("target", "MultiRow")
            grp = cfg.get("groupBy") or []
            part = f"PARTITION BY {', '.join(q(g) for g in grp)} " if grp else ""
            win = f"{part}ORDER BY __rn"
            base = f"SELECT *, row_number() OVER () AS __rn FROM ({inp})"
            nc = numx(col)
            if op == "running_sum":
                expr = f"sum({nc}) OVER ({win} ROWS UNBOUNDED PRECEDING)"
            elif op == "prev":
                expr = f"lag({q(col)}) OVER ({win})"
            elif op == "next":
                expr = f"lead({q(col)}) OVER ({win})"
            elif op == "pct_change":
                expr = f"({nc} - lag({nc}) OVER ({win})) / nullif(lag({nc}) OVER ({win}), 0) * 100"
            else:  # difference
                expr = f"{nc} - lag({nc}) OVER ({win})"
            return f"SELECT * EXCLUDE(__rn), ({expr}) AS {q(target)} FROM ({base})"

        if tool == "velocity.datefilter":
            inp = self.one_input(node_id)
            col = q(cfg.get("column"))
            frm = str(cfg.get("from", "")).replace("'", "''")
            to = str(cfg.get("to", "")).replace("'", "''")
            # format-aware, null-safe parse: blank / malformed / null -> NULL, which
            # never satisfies a comparison, so those rows always route to the Out anchor.
            dcol = date_parse(col, cfg.get("format"))
            conds = []
            if frm:
                conds.append(f"{dcol} >= DATE '{frm}'")
            if to:
                conds.append(f"{dcol} <= DATE '{to}'")
            cond = " AND ".join(conds) or "TRUE"
            if anchor == "false":
                return f"SELECT * FROM ({inp}) WHERE NOT COALESCE(({cond}), FALSE)"
            return f"SELECT * FROM ({inp}) WHERE COALESCE(({cond}), FALSE)"

        if tool == "velocity.datetimeparse":
            inp = self.one_input(node_id)
            col = cfg.get("column")
            qc = q(col)
            cv = f"CAST({qc} AS VARCHAR)"
            direction = cfg.get("direction", "toDate")
            custom = str(cfg.get("customFormat") or "").strip()
            tgt = cfg.get("target") or col
            if direction == "toString":
                # Date/Time -> String: format a real date value into text (null-safe)
                fmt = _rx_lit(alteryx_fmt(custom or "yyyy-MM-dd"))
                expr = f"strftime(TRY_CAST({qc} AS TIMESTAMP), '{fmt}')"
            elif custom:
                # String -> Date with an explicit custom format (exact separators)
                expr = f"try_strptime({cv}, '{_rx_lit(alteryx_fmt(custom))}')"
            else:
                # String -> Date with a preset layout (separator-tolerant, null-safe)
                expr = date_parse(qc, cfg.get("format"))
            if tgt == col:
                return f"SELECT * REPLACE (({expr}) AS {qc}) FROM ({inp})"
            return f"SELECT *, ({expr}) AS {q(tgt)} FROM ({inp})"

        if tool == "velocity.texttocols":
            inp = self.one_input(node_id)
            col = q(cfg.get("column"))
            cls = _delim_class(cfg.get("delimiter", ","))
            arr = f"regexp_split_to_array(CAST({col} AS VARCHAR), '{cls}')"
            if cfg.get("skipEmpty"):
                arr = f"list_filter({arr}, x -> x <> '')"
            if cfg.get("mode", "columns") == "rows":
                return (f"SELECT * EXCLUDE(__u) REPLACE(__u AS {col}) "
                        f"FROM (SELECT *, unnest({arr}) AS __u FROM ({inp}))")
            n = max(1, int(cfg.get("numCols", 3) or 3))
            root = cfg.get("rootName") or cfg.get("column")
            delim0 = _sql_lit((_expand_delims(cfg.get("delimiter", ",")) or [","])[0])
            leave = cfg.get("extra", "leaveLast") == "leaveLast"
            base = f"SELECT *, {arr} AS __a FROM ({inp})"
            parts = []
            for i in range(1, n + 1):
                expr = f"array_to_string(__a[{i}:], '{delim0}')" if (i == n and leave) else f"__a[{i}]"
                parts.append(f"COALESCE({expr}, '') AS {q(f'{root}{i}')}")
            return f"SELECT * EXCLUDE(__a), {', '.join(parts)} FROM ({base})"

        if tool == "velocity.regex":
            inp = self.one_input(node_id)
            col = q(cfg.get("column"))
            cv = f"CAST({col} AS VARCHAR)"
            pat = _rx_lit(cfg.get("pattern", ""))
            opt = ", 'i'" if cfg.get("icase", True) else ""
            m = cfg.get("mode", "parse")
            if m == "match":
                name = cfg.get("matchName") or "Matched"
                return (f"SELECT *, CASE WHEN regexp_matches({cv}, '{pat}'{opt}) "
                        f"THEN 1 ELSE 0 END AS {q(name)} FROM ({inp})")
            if m == "replace":
                repl = _rx_lit(_dollar_to_backslash(cfg.get("replacement", "")))
                flags = "g" + ("i" if cfg.get("icase", True) else "")
                if cfg.get("copyUnmatched", True):
                    new = f"regexp_replace({cv}, '{pat}', '{repl}', '{flags}')"
                else:
                    new = f"regexp_replace(regexp_extract({cv}, '{pat}', 0{opt}), '{pat}', '{repl}', '{flags}')"
                return f"SELECT * REPLACE ({new} AS {col}) FROM ({inp})"
            if m == "tokenize":
                grp = 1 if _count_groups(cfg.get("pattern", "")) >= 1 else 0
                allx = f"regexp_extract_all({cv}, '{pat}', {grp}{opt})"
                if cfg.get("tokLayout", "columns") == "rows":
                    return (f"SELECT * EXCLUDE(__u) REPLACE(__u AS {col}) "
                            f"FROM (SELECT *, unnest({allx}) AS __u FROM ({inp}))")
                n = max(1, int(cfg.get("numCols", 3) or 3))
                root = cfg.get("rootName") or "Token"
                base = f"SELECT *, {allx} AS __a FROM ({inp})"
                parts = [f"__a[{i}] AS {q(f'{root}{i}')}" for i in range(1, n + 1)]
                return f"SELECT * EXCLUDE(__a), {', '.join(parts)} FROM ({base})"
            # parse: one column per capturing group, NULL when the row doesn't match
            ng = max(1, _count_groups(cfg.get("pattern", "")))
            root = cfg.get("rootName") or "RegExOut"
            guard = f"regexp_matches({cv}, '{pat}'{opt})"
            parts = [f"CASE WHEN {guard} THEN regexp_extract({cv}, '{pat}', {i}{opt}) "
                     f"ELSE NULL END AS {q(f'{root}{i}')}" for i in range(1, ng + 1)]
            return f"SELECT *, {', '.join(parts)} FROM ({inp})"

        if tool == "velocity.jsonparse":
            inp = self.one_input(node_id)
            cv = f"CAST({q(cfg.get('column'))} AS VARCHAR)"
            mode = cfg.get("mode", "flatten")
            if mode == "path":
                path = _sql_lit(cfg.get("path", "$") or "$")
                # json_valid guard: malformed/blank JSON -> NULL instead of a hard error
                return (f'SELECT *, CASE WHEN json_valid({cv}) THEN json_extract_string({cv}, \'{path}\') '
                        f'ELSE NULL END AS "JSON_Value" FROM ({inp})')
            base = f"SELECT *, unnest(json_flatten({cv})) AS __f FROM ({inp})"
            cols = '__f.name AS "JSON_Name", __f.value AS "JSON_ValueString"'
            if mode == "typed":
                cols += (', TRY_CAST(__f.value AS BIGINT) AS "JSON_ValueInt"'
                         ', TRY_CAST(__f.value AS DOUBLE) AS "JSON_ValueFloat"'
                         ', TRY_CAST(__f.value AS BOOLEAN) AS "JSON_ValueBool"')
            return f"SELECT * EXCLUDE(__f), {cols} FROM ({base})"

        if tool == "velocity.xmlparse":
            inp = self.one_input(node_id)
            cv = f"CAST({q(cfg.get('column'))} AS VARCHAR)"
            j = f"xml_to_json({cv})"
            if cfg.get("mode", "flatten") == "path":
                path = _sql_lit(cfg.get("path", "$") or "$")
                return (f'SELECT *, CASE WHEN json_valid({j}) THEN json_extract_string({j}, \'{path}\') '
                        f'ELSE NULL END AS "XML_Value" FROM ({inp})')
            base = f"SELECT *, unnest(json_flatten({j})) AS __f FROM ({inp})"
            return (f'SELECT * EXCLUDE(__f), __f.name AS "XML_Name", '
                    f'__f.value AS "XML_ValueString" FROM ({base})')

        if tool == "velocity.fixedwidth":
            inp = self.one_input(node_id)
            cv = f"CAST({q(cfg.get('column'))} AS VARCHAR)"
            widths = [int(x) for x in str(cfg.get("spec", "")).replace(" ", "").split(",") if x.strip().lstrip("-").isdigit() and int(x) > 0]
            if not widths:
                return f"SELECT * FROM ({inp})"
            pos, parts = 1, []
            for i, w in enumerate(widths):
                parts.append(f"trim(substr({cv}, {pos}, {w})) AS {q(f'F{i + 1}')}")
                pos += w
            return f"SELECT *, {', '.join(parts)} FROM ({inp})"

        if tool == "velocity.typeconv":
            inp = self.one_input(node_id)
            col = cfg.get("column")
            typ = sqltype(cfg.get("type", "string"))
            if anchor == "error":
                return f"SELECT * FROM ({inp}) WHERE {q(col)} IS NOT NULL AND TRY_CAST({q(col)} AS {typ}) IS NULL"
            return f"SELECT * REPLACE (TRY_CAST({q(col)} AS {typ}) AS {q(col)}) FROM ({inp})"

        if tool == "velocity.oversample":
            inp = self.one_input(node_id)
            c = q(cfg.get("column"))
            return (
                f"WITH t AS ({inp}), cc AS (SELECT {c} AS __cls, count(*) AS __n FROM t GROUP BY 1), "
                "mx AS (SELECT max(__n) AS __m FROM cc) "
                f"SELECT t.* FROM t JOIN cc ON t.{c} IS NOT DISTINCT FROM cc.__cls CROSS JOIN mx, "
                "generate_series(1, CAST(ceil(mx.__m::DOUBLE / cc.__n) AS BIGINT)) AS g(k)"
            )

        # ------------------------- Data Quality -------------------------
        if tool in ("velocity.validate", "velocity.nullcheck", "velocity.rangecheck",
                    "velocity.patterncheck", "velocity.uniquekey"):
            inp = self.one_input(node_id)
            if tool == "velocity.uniquekey":
                keys = cfg.get("keys") or []
                part = ", ".join(q(k) for k in keys) if keys else "1"
                op = "= 1" if anchor != "reject" else "> 1"
                return f"SELECT * FROM ({inp}) QUALIFY count(*) OVER (PARTITION BY {part}) {op}"
            cond = self._dq_cond(tool, cfg)
            if anchor == "reject":
                return f"SELECT * FROM ({inp}) WHERE NOT COALESCE(({cond}), FALSE)"
            return f"SELECT * FROM ({inp}) WHERE COALESCE(({cond}), FALSE)"

        if tool == "velocity.split":
            inp = self.one_input(node_id)
            pct = float(cfg.get("pct", 80) or 80)
            seed = int(cfg.get("seed", 42) or 42)
            # deterministic, seeded partition: train and test are disjoint and cover the input
            base = f"SELECT *, (abs(hash(CAST(__rn AS VARCHAR) || '{seed}')) % 100) AS __b FROM (SELECT *, row_number() OVER () AS __rn FROM ({inp}))"
            where = f"__b >= {pct}" if anchor == "test" else f"__b < {pct}"
            return f"SELECT * EXCLUDE(__rn, __b) FROM ({base}) WHERE {where}"

        if tool.startswith("velocity.indb."):
            # In-DB chains execute on the REMOTE database (SQL pushdown). The backend
            # composes + runs the remote SQL and materializes the result as a temp
            # view (see register_indb in main.py); the DuckDB plan just reads it.
            if tool == "velocity.indb.write":
                raise CompileError("In-DB Write is a terminal tool — use its 'Write to database' button.")
            return f'SELECT * FROM "{safe_ident("indbout_", node_id)}"'

        # ------------------------ Predictive / Time Series ------------------------
        if tool in ("velocity.linreg", "velocity.logreg", "velocity.dtree", "velocity.rforest",
                    "velocity.gbm", "velocity.ets", "velocity.arima"):
            # Models are trained in Python (sklearn/statsmodels) and materialized as
            # temp views by register_predictive in main.py; the plan just reads them.
            suffix = "report" if anchor in ("report", "r") else "model"
            return f'SELECT * FROM "{safe_ident("pd_", node_id)}_{suffix}"'
        if tool in ("velocity.score", "velocity.tsforecast"):
            return f'SELECT * FROM "{safe_ident("pd_", node_id)}_output"'
        if tool == "velocity.crossval":
            suffix = "fits" if anchor in ("fits", "f") else "data"
            return f'SELECT * FROM "{safe_ident("pd_", node_id)}_{suffix}"'
        if tool == "velocity.modelcompare":
            suffix = "preds" if anchor in ("preds", "p") else "errors"
            return f'SELECT * FROM "{safe_ident("pd_", node_id)}_{suffix}"'
        if tool == "velocity.tscompare":
            suffix = "detail" if anchor in ("detail", "t") else "output"
            return f'SELECT * FROM "{safe_ident("pd_", node_id)}_{suffix}"'

        # ------------------------- Data Investigation -------------------------
        if tool == "velocity.fieldsummary":
            # Alteryx Field Summary: per-field descriptive stats + Remarks recommendations.
            # Schema-free long-form pipeline (COLUMNS(*) + UNPIVOT) instead of SUMMARIZE:
            # -> EXACT distinct counts (SUMMARIZE's approx_unique is 10-30% off) and
            # -> robust to exotic column types (SUMMARIZE crashes on TIME).
            inp = self.one_input(node_id)
            return (
                f"WITH __src AS (SELECT *, row_number() OVER () AS __vrn FROM ({inp})), "
                "__tot AS (SELECT count(*) AS N FROM __src), "
                "__seed AS (SELECT row_number() OVER () AS __ord, field, CAST(cnt AS BIGINT) AS nonnull "
                "FROM (UNPIVOT (SELECT count(COLUMNS(* EXCLUDE __vrn)) FROM __src) ON COLUMNS(*) INTO NAME field VALUE cnt)), "
                "__sv AS (SELECT __vrn, CAST(COLUMNS(* EXCLUDE __vrn) AS VARCHAR) FROM __src), "
                "__lv AS (UNPIVOT __sv ON COLUMNS(* EXCLUDE __vrn) INTO NAME field VALUE sval), "
                "__nv AS (SELECT field, sval, TRY_CAST(regexp_replace(sval, '[$,€£₹\\s]', '', 'g') AS DOUBLE) AS nval FROM __lv), "
                "__agg AS (SELECT field, count(DISTINCT sval) AS uq, min(sval) AS mns, max(sval) AS mxs, "
                "avg(nval) AS mean, stddev_samp(nval) AS sd, median(nval) AS med, "
                "min(nval) AS mnn, max(nval) AS mxn, count(nval) AS numn FROM __nv GROUP BY field) "
                'SELECT s.field AS "Field", '
                "CASE WHEN s.nonnull = 0 THEN 'empty' WHEN a.numn = s.nonnull THEN 'numeric' ELSE 'text' END AS \"Type\", "
                '(SELECT N FROM __tot) AS "Count", '
                'round(100.0 * (1 - s.nonnull * 1.0 / nullif((SELECT N FROM __tot), 0)), 2) AS "PercentMissing", '
                'COALESCE(a.uq, 0) AS "UniqueValues", '
                'COALESCE(CAST(a.mnn AS VARCHAR), a.mns) AS "Min", COALESCE(CAST(a.mxn AS VARCHAR), a.mxs) AS "Max", '
                'round(a.mean, 4) AS "Mean", round(a.sd, 4) AS "StdDev", round(a.med, 4) AS "Median", '
                "CASE WHEN s.nonnull * 2 < (SELECT N FROM __tot) THEN 'More than half missing — consider dropping or imputing' "
                "WHEN COALESCE(a.uq, 0) <= 1 THEN 'Constant column — no analytic value' "
                "WHEN COALESCE(a.uq, 0) >= (SELECT N FROM __tot) AND (SELECT N FROM __tot) > 10 THEN 'Unique per row — likely an identifier' "
                "WHEN s.nonnull < (SELECT N FROM __tot) THEN 'Has missing values' ELSE '' END AS \"Remarks\" "
                "FROM __seed s LEFT JOIN __agg a USING(field) ORDER BY s.__ord"
            )

        if tool == "velocity.frequency":
            # Alteryx Frequency Table: Field_Name/Field_Value/Frequency/Percent/CumFreq/CumPercent
            inp = self.one_input(node_id)
            cols = cfg.get("columns") or ([cfg["column"]] if cfg.get("column") else [])
            if not cols:
                raise CompileError("Frequency Table: pick at least one column.")
            parts = [
                f"SELECT '{str(c).replace(chr(39), chr(39)*2)}' AS \"Field_Name\", "
                f"CAST({q(c)} AS VARCHAR) AS \"Field_Value\", count(*) AS \"Frequency\" "
                f"FROM ({inp}) GROUP BY 2"
                for c in cols
            ]
            base = " UNION ALL ".join(parts)
            return (
                'SELECT "Field_Name", "Field_Value", "Frequency", '
                'round("Frequency" * 100.0 / sum("Frequency") OVER (PARTITION BY "Field_Name"), 2) AS "Percent", '
                'sum("Frequency") OVER (PARTITION BY "Field_Name" ORDER BY "Frequency" DESC, "Field_Value" '
                'ROWS UNBOUNDED PRECEDING) AS "Cumulative_Frequency", '
                'round(sum("Frequency") OVER (PARTITION BY "Field_Name" ORDER BY "Frequency" DESC, "Field_Value" '
                'ROWS UNBOUNDED PRECEDING) * 100.0 / sum("Frequency") OVER (PARTITION BY "Field_Name"), 2) AS "Cumulative_Percent" '
                f'FROM ({base}) ORDER BY "Field_Name", "Frequency" DESC, "Field_Value"'
            )

        if tool == "velocity.contingency":
            # Alteryx Contingency Table: cross-tab with Percent / RowPercent / ColPercent,
            # plus a 'stats' anchor carrying the chi-squared statistic and df.
            inp = self.one_input(node_id)
            a, b = cfg.get("a"), cfg.get("b")
            if not a or not b:
                raise CompileError("Contingency Table: pick two columns.")
            # NULL keys become the explicit '(null)' category — otherwise NULL breaks the
            # equality joins in the chi-squared grid and silently distorts the statistic.
            ct = (f"SELECT COALESCE(CAST({q(a)} AS VARCHAR), '(null)') AS A, "
                  f"COALESCE(CAST({q(b)} AS VARCHAR), '(null)') AS B, "
                  f"count(*) AS F FROM ({inp}) GROUP BY 1, 2")
            if anchor == "stats":
                # chi2 over the FULL grid (missing combos = 0 observed, expected > 0)
                return (
                    f"WITH ct AS ({ct}), "
                    "rt AS (SELECT A, sum(F) AS ra FROM ct GROUP BY A), "
                    "cl AS (SELECT B, sum(F) AS cb FROM ct GROUP BY B), "
                    "n AS (SELECT sum(F) AS N FROM ct), "
                    "grid AS (SELECT rt.A, cl.B, rt.ra, cl.cb, COALESCE(ct.F, 0) AS F "
                    "FROM rt CROSS JOIN cl LEFT JOIN ct ON ct.A = rt.A AND ct.B = cl.B) "
                    'SELECT round(sum(pow(F - (ra * cb * 1.0 / N), 2) / (ra * cb * 1.0 / N)), 4) AS "ChiSquared", '
                    '(SELECT (count(DISTINCT A) - 1) * (count(DISTINCT B) - 1) FROM ct) AS "DegreesOfFreedom", '
                    '(SELECT N FROM n) AS "N" '
                    "FROM grid, n GROUP BY N"
                )
            return (
                f"WITH ct AS ({ct}) "
                f'SELECT A AS {q(a)}, B AS {q(b)}, F AS "Frequency", '
                'round(F * 100.0 / sum(F) OVER (), 2) AS "Percent", '
                'round(F * 100.0 / sum(F) OVER (PARTITION BY A), 2) AS "RowPercent", '
                'round(F * 100.0 / sum(F) OVER (PARTITION BY B), 2) AS "ColPercent" '
                "FROM ct ORDER BY 1, 2"
            )

        if tool in ("velocity.correlation", "velocity.association"):
            inp = self.one_input(node_id)
            cols = cfg.get("columns") or []
            if len(cols) < 2:
                raise CompileError("Pick at least two numeric columns to correlate.")
            method = cfg.get("method", "pearson")
            if method == "spearman":
                ranked = ", ".join(f"rank() OVER (ORDER BY {numx(c)}) AS {q('r_' + str(c))}" for c in cols)
                src = f"SELECT {ranked} FROM ({inp})"
                cexpr = lambda x, y: f"corr({q('r_' + str(x))}, {q('r_' + str(y))})"  # noqa: E731
            else:
                src = f"SELECT * FROM ({inp})"
                cexpr = lambda x, y: f"corr({numx(x)}, {numx(y)})"  # noqa: E731
            if tool == "velocity.association":
                # long-form pairs sorted by |correlation| — 'which fields move together?'
                target = cfg.get("target")
                pairs = []
                for i, x in enumerate(cols):
                    for y_ in cols[i + 1:]:
                        if target and target not in (x, y_):
                            continue
                        lit_x = str(x).replace("'", "''")
                        lit_y = str(y_).replace("'", "''")
                        pairs.append(f"SELECT '{lit_x}' AS \"FieldA\", '{lit_y}' AS \"FieldB\", "
                                     f"round({cexpr(x, y_)}, 4) AS \"Correlation\" FROM ({src})")
                if not pairs:
                    raise CompileError("Association Analysis: no valid column pairs.")
                return ("SELECT *, abs(\"Correlation\") AS \"Strength\" FROM ("
                        + " UNION ALL ".join(pairs) + ') ORDER BY "Strength" DESC NULLS LAST')
            # correlation MATRIX (wide, Alteryx Pearson/Spearman style)
            rows_sql = []
            for i, x in enumerate(cols):
                cells = ", ".join(f"round({cexpr(x, y_)}, 4) AS {q(y_)}" for y_ in cols)
                lit = str(x).replace("'", "''")
                rows_sql.append(f"SELECT {i} AS __o, '{lit}' AS \"Field\", {cells} FROM ({src})")
            return f"SELECT * EXCLUDE(__o) FROM ({' UNION ALL '.join(rows_sql)}) ORDER BY __o"

        if tool == "velocity.histogram":
            inp = self.one_input(node_id)
            col = cfg.get("column")
            if not col:
                raise CompileError("Histogram: pick a numeric column.")
            bins = max(2, min(200, int(cfg.get("bins", 20) or 20)))
            nx = numx(col)
            return (
                f"WITH v AS (SELECT {nx} AS x FROM ({inp}) WHERE {nx} IS NOT NULL), "
                "b AS (SELECT min(x) AS lo, max(x) AS hi, count(*) AS nv FROM v), "
                f"binned AS (SELECT least({bins - 1}, greatest(0, "
                f"CAST(floor((x - lo) / (CASE WHEN hi = lo THEN 1 ELSE hi - lo END) * {bins}) AS INT))) AS bin "
                "FROM v, b), "
                "g AS (SELECT bin, count(*) AS c FROM binned GROUP BY bin), "
                f"allbins AS (SELECT unnest(generate_series(0, {bins - 1})) AS bin) "
                f'SELECT ab.bin + 1 AS "Bin", '
                f'round(lo + (hi - lo) * ab.bin / {bins}.0, 4) AS "BinStart", '
                f'round(lo + (hi - lo) * (ab.bin + 1) / {bins}.0, 4) AS "BinEnd", '
                'COALESCE(g.c, 0) AS "Count", '
                'round(COALESCE(g.c, 0) * 100.0 / nullif(b.nv, 0), 2) AS "Percent" '
                "FROM allbins ab LEFT JOIN g USING(bin) CROSS JOIN b "
                "WHERE b.nv > 0 ORDER BY ab.bin"
            )

        if tool == "velocity.distribution":
            inp = self.one_input(node_id)
            col = cfg.get("column")
            if not col:
                raise CompileError("Distribution Analysis: pick a numeric column.")
            nx = numx(col)
            stats = [
                ("Count", f"count({nx})"), ("Mean", f"round(avg({nx}), 4)"),
                ("Median", f"round(median({nx}), 4)"), ("StdDev", f"round(stddev_samp({nx}), 4)"),
                ("Skewness", f"round(skewness({nx}), 4)"), ("Kurtosis", f"round(kurtosis({nx}), 4)"),
                ("Min", f"round(min({nx}), 4)"), ("P05", f"round(quantile_cont({nx}, 0.05), 4)"),
                ("Q1", f"round(quantile_cont({nx}, 0.25), 4)"), ("Q3", f"round(quantile_cont({nx}, 0.75), 4)"),
                ("P95", f"round(quantile_cont({nx}, 0.95), 4)"), ("Max", f"round(max({nx}), 4)"),
            ]
            parts = [f"SELECT {i} AS __o, '{name}' AS \"Statistic\", CAST({expr} AS DOUBLE) AS \"Value\" FROM ({inp})"
                     for i, (name, expr) in enumerate(stats)]
            return f"SELECT * EXCLUDE(__o) FROM ({' UNION ALL '.join(parts)}) ORDER BY __o"

        if tool == "velocity.scatterplot":
            # data passthrough — the preview shows the scatter via the chart engine
            return f"SELECT * FROM ({self.one_input(node_id)})"

        if tool == "velocity.dqprofile":
            # per-column data-quality profile (one row per field): type, min/max,
            # approx distinct, avg/std, quartiles, count, null %.
            return f"SELECT * FROM (SUMMARIZE {self.one_input(node_id)})"

        if tool == "velocity.schemaguard":
            # pass rows through, but hard-fail with a clear binder error if a required
            # column is missing (a schema gatekeeper, like Alteryx's Test tool).
            inp = self.one_input(node_id)
            req = cfg.get("columns") or []
            if not req:
                return f"SELECT * FROM ({inp})"
            checks = " AND ".join(f"({q(c)} IS NOT DISTINCT FROM {q(c)})" for c in req)
            return f"SELECT * FROM ({inp}) WHERE {checks}"

        if tool == "velocity.table":
            # Alteryx's Table tool CONSUMES records: grouped, it emits one record
            # per group holding the group fields + the Table snippet; ungrouped it
            # emits a single record. Passing the input rows through instead made a
            # per-dealer join downstream see 33k arrange rows with no key column.
            inp = self.one_input(node_id)
            snip = q(cfg.get("outputField") or "Table")
            gflist = cfg.get("groupFields") or ([cfg["groupBy"]] if cfg.get("groupBy") else [])
            if gflist:
                gcols = ", ".join(q(g) for g in gflist)
                return (f"SELECT DISTINCT {gcols}, CAST(NULL AS VARCHAR) AS {snip} "
                        f"FROM ({inp})")
            return f"SELECT CAST(NULL AS VARCHAR) AS {snip} FROM ({inp}) LIMIT 1"

        # default: pass-through the first input if any
        srcs = self.inputs(node_id, "input")
        if srcs:
            base = f"SELECT * FROM ({self.sql_for(*srcs[0])})"
            # A reporting tool appends its snippet FIELD to the record (Alteryx's
            # per-record model): Report Text writes cfg.outputField / attachField,
            # Table writes its output field, Layout writes 'Layout'. The snippet
            # itself renders in the report path; the data plane only needs the
            # column to EXIST so downstream Selects and joins bind.
            snip = None
            if tool == "velocity.textbox":
                snip = cfg.get("attachField") or cfg.get("outputField")
            elif tool == "velocity.table":
                snip = cfg.get("outputField") or "Table"
            elif tool == "velocity.layout":
                snip = "Layout"
            if snip:
                have = set()
                if self.probe is not None:
                    try:
                        have = {m["name"] for m in self.probe(base)}
                    except Exception:  # noqa: BLE001
                        have = set()
                if snip not in have:
                    return f"SELECT *, CAST(NULL AS VARCHAR) AS {q(snip)} FROM ({base})"
            return base
        if tool == "velocity.placeholder":
            # Stand-in for a tool an import could not translate (an Alteryx macro,
            # or a plugin with no Velocity equivalent). It keeps the graph CONNECTED
            # so every other branch still compiles and runs: with an input it passes
            # records through untouched; with none it is a dead source and says so.
            label = cfg.get("originalTool") or "an unsupported tool"
            srcs = self.inputs(node_id, "input")
            if not srcs:
                raise CompileError(
                    f"This step was {label} in the imported workflow and has no Velocity "
                    f"equivalent. It produces no data, so anything downstream of it cannot "
                    f"run — replace it with a native tool. The rest of the workflow is "
                    f"unaffected.")
            return f"SELECT * FROM ({self.sql_for(*srcs[0])})"

        raise CompileError(f"Tool '{tool}' is not supported by the SQL engine yet")

    def _dq_cond(self, tool: str, cfg: dict) -> str:
        if tool == "velocity.validate":
            return vel_to_sql(cfg.get("expression", "TRUE"))
        if tool == "velocity.nullcheck":
            cols = cfg.get("columns") or []
            # Real-world "missing" is usually an EMPTY STRING, not SQL NULL (Excel
            # blanks ingest as ''). Default: blanks count as null. Toggle off via
            # blanksAsNull=false for strict SQL-NULL-only checking.
            if cfg.get("blanksAsNull", True):
                cond = lambda c: f"({q(c)} IS NOT NULL AND trim(CAST({q(c)} AS VARCHAR)) <> '')"  # noqa: E731
            else:
                cond = lambda c: f"{q(c)} IS NOT NULL"  # noqa: E731
            return " AND ".join(cond(c) for c in cols) or "TRUE"
        if tool == "velocity.rangecheck":
            # numx coerces money/format/string-numeric to DOUBLE (non-numeric -> NULL,
            # which routes to reject) so it never crashes on a VARCHAR column.
            col = numx(cfg.get("column"))

            def _num(x):
                try:
                    return float(x)
                except (TypeError, ValueError):
                    return None
            mn, mx = _num(cfg.get("min")), _num(cfg.get("max"))
            parts = []
            if mn is not None:
                parts.append(f"{col} >= {mn}")
            if mx is not None:
                parts.append(f"{col} <= {mx}")
            return " AND ".join(parts) or "TRUE"
        if tool == "velocity.patterncheck":
            col = q(cfg.get("column"))
            pat = str(cfg.get("pattern", "")).replace("'", "''")
            # smart text cast: an integral DOUBLE (e.g. Order No 1002051347.0) casts
            # to '1002051347.0' and would fail digit patterns — strip the '.0' tail.
            txt = f"regexp_replace(CAST({col} AS VARCHAR), '\\.0$', '')"
            return f"regexp_matches({txt}, '{pat}')"
        return "TRUE"

    def _filter_cond(self, cfg: dict) -> str:
        if cfg.get("mode") == "basic":
            col = q(cfg.get("column"))
            op = cfg.get("op", "==")
            val = cfg.get("value", "")
            sval = str(val).replace("'", "''")
            simple = {
                "is null": f"{col} IS NULL",
                "not null": f"{col} IS NOT NULL",
                "is empty": f"({col} IS NULL OR CAST({col} AS VARCHAR) = '')",
                "is not empty": f"({col} IS NOT NULL AND CAST({col} AS VARCHAR) <> '')",
                "is true": f"{col} = TRUE",
                "is false": f"{col} = FALSE",
                "contains": f"contains(CAST({col} AS VARCHAR), '{sval}')",
                "not contains": f"NOT contains(CAST({col} AS VARCHAR), '{sval}')",
                "comes before": f"CAST({col} AS VARCHAR) < '{sval}'",
                "comes after": f"CAST({col} AS VARCHAR) > '{sval}'",
            }
            if op in simple:
                return simple[op]
            sqlop = {"==": "=", "!=": "<>"}.get(op, op)
            try:
                float(val)
                lit = str(val)
            except (TypeError, ValueError):
                lit = f"'{sval}'"
            return f"{col} {sqlop} {lit}"
        return vel_to_sql(cfg.get("expression", "TRUE"))


def compile_workflow(workflow: dict, node_id: str, anchor: str, resolve_source: Callable[[str], str],
                     probe: "Callable[[str, bool], list[dict]] | None" = None,
                     overrides: "dict[tuple[str, str], str] | None" = None) -> str:
    wf = apply_settings(workflow)
    token = CONSTANTS.set(constants_of(wf))
    try:
        return Compiler(wf, resolve_source, probe, overrides).sql_for(node_id, anchor)
    finally:
        CONSTANTS.reset(token)


# ------------------------------------------------- Workflow Configuration ---
# Designer's Workflow Configuration > Runtime / Constants, carried as
# workflow["settings"]: {recordLimit, disableBrowse, disableOutput, cancelOnError,
# constants: [{name: "User.X", value, numeric}], meta: {...}}.

INPUT_TOOLS = {"velocity.input", "velocity.dbinput", "velocity.textinput", "velocity.dynamicinput",
               "velocity.gsheets", "velocity.restinput", "velocity.deltaread", "velocity.s3input"}
OUTPUT_TOOLS = {"velocity.output", "velocity.dboutput", "velocity.deltawrite", "velocity.s3output",
                "velocity.render", "velocity.emailsend", "velocity.indb.write"}


def constants_of(wf: dict) -> dict[str, tuple[str, bool]]:
    """{'user.x': (value, numeric)} — the workflow's user constants plus the Engine.* ones."""
    import tempfile
    out = {
        "engine.tempfilepath": (tempfile.gettempdir(), False),
        "engine.workflowdirectory": ("", False),
        "engine.workflowfilename": (str(wf.get("name") or ""), False),
        "engine.modulename": (str(wf.get("name") or ""), False),
        "engine.version": ("2025.2", False),
        "engine.guiinteraction": ("0", True),
        "engine.iterationnumber": ("0", True),
    }
    for c in (wf.get("settings") or {}).get("constants") or []:
        name = str(c.get("name") or "").strip()
        if not name:
            continue
        if "." not in name:
            name = "User." + name
        out[name.lower()] = (str(c.get("value") if c.get("value") is not None else ""), bool(c.get("numeric")))
    return out


_PCT_CONST = re.compile(r"%((?:User|Engine|Question)\.[^%]+)%", re.I)


def _subst(v, consts):
    if isinstance(v, str):
        return _PCT_CONST.sub(lambda m: consts.get(m.group(1).lower(), (m.group(0), False))[0], v)
    if isinstance(v, list):
        return [_subst(x, consts) for x in v]
    if isinstance(v, dict):
        return {k: _subst(x, consts) for k, x in v.items()}
    return v


def apply_settings(wf: dict) -> dict:
    """Apply Workflow Configuration to a workflow (idempotent; returns a new dict)."""
    st = wf.get("settings") or {}
    lim = int(st.get("recordLimit") or 0)
    off = (set() if not st.get("disableBrowse") else {"velocity.browse"}) | \
          (OUTPUT_TOOLS if st.get("disableOutput") else set())
    consts = constants_of(wf)
    has_pct = "%" in str(wf.get("nodes"))
    if not lim and not off and not has_pct:
        return wf
    nodes = []
    for n in wf.get("nodes", []):
        cfg = _subst(dict(n.get("config") or {}), consts) if has_pct else dict(n.get("config") or {})
        tool = n.get("toolId", "")
        if tool in off:
            cfg["disabled"] = True
        if lim and tool in INPUT_TOOLS:
            cur = int(cfg.get("limit") or 0)
            cfg["limit"] = min(cur, lim) if cur > 0 else lim
        nodes.append({**n, "config": cfg})
    return {**wf, "nodes": nodes}
