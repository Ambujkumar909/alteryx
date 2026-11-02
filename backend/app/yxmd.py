"""Alteryx .yxmd -> Velocity workflow importer.

Reads a Designer workflow document and produces the same graph in Velocity's
node/edge JSON, translating each tool's configuration into the equivalent
Velocity config. Anything that cannot be represented is reported in `issues`
rather than silently dropped, so the caller always knows what was lost.

File-backed Input/Output tools keep their original path in `config.sourcePath`;
the caller binds each one to an uploaded dataset before the workflow will run.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

# ---------------------------------------------------------------- plugins ---

# Alteryx plugin short-name -> Velocity toolId.
TOOL_MAP: dict[str, str] = {
    "DbFileInput": "velocity.input",
    "DbFileOutput": "velocity.output",
    "TextInput": "velocity.textinput",
    "FieldInfo": "velocity.fieldinfo",
    "DynamicSelect": "velocity.dynamicselect",
    "DynamicRename": "velocity.dynamicrename",
    "DynamicReplace": "velocity.dynamicreplace",
    "Detour": "velocity.detour",
    "DetourEnd": "velocity.detourend",
    "Message": "velocity.message",
    "Test": "velocity.test",
    "ExpectEqual": "velocity.expectequal",
    "Throttle": "velocity.throttle",
    "BlobConvert": "velocity.blobconvert",
    "DateTimeNow": "velocity.datetimenow",
    "CreatePoints": "velocity.createpoints",
    "Distance": "velocity.distance",
    "SpatialInfo": "velocity.spatialinfo",
    "Buffer": "velocity.buffer",
    "TradeArea": "velocity.tradearea",
    "PolyBuild": "velocity.polybuild",
    "PolySplit": "velocity.polysplit",
    "SpatialMatch": "velocity.spatialmatch",
    "FindNearest": "velocity.findnearest",
    "Generalize": "velocity.generalize",
    "Smooth": "velocity.smooth",
    "MakeGrid": "velocity.makegrid",
    "SpatialProcess": "velocity.spatialprocess",
    "BlobInput": "velocity.blobinput",
    "MacroInput": "velocity.macroinput",
    "MacroOutput": "velocity.macrooutput",
    "BlobOutput": "velocity.bloboutput",
    "JupyterCode": "velocity.python",
    "R": "velocity.r",
    "RunCommand": "velocity.runcommand",
    "Download": "velocity.download",
    "APIOutput": "velocity.apioutput",
    "ControlContainer": "velocity.controlcontainer",
    "AlteryxSelect": "velocity.select",
    "Filter": "velocity.filter",
    "Formula": "velocity.formula",
    "FindReplace": "velocity.findreplace",
    "Summarize": "velocity.summarize",
    "Join": "velocity.join",
    "JoinMultiple": "velocity.joinmulti",
    "Union": "velocity.union",
    "Unique": "velocity.unique",
    "Sort": "velocity.sort",
    "Arrange": "velocity.arrange",
    "AutoField": "velocity.autofield",
    "Directory": "velocity.directory",
    "BlockUntilDone": "velocity.blockuntildone",
    "BrowseV2": "velocity.browse",
    "Sample": "velocity.sample",
    "RecordID": "velocity.recordid",
    "Transpose": "velocity.transpose",
    "CrossTab": "velocity.crosstab",
    "TextToColumns": "velocity.texttocols",
    "RegEx": "velocity.regex",
    "DateTime": "velocity.datetimeparse",
    "MultiRowFormula": "velocity.multirow",
    "AppendFields": "velocity.appendfields",
    "RunningTotal": "velocity.runningtotal",
    "Tile": "velocity.tile",
    "GenerateRows": "velocity.generate",
    "DataCleansing": "velocity.cleanse",
    # Reporting (Portfolio / Composer)
    "PortfolioComposerText": "velocity.textbox",
    "PortfolioComposerTable": "velocity.table",
    "PortfolioComposerLayout": "velocity.layout",
    "PortfolioComposerRender": "velocity.render",
    "PortfolioComposerChart": "velocity.chart",
    "Email": "velocity.emailsend",
    # Canvas annotation (no data flows through these)
    "TextBox": "velocity.comment",
    "ToolContainer": "velocity.container",
}

# Alteryx connection anchor -> Velocity anchor, per Velocity toolId.
OUT_ANCHOR = {
    "velocity.filter": {"True": "true", "False": "false"},
    "velocity.join": {"Left": "left", "Join": "join", "Right": "right"},
    "velocity.unique": {"Unique": "unique", "Duplicate": "dupe", "Dupe": "dupe"},
    "velocity.blockuntildone": {"Output1": "one", "Output2": "two", "Output3": "three",
                                "1": "one", "2": "two", "3": "three"},
    "velocity.dynamicreplace": {"Output": "output", "Counts": "counts"},
    "velocity.detour": {"Left": "left", "Right": "right"},
    "velocity.spatialmatch": {"Matched": "matched", "Unmatched": "unmatched"},
    "velocity.findnearest": {"Matched": "matched", "Unmatched": "unmatched"},
    "velocity.python": {f"Output{k}": f"output{k}" for k in range(1, 6)},
    "velocity.r": {**{f"Output{k}": f"output{k}" for k in range(1, 6)}, **{str(k): f"output{k}" for k in range(1, 6)}},
    "velocity.controlcontainer": {"Log": "log"},
}
IN_ANCHOR = {
    "velocity.join": {"Left": "left", "Right": "right"},
    # Alteryx Find Replace: F(ind) = the records being enriched, R = the lookup.
    "velocity.findreplace": {"Targets": "input", "Source": "lookup",
                             "F": "input", "R": "lookup"},
    # Dynamic Rename: L = the data, R = names / metadata
    "velocity.dynamicrename": {"Targets": "input", "Source": "right", "Left": "input", "Right": "right"},
    "velocity.dynamicreplace": {"Input": "input", "Expressions": "right"},
    "velocity.detourend": {"Left": "left", "Right": "right"},
    "velocity.expectequal": {"Expected": "expected", "Actual": "actual"},
    "velocity.spatialmatch": {"Targets": "target", "Universe": "universe"},
    "velocity.findnearest": {"Targets": "target", "Universe": "universe"},
    "velocity.controlcontainer": {"Control": "control"},
}

# Fallback anchor for a tool that has NO plain "output"/"input" port. Alteryx
# writes a bare "Output" for the first anchor of a multi-output tool — Block Until
# Done's first anchor arrives as "Output", and resolving that to a non-existent
# "output" port silently drops the connection at render time.
OUT_DEFAULT = {
    "velocity.filter": "true",
    "velocity.join": "join",
    "velocity.unique": "unique",
    "velocity.blockuntildone": "one",
    "velocity.detour": "left",
    "velocity.spatialmatch": "matched",
    "velocity.findnearest": "matched",
    "velocity.python": "output1",
    "velocity.r": "output1",
    "velocity.controlcontainer": "log",
}
IN_DEFAULT = {
    "velocity.join": "left",
    "velocity.detourend": "left",
    "velocity.expectequal": "expected",
}

# Alteryx Filter simple-mode operator -> Velocity Filter op.
FILTER_OP = {
    "=": "==", "==": "==", "!=": "!=", "<>": "!=",
    ">": ">", ">=": ">=", "<": "<", "<=": "<=",
    "IsNull": "is null", "IsNotNull": "not null",
    "IsEmpty": "is empty", "IsNotEmpty": "is not empty",
    "IsTrue": "is true", "IsFalse": "is false",
    "Contains": "contains", "DoesNotContain": "not contains",
}

# Alteryx Summarize action -> Velocity aggregate fn.
AGG_MAP = {
    "GroupBy": None,  # handled separately
    "Sum": "sum", "Avg": "avg", "Mean": "avg", "Count": "count",
    "CountDistinct": "countdistinct", "CountNonNull": "count",
    "Min": "min", "Max": "max", "First": "first", "Last": "last",
    "Median": "median", "StdDev": "stddev", "Var": "variance",
    "Concat": "concat", "CountNull": "countnull",
}

FIND_MODE = {"FindBeg": "beginning", "FindAny": "anypart", "FindWhole": "entire"}


def _txt(el: ET.Element | None, default: str = "") -> str:
    if el is None:
        return default
    return "".join(el.itertext()).strip() or default


def _bool(el: ET.Element | None, attr: str = "value", default: bool = False) -> bool:
    if el is None:
        return default
    v = (el.get(attr) or _txt(el) or "").strip().lower()
    return v in ("true", "1", "yes")


# ------------------------------------------------------------------- RTF ---

_RTF_ESC = {"par": "\n", "line": "\n", "tab": "\t", "lquote": "\u2018",
            "rquote": "\u2019", "ldblquote": "\u201c", "rdblquote": "\u201d",
            "endash": "\u2013", "emdash": "\u2014", "bullet": "\u2022"}


def _rtf_colors(rtf: str) -> list[str | None]:
    """Parse \\colortbl into a list indexed by \\cfN. Entry 0 is 'auto' (None)."""
    m = re.search(r"\{\\colortbl;?(.*?)\}", rtf, re.S)
    if not m:
        return [None]
    out: list[str | None] = [None]
    for chunk in m.group(1).split(";"):
        r = re.search(r"\\red(\d+)", chunk)
        g = re.search(r"\\green(\d+)", chunk)
        b = re.search(r"\\blue(\d+)", chunk)
        if r and g and b:
            out.append(f"#{int(r.group(1)):02x}{int(g.group(1)):02x}{int(b.group(1)):02x}")
        elif chunk.strip():
            out.append(None)
    return out


_PICTKEY = re.compile(r"<pictKey[^>]*>")
_PICTKEY_KEY = re.compile(r"<pictKey\s*(-?\d+)\s*>")

_ALIGN_RTF = {"ql": "left", "qc": "center", "qr": "right", "qj": "justify"}


def node_images(c: ET.Element) -> "dict[str, str]":
    """pictKey -> data: URI, from the Report Text tool's own <Images> table.

    RTF in a .yxmd does not inline picture bytes; it writes a `<pictKey N>` token
    and stores the base64 image alongside, keyed by N. Resolving that is what puts
    the signature stamp back in the D'Decor letter."""
    out: dict[str, str] = {}
    for im in c.findall(".//Images/Image"):
        key, fmt = im.get("key"), (im.get("Format") or "PNG").lower()
        data = "".join(im.itertext()).strip()
        if key and data:
            mime = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg",
                    "gif": "image/gif"}.get(fmt, "image/png")
            # Keep the authored pixel size — without it the picture renders at its
            # natural resolution and can push the letter onto a second page.
            out[key] = (f"data:{mime};base64,{data}", im.get("Width"), im.get("Height"))
    return out


def rtf_to_html(rtf: str, images: "dict[str, str] | None" = None) -> str:
    """Flatten RTF to HTML, keeping run-level formatting and [Field] placeholders.

    Report Text stores its content as RTF, and the D'Decor letters lean on that
    formatting — the customer name is bold + italic + underlined at 20pt. Reducing
    it to plain text (rtf_to_text) loses exactly the emphasis the letter is built
    around, so the report path uses this instead.
    """
    if not rtf or "\\rtf" not in rtf[:40]:
        return ""
    colors = _rtf_colors(rtf)
    s = rtf
    for grp in ("fonttbl", "colortbl", "stylesheet", "info", "generator", "pict"):
        s = re.sub(r"\{(?:\\\*)?\\" + grp + r"[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", "", s)

    st = {"b": False, "i": False, "u": False, "fs": None, "cf": 0}
    stack: list[dict] = []
    align = "left"
    paras: list[tuple[str, list]] = []      # (align, [(state, text), ...])
    runs: list[tuple[dict, str]] = []
    buf: list[str] = []

    def flush():
        if buf:
            runs.append((dict(st), "".join(buf)))
            buf.clear()

    def endpara():
        flush()
        paras.append((align, list(runs)))
        runs.clear()

    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", s[i:])
            if m:
                w, arg = m.group(1), m.group(2)
                if w == "par":
                    endpara()
                elif w in ("line",):
                    flush()
                    runs.append((dict(st), "\n"))
                elif w == "tab":
                    buf.append("\t")
                elif w == "pard":
                    flush()
                    st.update(b=False, i=False, u=False)
                    align = "left"
                elif w in _ALIGN_RTF:
                    align = _ALIGN_RTF[w]
                elif w == "b":
                    flush(); st["b"] = arg != "0"
                elif w == "i":
                    flush(); st["i"] = arg != "0"
                elif w == "ul":
                    flush(); st["u"] = True
                elif w in ("ulnone", "ul0"):
                    flush(); st["u"] = False
                elif w == "fs" and arg:
                    flush(); st["fs"] = int(arg) / 2.0     # half-points -> points
                elif w == "cf" and arg:
                    flush(); st["cf"] = int(arg)
                elif w == "u" and arg:
                    buf.append(chr(int(arg) % 65536))
                elif w in _RTF_ESC:
                    buf.append(_RTF_ESC[w])
                i += m.end()
                continue
            m = re.match(r"\\'([0-9a-fA-F]{2})", s[i:])
            if m:
                buf.append(bytes([int(m.group(1), 16)]).decode("cp1252", "replace"))
                i += m.end()
                continue
            if i + 1 < n and s[i + 1] in "\\{}":
                buf.append(s[i + 1])
                i += 2
                continue
            i += 1
            continue
        if c == "{":
            flush(); stack.append(dict(st)); i += 1; continue
        if c == "}":
            flush()
            if stack:
                st.update(stack.pop())
            i += 1
            continue
        buf.append(c)
        i += 1
    endpara()

    import html as _html
    out: list[str] = []
    for al, rl in paras:
        # RTF preambles (\viewkind\uc1\pard) and the closing group leave paragraphs
        # holding nothing but whitespace; they would render as blank lines.
        if not any(txt.strip() for _rs, txt in rl):
            continue
        rl = list(rl)
        while rl and not rl[0][1].strip():
            rl.pop(0)
        if rl:
            rl[0] = (rl[0][0], rl[0][1].lstrip("\n"))
        inner = []
        for rs, txt in rl:
            if not txt.strip("\n\t "):
                if txt:
                    inner.append(_html.escape(txt))
                continue
            css = []
            if rs["b"]:
                css.append("font-weight:700")
            if rs["i"]:
                css.append("font-style:italic")
            if rs["u"]:
                css.append("text-decoration:underline")
            if rs["fs"]:
                css.append(f"font-size:{rs['fs']:g}pt")
            col = colors[rs["cf"]] if 0 <= rs["cf"] < len(colors) else None
            if col:
                css.append(f"color:{col}")
            # A \pict group that was stripped leaves a `<pictKey N>` token behind.
            # Swap it for the picture the node carried; drop it when there is none.
            pieces, last = [], 0
            for m in _PICTKEY_KEY.finditer(txt):
                pieces.append(_html.escape(txt[last:m.start()]).replace("\n", "<br/>"))
                got = (images or {}).get(m.group(1))
                if got:
                    uri, w, h = got if isinstance(got, tuple) else (got, None, None)
                    dim = (f' width="{w}"' if w else "") + (f' height="{h}"' if h else "")
                    pieces.append(f'<img class="v-rtfimg" src="{uri}"{dim} alt=""/>')
                last = m.end()
            pieces.append(_html.escape(_PICTKEY.sub("", txt[last:])).replace("\n", "<br/>"))
            body = "".join(pieces)
            inner.append(f'<span style="{";".join(css)}">{body}</span>' if css else body)
        if not inner:
            continue
        sty = f' style="text-align:{al}"' if al != "left" else ""
        out.append(f"<p{sty}>{''.join(inner)}</p>")
    return "".join(out)


def rtf_to_text(rtf: str) -> str:
    """Flatten an RTF blob to plain text, keeping [Field] placeholders intact.

    Report Text tools store their content as RTF; Velocity's Text tool takes
    plain text with [Field] substitution, so the markup is what we drop.
    """
    if not rtf or "\\rtf" not in rtf[:40]:
        return (rtf or "").strip()
    s = rtf
    # Drop font/colour/stylesheet groups wholesale (they carry no display text).
    # The control word may be plain (`{\fonttbl`) or destination-marked (`{\*\fonttbl`),
    # and the group nests one level, e.g. {\fonttbl{\f0\fnil Barlow;}{\f1 Barlow Light;}}.
    for grp in ("fonttbl", "colortbl", "stylesheet", "info", "generator", "pict"):
        s = re.sub(r"\{(?:\\\*)?\\" + grp + r"[^{}]*(?:\{[^{}]*\}[^{}]*)*\}", "", s)
    out: list[str] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "\\":
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", s[i:])
            if m:
                word = m.group(1)
                if word in _RTF_ESC:
                    out.append(_RTF_ESC[word])
                elif word == "u" and m.group(2):          # \uNNNN unicode
                    out.append(chr(int(m.group(2)) % 65536))
                i += m.end()
                continue
            m = re.match(r"\\'([0-9a-fA-F]{2})", s[i:])    # \'hh byte escape
            if m:
                out.append(bytes([int(m.group(1), 16)]).decode("cp1252", "replace"))
                i += m.end()
                continue
            if i + 1 < n and s[i + 1] in "\\{}":
                out.append(s[i + 1])
                i += 2
                continue
            i += 1
            continue
        if c in "{}":
            i += 1
            continue
        out.append(c)
        i += 1
    text = "".join(out)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


# ------------------------------------------------------------ per-tool ------

def _vtype(t: "str | None") -> "str | None":
    """Alteryx field type -> Velocity type word. Only 'Float' needs care: it is a
    4-byte single, and Velocity's own 'float' means DOUBLE, so it becomes the
    explicit 'float32' (REAL) — the SM Weight sums round exactly like Designer's."""
    return "float32" if (t or "").strip() == "Float" else t


def _cfg_select(c: ET.Element) -> dict:
    """AlteryxSelect -> velocity.select grid (order / keep / rename / type)."""
    order: list[str] = []
    cols: dict[str, dict] = {}
    unknown = False
    for f in c.findall("./SelectFields/SelectField"):
        name = f.get("field") or ""
        if name.startswith("*"):          # *Unknown = "everything not listed"
            unknown = f.get("selected", "False").lower() == "true"
            continue
        order.append(name)
        entry: dict[str, Any] = {"keep": (f.get("selected", "True").lower() == "true")}
        if f.get("rename") and f.get("rename") != name:
            entry["rename"] = f.get("rename")
        if f.get("type"):
            entry["type"] = _vtype(f.get("type"))     # sqltype() understands Alteryx names
        cols[name] = entry
    oc = c.find("OrderChanged")
    return {"grid": {"order": order, "cols": cols}, "unknown": unknown,
            "orderChanged": (oc.get("value", "False").lower() == "true") if oc is not None else None}


def _cfg_filter(c: ET.Element) -> tuple[dict, list[str]]:
    mode = _txt(c.find("Mode"), "Simple")
    if mode.lower().startswith("custom"):
        return {"mode": "expression", "expression": _txt(c.find("Expression"))}, []
    simple = c.find("Simple")
    if simple is None:
        return {"mode": "expression", "expression": "TRUE"}, ["Filter had no Simple block"]
    raw_op = _txt(simple.find("Operator"), "=")
    op = FILTER_OP.get(raw_op)
    issues = []
    if op is None:
        op, = ("==",)
        issues.append(f"Filter operator {raw_op!r} is not supported; used '=='")
    return {"mode": "basic", "column": _txt(simple.find("Field")),
            "op": op, "value": _txt(simple.find("./Operands/Operand"))}, issues


# A quoted Windows / UNC path inside an expression: "C:\Users\...\Output\" or
# "\\server\share\...". Designer workflows build output file names this way.
_PATH_LIT = re.compile(r'"((?:[A-Za-z]:\\|\\\\)[^"]*)"')


def _strip_path_literal(expr: str) -> tuple[str, list[str]]:
    """Rewrite machine-path literals to the file NAME they end in.

    Velocity runs in the browser: there is no C:\\ to write to, and reports and
    attachments are delivered by file name (download / e-mail attachment). A
    literal that is only a folder prefix ("...\\Output\\" + [FileName] + ".pdf")
    becomes "" so the concatenation yields the bare name; a literal that ends in a
    file keeps just that file name. The originals are returned for the panel."""
    removed: list[str] = []

    def _sub(m: "re.Match[str]") -> str:
        lit = m.group(1)
        removed.append(lit)
        tail = lit.rstrip("\\").split("\\")[-1]
        keep = "" if lit.endswith("\\") else tail
        return '"' + keep.replace('"', '""') + '"'

    return _PATH_LIT.sub(_sub, expr), removed


def _cfg_dynamicrename(c: ET.Element) -> dict:
    """Designer's RenameMode + field list (ticked fields, *Unknown) -> Velocity config."""
    mode = {"formula": "formula", "add": "add", "remove": "remove", "firstrow": "firstrow",
            "rightinputmetadata": "rightmeta", "rightinputrows": "rightrows"}.get(
        _txt(c.find("RenameMode")).lower(), "formula")
    fields = c.findall("Fields/Field")
    on = [f.get("name", "") for f in fields if (f.get("selected") or "True").lower() != "false"]
    cfg: dict[str, Any] = {
        "mode": mode,
        "fields": [n for n in on if n != "*Unknown"],
        "known": [f.get("name", "") for f in fields if f.get("name") != "*Unknown"],
        "unknown": "*Unknown" in on,
        "expression": _txt(c.find("Expression")),
    }
    aff = c.find("AddPrefixSuffix") if mode == "add" else c.find("RemovePrefixSuffix")
    if aff is not None:
        cfg["affix"] = _txt(aff.find("Type")).lower() or "prefix"
        cfg["text"] = "".join(aff.find("Text").itertext()) if aff.find("Text") is not None else ""
    rows = c.find("NamesFromRows")
    if rows is not None:
        cfg["inputMode"] = _txt(rows.find("InputMode")).lower() or "positional"
        cfg["oldCol"] = _txt(rows.find("OldName"))
        cfg["newCol"] = _txt(rows.find("NewName"))
    return cfg


def _attr(e: "ET.Element | None", name: str) -> "str | None":
    return e.get(name) if e is not None else None


def _flag(c: ET.Element, tag: str) -> bool:
    e = c.find(tag)
    return e is not None and (e.get("value") or _txt(e)).lower() == "true"


def _cfg_test(c: ET.Element) -> dict:
    """One test per line, 'name | #1 | RecCountValue | 3' — the form the config panel edits."""
    lines = [" | ".join([_txt(t.find("Name")), _txt(t.find("Connection")), _txt(t.find("Type")),
                         "".join(t.find("Value").itertext()).strip() if t.find("Value") is not None else ""])
             for t in c.findall("Tests/Test")]
    return {"tests": "\n".join(lines), "dontReportSubsequent": _flag(c, "DontReportSubsequent")}


def _cfg_blobconvert(c: ET.Element) -> dict:
    to = _flag(c, "ToBlob")
    d = "to" if to else "from"
    return {"toBlob": to, "field": _txt(c.find(f"{d}_Field")), "mode": _txt(c.find(f"{d}_Mode")).lower(),
            "codePage": _txt(c.find(f"{d}_textCodePage")) or "65001"}


# Developer tools whose Designer XML maps 1:1 onto Velocity config keys.
DEV_CFG = {
    "velocity.dynamicreplace": lambda c: {
        "nameField": _txt(c.find("Field_FieldName")), "exprField": _txt(c.find("Field_Expression")),
        "valueField": _txt(c.find("Field_OutputValue")), "valueIsExpression": _flag(c, "ValueIsExpression"),
        "unmatched": _txt(c.find("Unmatched_Behavior")).lower() or "warn",
        "typeMode": _txt(c.find("FieldTypeMode")).lower() or "autofield",
        "outputType": _vtype(_attr(c.find("OutputFieldType"), "type")) or "string"},
    "velocity.detour": lambda c: {"right": _flag(c, "DetourRight")},
    "velocity.message": lambda c: {
        "when": _txt(c.find("When")) or "First", "filter": _txt(c.find("Filter")),
        "type": _txt(c.find("Type")) or "Message", "priority": _txt(c.find("Priority")) or "Normal",
        "transient": _flag(c, "Transient"), "expression": _txt(c.find("MessageExpression"))},
    "velocity.test": _cfg_test,
    "velocity.throttle": lambda c: {"perMinute": int(_txt(c.find("RecordsPerMinute")) or 60)},
    "velocity.blobconvert": _cfg_blobconvert,
    "velocity.datetimenow": lambda c: {
        "format": _txt(c.find("Value[@name='OutputFormat']")) or "yyyy-MM-dd",
        "language": _txt(c.find("Value[@name='Language']")) or "English"},
    "velocity.createpoints": lambda c: {
        "x": _attr(c.find("Fields"), "fieldX") or "", "y": _attr(c.find("Fields"), "fieldY") or "",
        "mode": _txt(c.find("Mode")) or "Double"},
    "velocity.distance": lambda c: {
        "source": _txt(c.find("SpatialObjSource")), "dest": _txt(c.find("SpatialObjDest")),
        "outputDistance": _flag(c, "OutputDistance"), "insideEdge": _flag(c, "DistToInsideEdge"),
        "cardinal": _flag(c, "OutputCardinalDirection"), "degrees": _flag(c, "OutputDirectionDegrees"),
        "units": _txt(c.find("OutputUnits")) or "Miles"},
    "velocity.spatialinfo": lambda c: {
        "field": _attr(c.find("SpatialObj"), "field") or "SpatialObj",
        "items": [i.get("name") for i in c.findall("SelectedItems/Item") if i.get("name")]},
    "velocity.buffer": lambda c: {
        "field": _txt(c.find("SpatialObjectField")), "includeSource": _flag(c, "IncludeSourceInOutput"),
        "generalize": _flag(c, "GeneralizeToOnePercent"),
        "sizeFromField": _txt(c.find("BufferSizeSource")).lower() == "fromfield",
        "size": float(_txt(c.find("BufferSizeSpecificValue")) or 1), "sizeField": _txt(c.find("BufferSizeField")),
        "units": _txt(c.find("Units")) or "Miles"},
    "velocity.tradearea": lambda c: {
        "field": _attr(c.find("SpatialObj"), "field") or "SpatialObj",
        "includeSource": (_attr(c.find("SpatialObj"), "includeOut") or "True").lower() == "true",
        "units": _attr(c.find("Units"), "units") or "Miles",
        "noOverlap": (_attr(c.find("Units"), "noOverlap") or "").lower() == "true",
        "radiusFromField": _flag(c, "Radius_FromField"), "radiusField": _txt(c.find("Radius_Field")),
        "radii": _txt(c.find("Radii"))},
    "velocity.polybuild": lambda c: {
        "field": _attr(c.find("SpatialObj"), "field") or "SpatialObj",
        "groupField": _attr(c.find("GroupField"), "field") or "",
        "sequenceField": _attr(c.find("SequenceField"), "field") or "",
        "buildType": _txt(c.find("BuildType")) or "SequencePolygon"},
    "velocity.polysplit": lambda c: {
        "field": _attr(c.find("SpatialObj"), "field") or "SpatialObj",
        "splitTo": _attr(c.find("SplitTo"), "type") or "Point"},
    "velocity.spatialmatch": lambda c: {
        "targetField": _attr(c.find("Target"), "SpatialObj") or "SpatialObj",
        "universeField": _attr(c.find("Universe"), "SpatialObj") or "SpatialObj",
        "method": _attr(c.find("Method"), "method") or "Intersects"},
    "velocity.findnearest": lambda c: {
        "targetField": _attr(c.find("Target"), "SpatialObj") or "SpatialObj",
        "universeField": _attr(c.find("Universe"), "SpatialObj") or "SpatialObj",
        "howMany": int(_attr(c.find("HowMany"), "value") or 1),
        "maxDistance": float(_attr(c.find("MaxDistance"), "value") or 0),
        "units": _txt(c.find("MaxDistanceUnits")) or "Miles", "ignore0": _flag(c, "Ignore0")},
    "velocity.generalize": lambda c: {
        "field": _txt(c.find("SpatialObjectField")), "includeSource": _flag(c, "IncludeSourceInOutput"),
        "threshold": float(_txt(c.find("Threshold")) or 1), "units": _txt(c.find("Units")) or "Miles"},
    "velocity.smooth": lambda c: {
        "field": _txt(c.find("SpatialObjectField")), "includeSource": _flag(c, "IncludeSourceInOutput"),
        "passes": int(_txt(c.find("Passes")) or 2), "maxRadius": float(_txt(c.find("MaximumRadius")) or 1),
        "units": _txt(c.find("Units")) or "Miles"},
    # A macro opened on its own: the Macro Input plays its template rows (Designer does the same).
    "velocity.macroinput": lambda c: {
        "csv": _cfg_textinput(c.find("TextInput/Configuration")) if c.find("TextInput/Configuration") is not None else "",
        "name": _txt(c.find("Name")) or "Macro Input"},
    "velocity.macrooutput": lambda c: {"name": _txt(c.find("Name")) or "Output"},
    "velocity.python": lambda c: {"script": "".join(c.find("productionModeScript").itertext())
                                  if c.find("productionModeScript") is not None else ""},
    "velocity.r": lambda c: {"script": "".join(c.find("RScript").itertext()) if c.find("RScript") is not None else ""},
    "velocity.runcommand": lambda c: {
        "command": _txt(c.find("ProgramName")), "arguments": _txt(c.find("Arguments")),
        "workingDir": _txt(c.find("WorkingDir")),
        "writeSource": _txt(c.find("OutputConfiguration/Configuration/File")),
        "readResults": _txt(c.find("InputConfiguration/Configuration/File"))},
    "velocity.download": lambda c: {
        "urlField": _txt(c.find("URLField")) or "URL", "outputMode": _txt(c.find("OutputMode")) or "String",
        "encodeUrls": _flag(c, "EncodeURLs"), "method": _txt(c.find("Payload/HTTPAction")) or "GET",
        "headers": [{"name": nv.get("name") or _txt(nv.find("Name")), "value": nv.get("value") or _txt(nv.find("Value"))}
                    for nv in c.findall("Headers/NameValues/*")],
        "headerFields": [f.get("name") for f in c.findall("Headers/Fields/Field")
                         if f.get("selected") == "True" and not (f.get("name") or "").startswith("*")],
        "bodyMode": {"compose": "compose", "field": "field", "fromfield": "field", "text": "text",
                     "fixed": "text"}.get(_txt(c.find("Payload/QueryStringBodyMode")).lower(), "compose"),
        "compose": [{"name": nv.get("name") or _txt(nv.find("Name")), "value": nv.get("value") or _txt(nv.find("Value"))}
                    for nv in c.findall("Payload/ComposeNameValues/*")],
        "composeFields": [f.get("name") for f in c.findall("Payload/ComposeFields/Field")
                          if f.get("selected") == "True" and not (f.get("name") or "").startswith("*")],
        "bodyField": _txt(c.find("Payload/QueryStringBodyField")), "bodyText": _txt(c.find("Payload/QueryStringBody"))},
    "velocity.apioutput": lambda c: {},
    "velocity.controlcontainer": lambda c: {"label": _txt(c.find("Caption"))},
    "velocity.bloboutput": lambda c: {
        "fileName": _txt(c.find("FileName")), "modify": _txt(c.find("ModifyMethod")) or "FileName",
        "nameField": _txt(c.find("ModifyFilename_Field")), "blobField": _txt(c.find("BlobField")) or "Blob"},
    "velocity.blobinput": lambda c: {
        "source": "", "sourcePath": _txt(c.find("FileName")),
        "file": re.split(r"[\\/]", _txt(c.find("FileName")))[-1],
        "field": _txt(c.find("ModifyFilename_Field")), "modify": _txt(c.find("ModifyMethod")) or "Path"},
    "velocity.spatialprocess": lambda c: {
        "field1": _attr(c.find("SpatialObjFields"), "field1") or "", "field2": _attr(c.find("SpatialObjFields"), "field2") or "",
        "action": _attr(c.find("Action"), "action") or "Combine",
        "noEmpty": (_attr(c.find("Action"), "noEmpty") or "").lower() == "true"},
    "velocity.makegrid": lambda c: {
        "field": _txt(c.find("SpatialObjIn")), "size": float(_attr(c.find("GridSize"), "value") or 1),
        "units": _txt(c.find("Units")) or "Miles", "perObject": _flag(c, "GridPerObject"),
        "clip": _flag(c, "ClipToPoly")},
}


def _cfg_formula(c: ET.Element) -> dict:
    out = []
    notes: list[str] = []
    for f in c.findall("./FormulaFields/FormulaField"):
        expr, removed = _strip_path_literal((f.get("expression") or "").replace("\\n", "\n"))
        target = f.get("field") or "NewField"
        notes += [f"[{target}] used the machine path {p!r}; Velocity keeps only the file name — "
                  f"outputs download in the browser." for p in removed]
        out.append({
            "target": target,
            "expression": expr,
            "type": _vtype(f.get("type")) or "auto",
            "enabled": (f.get("enabled", "true").lower() != "false"),
        })
    if not out:  # single-formula (older) layout
        expr, removed = _strip_path_literal(_txt(c.find("Expression")))
        notes += [f"used the machine path {p!r}; only the file name is kept." for p in removed]
        out.append({"target": _txt(c.find("FormulaField")) or "NewField",
                    "expression": expr, "type": "auto", "enabled": True})
    cfg: dict[str, Any] = {"formulas": out}
    if notes:
        cfg["importNotes"] = notes
    return cfg


def _cfg_findreplace(c: ET.Element) -> dict:
    append = [f.get("field") for f in c.findall("./ReplaceAppendFields/Field") if f.get("field")]
    mode = _txt(c.find("ReplaceMode"), "Append").lower()
    return {
        "field": _txt(c.find("FieldFind")),
        "findValue": _txt(c.find("FieldSearch")),
        "matchMode": FIND_MODE.get(_txt(c.find("FindMode"), "FindWhole"), "entire"),
        # Alteryx stores the NEGATIVE ("NoCase=False" means case-sensitive).
        "caseInsensitive": _bool(c.find("NoCase")),
        "wholeWord": _bool(c.find("MatchWholeWord")),
        "mode": "append" if mode.startswith("append") else "replace",
        "replaceField": _txt(c.find("ReplaceFoundField")),
        "multiFound": _bool(c.find("ReplaceMultipleFound")),
        "appendFields": ",".join(append),
    }


def _cfg_summarize(c: ET.Element) -> tuple[dict, list[str]]:
    group, aggs, issues = [], [], []
    for f in c.findall("./SummarizeFields/SummarizeField"):
        field, action = f.get("field") or "", f.get("action") or ""
        rename = f.get("rename") or field
        if action == "GroupBy":
            group.append(field)
            continue
        fn = AGG_MAP.get(action)
        if fn is None:
            issues.append(f"Summarize action {action!r} on {field!r} is not supported")
            continue
        a: dict[str, Any] = {"column": field, "fn": fn, "as": rename}
        sep = f.find("Separator")
        if sep is not None:
            a["sep"] = _txt(sep, ",")
        aggs.append(a)
    return {"groupBy": group, "aggs": aggs}, issues


def _cfg_join(c: ET.Element) -> dict:
    left = right = ""
    for ji in c.findall("JoinInfo"):
        fields = [f.get("field") for f in ji.findall("Field")]
        if ji.get("connection") == "Left":
            left = fields[0] if fields else ""
        elif ji.get("connection") == "Right":
            right = fields[0] if fields else ""
    by_pos = _bool(c.find("JoinByRecPos"))
    return {"mode": "position" if by_pos else "fields",
            "leftKey": left, "rightKey": right or left}


def _cfg_joinmulti(c: ET.Element) -> dict:
    """Join Multiple joins each input BY ITS OWN field list — connection #1 may
    join on 'Input_#1_Cust ID' while #2 joins on 'Cust ID'. Collapsing them into
    one shared name broke every join whose inputs named the key differently."""
    per: list[tuple[int, list[str]]] = []
    for ji in c.findall("./JoinFields/JoinInfo"):
        conn = (ji.get("connection") or "#1").lstrip("#")
        try:
            n = int(conn)
        except ValueError:
            n = len(per) + 1
        fields = [f.get("field") or f.get("name") for f in ji.findall("Field")]
        per.append((n, [f for f in fields if f]))
    per.sort(key=lambda t: t[0])
    keys_by_input = [f for _n, f in per]
    # Join Multiple also carries an embedded field SELECT/RENAME list (Input_#N_
    # names), e.g. Input_#1_Layout -> SALES1. Downstream Layouts reference the
    # RENAMED names, so dropping this silently deleted whole report sections.
    renames: dict[str, str] = {}
    drops: list[str] = []
    unknown_keep = True
    for sf in c.findall(".//SelectFields/SelectField"):
        fld = sf.get("field") or ""
        if fld == "*Unknown":
            unknown_keep = sf.get("selected", "True").lower() != "false"
            continue
        if not fld:
            continue
        if sf.get("selected", "True").lower() == "false":
            drops.append(fld)
        elif sf.get("rename") and sf.get("rename") != fld:
            renames[fld] = sf.get("rename")
    cfg = {"mode": "position" if _bool(c.find("JoinByRecPos")) else "fields",
           "keysByInput": keys_by_input,
           "keys": keys_by_input[0] if keys_by_input else [],
           "innerOnly": _bool(c.find("OutputJoinOnly"))}
    if renames:
        cfg["renames"] = renames
    if drops:
        cfg["drops"] = drops
    if not unknown_keep:
        cfg["unknownKeep"] = False
    return cfg


def _cfg_arrange(c: ET.Element) -> tuple[dict, list[str]]:
    """Arrange: the output grid has TEXT columns (authored row labels) and COMBOBOX
    columns (the field picked for each row). The description shown against each row
    is the authored label, not the field name — 'April to June, 2025', not
    'Combined LY'."""
    # KeyFields spell the column as name= in some Designer versions, field= in
    # others — the Performa workflow uses name= and lost its Cust ID key.
    keys = [f.get("field") or f.get("name")
            for f in c.findall("./KeyFields/*")
            if (f.get("field") or f.get("name"))]
    cols = c.findall("./OutputFields/Columns/Column")
    headers = [col.get("name") or "" for col in cols]
    kinds = [(col.get("type") or "combobox").lower() for col in cols]
    grid = [[_txt(cell) for cell in row.findall("c")]
            for row in c.findall("./OutputFields/Data/r")]

    label_ix = next((i for i, k in enumerate(kinds) if k == "text"), None)
    value_ix = [i for i, k in enumerate(kinds) if k != "text"]

    def cell(row: list, i: int) -> str:
        v = row[i] if i < len(row) else ""
        return "" if v == "[none]" else v

    cfg: dict[str, Any] = {"keys": keys}
    if label_ix is not None:
        cfg["descHeader"] = headers[label_ix] or "Description"
        labels = [cell(r, label_ix) for r in grid]
    else:
        cfg["descHeader"] = "Description"
        labels = []

    sets = [[cell(r, i) for r in grid] for i in value_ix]
    # A row with no field selected contributes nothing.
    keep = [j for j in range(len(grid)) if any(s[j] for s in sets)] if sets else []
    if sets:
        cfg["fields"] = [sets[0][j] for j in keep]
        cfg["header"] = headers[value_ix[0]] if value_ix else "Value"
    # Column sets beyond the first two are carried as extra value columns.
    for n in range(1, len(sets)):
        suffix = "2" if n == 1 else str(n + 1)
        cfg[f"fields{suffix}"] = [sets[n][j] for j in keep]
        cfg[f"header{suffix}"] = headers[value_ix[n]]
    if labels and any(labels):
        cfg["labels"] = [labels[j] for j in keep]
        cfg["descMode"] = "labels"
    else:
        cfg["descMode"] = "fieldnames"

    return cfg, []


def _cfg_email(c: ET.Element) -> dict:
    """Alteryx Email tool. Every address/subject/body slot is either a literal or
    a FIELD of the record (XIsField). Attachments too: 'Value is field' means the
    file named in that column is attached — Designer read it off disk, Velocity
    reads it from an uploaded letters folder — so that import lands in the
    'file named in a column' mode, one email per record, pre-wired."""
    def slot(tag: str, flag: str) -> tuple[str, bool]:
        return _txt(c.find(tag)).strip(), _bool(c.find(flag))

    to, to_f = slot("To", "ToIsField")
    cc, cc_f = slot("Cc", "CcIsField")
    bcc, bcc_f = slot("Bcc", "BccIsField")
    subj, subj_f = slot("Subject", "SubjectIsField")
    body, body_f = slot("Body", "BodyIsField")
    frm, frm_f = slot("From", "FromIsField")
    atts = [(_txt(a.find("Value")).strip(), _bool(a.find("ValueIsField")))
            for a in c.findall("./Attachments/Attachment")]
    atts = [a for a in atts if a[0]]
    notes: list[str] = []
    cfg: dict[str, Any] = {
        "fromAddr": "" if frm_f else frm,
        "smtpUser": _txt(c.find("UserName")),
        "subject": f"[{subj}]" if subj_f else subj,
    }
    if frm_f:
        notes.append(f"Designer took the From address from field {frm!r}; Velocity sends from one "
                     f"address — set it in From (or VELOCITY_SMTP_FROM).")
    if to_f:
        cfg["toField"] = to
    else:
        cfg["to"] = to
    if cc:
        cfg["ccField" if cc_f else "cc"] = cc
    if bcc:
        cfg["bccField" if bcc_f else "bcc"] = bcc
    field_att = next((v for v, is_f in atts if is_f), None)
    if field_att:
        # attach the file named in a column -> letters folder + column, per record
        cfg.update({"attachMode": "column", "attachField": field_att, "perRecord": True,
                    "onMissing": "block", "mode": "pergroup" if to_f else "single"})
        notes.append(f"Designer attached the file whose path is in {field_att!r} from disk. Upload that "
                     f"folder of letters once (Letters folder) and Velocity attaches each record's file by name.")
    else:
        cfg.update({"attachMode": "render", "mode": "pergroup" if to_f else "single",
                    "attachReport": bool(atts), "attachFormat": "pdf"})
        if to_f:
            cfg["groupBy"] = to        # one message per distinct recipient
        for v, _f in atts:
            notes.append(f"Designer attached the fixed file {v!r} from disk; Velocity attaches the rendered report instead.")
    if body_f:
        cfg["bodyField"] = body     # informational: the body is the Report Text wired in
    if notes:
        cfg["importNotes"] = notes
    return cfg


_ALIGN = {"L": "left", "C": "center", "R": "right",
          "Left": "left", "Center": "center", "Right": "right"}


def _cfg_table(c: ET.Element) -> tuple[dict, list[str]]:
    """PortfolioComposerTable -> velocity.table: per-column configuration + the
    Style Rules (column rules, row rules, and their override flag)."""
    issues: list[str] = []
    cols: list[dict] = []
    for f in c.findall("./TableFields/Field"):
        name = f.get("field") or f.get("name") or ""
        if not name or name.startswith("*"):
            continue
        if f.get("selected", "True").lower() == "false":
            continue
        col: dict[str, Any] = {"field": name}
        if f.get("rename") and f.get("rename") != name:
            col["rename"] = f.get("rename")
        if f.get("Width"):
            col["width"] = f.get("Width")
        if f.get("Alignment"):
            col["align"] = _ALIGN.get(f.get("Alignment"), f.get("Alignment", "").lower())
        # Number format. Alteryx Report Table writes `Places` (decimal places) and
        # `Postfix`/`Prefix` (NOT DecimalPlaces/Suffix — that mismatch dropped all
        # numeric formatting, so cells rendered as raw floats). A formatted numeric
        # column also gets thousands grouping, which is Alteryx's default.
        places = f.get("Places")
        if places is None or places == "":
            places = f.get("DecimalPlaces")
        if places is not None and places != "":
            col["decimals"] = places
            col["thousands"] = True
        if f.get("Prefix"):
            col["prefix"] = f.get("Prefix")
        post = f.get("Postfix") or f.get("Suffix")
        if post:
            col["suffix"] = post
        cols.append(col)

    rules: list[dict] = []
    for r in c.findall("./StyleRules/Rule"):
        test_raw = _txt(r.find("Test"), "Always")
        test = {"always": "always", "simple": "when", "formula": "formula"}.get(
            test_raw.lower(), "always")
        formula = _txt(r.find("Formula")) if test == "formula" else ""
        st = r.find("Style")
        style: dict[str, Any] = {}
        if st is not None:
            for attr, key in (("BackColor", "backColor"), ("TextColor", "textColor"),
                              ("Font", "font"), ("Size", "size")):
                if st.get(attr):
                    style[key] = st.get(attr)
            if st.get("Justification"):
                style["align"] = _ALIGN.get(st.get("Justification"), None)
            raw = (st.get("Formula") or "").strip()
            # A formula style is an Alteryx expression returning CSS. A bare quoted
            # literal (the common case, e.g. "color: red;") is used as-is; anything
            # computed per cell needs the expression engine and is reported instead.
            if raw:
                if len(raw) >= 2 and raw[0] == raw[-1] == '"':
                    style["css"] = raw[1:-1]
                else:
                    issues.append(f"Table style rule {_txt(r.find('PrettyName'), '(unnamed)')!r} "
                                  f"has a computed formula style ({raw[:40]}) which is not "
                                  f"evaluated; its basic styles still apply.")
        apply_to = _txt(r.find("ApplyTo"), "Data").lower()
        rules.append({
            "name": _txt(r.find("PrettyName")),
            "field": _txt(r.find("Field")),
            "row": _bool(r.find("RowRule")),
            "override": _bool(r.find("HighPrecedence")),
            "test": test,
            "formula": formula,
            "var": _txt(r.find("SimpleVar")),
            "op": _txt(r.find("SimpleOp"), "=="),
            "const": _txt(r.find("SimpleConst")),
            "scope": {"data": "data", "header": "header",
                      "headeranddata": "both", "both": "both"}.get(apply_to, "data"),
            "style": style,
        })

    cfg: dict[str, Any] = {"title": "", "columns": cols, "rules": rules,
                           "outputField": _txt(c.find("Output")) or "Table",
                           "showHeader": _bool(c.find("ShowHeader"), default=True),
                           "width": _txt(c.find("Width"), "100%")}
    gb = [f.get("field") or f.get("name") for f in c.findall("./GroupingFields/Field")
          if (f.get("field") or f.get("name"))]
    if gb:
        cfg["groupBy"] = gb[0]
        cfg["groupFields"] = gb          # the table's data-plane output columns
    if _txt(c.find("TableMode"), "Basic").lower() in ("pivot", "crosstab"):
        cfg["mode"] = "pivot"
    if _bool(c.find("ShowBarGraph")):
        cfg["barGraph"] = True
        bars = [f.get("field") or f.get("name") for f in c.findall("./TableFields/Field")
                if (f.get("BarGraph") or "").lower() == "true"]
        if bars:
            cfg["barColumns"] = bars
    return cfg, issues


def _cfg_layout(c: ET.Element) -> tuple[dict, list[str]]:
    """PortfolioComposerLayout -> velocity.layout.

    Covers the documented surface: orientation, the per-snippet grid (which fields
    are laid out, in what order, at what width and alignment), separator, border,
    padding and layout width. Grouping modes other than per-record are reported
    rather than silently mis-rendered."""
    issues: list[str] = []
    ori = _txt(c.find("Orientation"), "V").upper()
    cfg: dict[str, Any] = {
        "orientation": "horizontal" if ori.startswith("H") else "vertical",
        "preserveFields": _bool(c.find("PreserveSourceFields")),
    }
    width = _txt(c.find("Width"))
    if width and width != "100%":
        cfg["width"] = width
    pad = _txt(c.find("Padding"))
    if pad and pad != "0":
        cfg["padding"] = pad

    sepstyle = c.find("SeparatorStyle")
    if sepstyle is not None and (sepstyle.get("Enabled") or "").lower() == "true":
        cfg["separator"] = "line"
        cfg["separatorColor"] = sepstyle.get("Color") or "#000000"
        cfg["separatorWidth"] = sepstyle.get("Width") or "1"
    border = c.find("BorderStyle")
    if border is not None and (border.get("Enabled") or "").lower() == "true":
        cfg["border"] = {"color": border.get("Color") or "#000000",
                         "width": border.get("Width") or "1"}

    cells = []
    for f in c.findall("./LayoutFields/Field"):
        name = f.get("name") or f.get("field") or ""
        if not name or f.get("selected", "True").lower() == "false":
            continue
        cell: dict[str, Any] = {"field": name}
        if f.get("Alignment"):
            cell["align"] = _ALIGN.get(f.get("Alignment"), f.get("Alignment", "").lower())
        if f.get("VAlignment"):
            cell["valign"] = f.get("VAlignment", "").lower()
        if f.get("Width"):
            cell["width"] = f.get("Width")
        if f.get("FillColor"):
            cell["fill"] = f.get("FillColor")
        cells.append(cell)
    if cells:
        cfg["cells"] = cells

    # 'Vertical with Section Breaks' puts each snippet on its own page.
    if _txt(c.find("Separator"), "").lower() in ("sectionbreak", "section", "sectionbreaks"):
        cfg["separator"] = "sectionbreak"
    if _bool(c.find("MergeIntoTable")):
        cfg["mergeIntoTable"] = True

    mode = _txt(c.find("GroupingMode"), "PerRecord").lower()
    cfg["mode"] = {"perrecord": "perrecord", "pergroup": "pergroup",
                   "allrecords": "combined", "combined": "combined"}.get(mode, "perrecord")
    return cfg, issues


def _cfg_render(c: ET.Element) -> dict:
    """Render tool: grouping plus the page setup. Alteryx stores PaperType in
    points (Letter = 612x792, default margins 36pt), which @page takes as-is."""
    cfg: dict[str, Any] = {"title": "", "groupBy": _txt(c.find("GroupField"))}
    pt = c.find("PaperType")
    if pt is not None:
        for attr, key in (("Width", "paperWidth"), ("Height", "paperHeight"),
                          ("Top", "marginTop"), ("Right", "marginRight"),
                          ("Bottom", "marginBottom"), ("Left", "marginLeft")):
            if pt.get(attr):
                cfg[key] = pt.get(attr)
    cfg["orientation"] = "portrait" if _bool(c.find("PortraitMode"), default=True) else "landscape"
    # Header/footer are page furniture: the Render tool switches them on or off for
    # the whole document and sets how far in from the paper edge they sit.
    if c.find("ShowHeader") is not None:
        cfg["showHeader"] = _bool(c.find("ShowHeader"))
    if c.find("ShowFooter") is not None:
        cfg["showFooter"] = _bool(c.find("ShowFooter"))
    for tag in ("HeaderFooterDistance", "HeaderFooterEdgeDistance"):
        if _txt(c.find(tag)):
            cfg["headerFooterDistance"] = _txt(c.find(tag))
            break
    fm = _txt(c.find("FilenameModifier"))
    if fm:
        cfg["filenameMode"] = fm
    # Alteryx renders the DataField snippet ONCE PER RECORD, one after another;
    # GroupField only decides which FILE those letters land in. A file holding six
    # dealers therefore holds six complete letters, not one merged document.
    df = _txt(c.find("DataField"))
    if df:
        cfg["dataField"] = df
        cfg["perRecord"] = True
    sep = _txt(c.find("Separator"))
    if sep:
        # Continuous = each record's report starts on a fresh page (Designer's default)
        cfg["recordSeparator"] = "page" if sep.lower() in ("continuous", "page", "pagebreak") else "none"
    # Designer wrote to a path on the author's machine. In the browser the report
    # is a download, so keep the file NAME as the download name and remember the
    # original path for the panel.
    out_file = _txt(c.find("OutputFile"))
    if out_file:
        cfg["outputName"] = out_file.rstrip("\\/").split("\\")[-1].split("/")[-1]
        cfg["originalPath"] = out_file
        cfg["importNotes"] = [f"Designer saved this report to {out_file!r}. Velocity downloads it "
                              f"in the browser as {cfg['outputName']!r} (one file per group in a zip)."]
    return cfg


def _cfg_input(c: ET.Element) -> dict:
    f = c.find("File")
    path = _txt(f)
    sheet = ""
    if "|||" in path:                    # "C:\book.xlsx|||`Sheet1$`"
        path, sheet = path.split("|||", 1)
        sheet = sheet.strip("`$ ")
    opts = c.find("FormatSpecificOptions")
    cfg: dict[str, Any] = {"source": "", "sourcePath": path}
    if sheet:
        cfg["sheet"] = sheet
    if opts is not None:
        # Alteryx stores the inverse: FirstRowData=False means row 1 IS the header.
        frd = opts.find("FirstRowData")
        if frd is not None:
            cfg["firstRowHeader"] = not _bool(frd, "value", False) and _txt(frd).lower() != "true"
        line = _txt(opts.find("ImportLine"))
        if line.isdigit():
            cfg["startLine"] = int(line)
    lim = (f.get("RecordLimit") or "").strip() if f is not None else ""
    if lim.isdigit():
        cfg["limit"] = int(lim)
    return cfg


# ----------------------------------------------------------------- import ---

_DATE_FMT = {
    "month, yyyy": "%B, %Y", "mmmm yyyy": "%B %Y", "mm/dd/yyyy": "%m/%d/%Y",
    "dd/mm/yyyy": "%d/%m/%Y", "yyyy-mm-dd": "%Y-%m-%d", "mmm dd, yyyy": "%b %d, %Y",
}


def _header_macro(c: ET.Element) -> "tuple[dict, list[str]] | None":
    """Detect Alteryx's stock Header macro from its control parameters.

    It carries HeaderText / IncludeDate / DateFormat / IncludeImage / ImageFile,
    which is exactly a report header band — so it maps onto a native
    Header/Footer tool instead of becoming an opaque placeholder."""
    vals = {v.get("name"): _txt(v) for v in c.findall(".//Value") if v.get("name")}
    if "HeaderText" not in vals and "IncludeDate" not in vals:
        return None
    issues: list[str] = []
    cfg: dict[str, Any] = {"header": vals.get("HeaderText", "")}
    if vals.get("IncludeDate", "").lower() == "true":
        raw = vals.get("DateFormat", "Month, yyyy")
        fmt = _DATE_FMT.get(raw.strip().lower())
        if fmt is None:
            fmt = "%B, %Y"
            issues.append(f"header date format {raw!r} is not recognised; used 'Month, yyyy'")
        cfg["dateFormat"] = fmt
    if vals.get("IncludeImage", "").lower() == "true":
        path = vals.get("ImageFile", "")
        if path:
            cfg["logoPath"] = path
            issues.append(f"header logo {path.split(chr(92))[-1]!r} is a file on the Designer "
                          f"machine; pick it in the import panel to restore it.")
        elif vals.get("AlteryxLogo", "").lower() == "true":
            issues.append("header uses the Alteryx logo, which is not carried over.")
    return cfg, issues


class UnsafeDocument(ValueError):
    """The document carries a construct we refuse to parse."""


def convert(xml_bytes: bytes | str, macros: "dict[str, bytes] | None" = None) -> dict:
    """Parse a .yxmd document into
    {nodes, edges, issues, unresolvedInputs, placeholders}.

    `macros` maps a .yxmc filename to its bytes. A macro whose definition is
    supplied is inlined into the graph; one that is not stays a pass-through
    placeholder, since a .yxmd stores only the macro's NAME, never its body."""
    raw = xml_bytes if isinstance(xml_bytes, bytes) else xml_bytes.encode()
    # Refuse any DTD. A Designer workflow never declares one, whereas an internal
    # DTD is how entity-expansion bombs ("billion laughs") and external-entity file
    # reads are delivered — and this parser sits behind a file-upload endpoint.
    if re.search(rb"<!DOCTYPE", raw[:4096], re.IGNORECASE):
        raise UnsafeDocument(
            "This file declares a DTD, which Alteryx workflows never do. "
            "Refusing to parse it.")
    root = ET.fromstring(raw)
    nodes: list[dict] = []
    edges: list[dict] = []
    issues: list[str] = []
    unresolved: list[dict] = []
    placeholders: list[dict] = []
    unresolved_macros: list[dict] = []
    pending_macros: list[tuple] = []
    tool_of: dict[str, str] = {}

    for n in root.iter("Node"):
        nid = n.get("ToolID") or ""
        gs = n.find("GuiSettings")
        plugin = (gs.get("Plugin") if gs is not None else None) or ""
        short = plugin.split(".")[-1] if plugin else ""
        pos = n.find("./GuiSettings/Position")
        # Resolve the canvas position ONCE, so every branch below — including the
        # macro and placeholder paths — emits a node the canvas can place. Velocity's
        # WorkflowNode carries flat x/y; a nested {position:{x,y}} reads as undefined
        # and renders at NaN.
        try:
            nx = float(pos.get("x", 0)) if pos is not None else 0.0
            ny = float(pos.get("y", 0)) if pos is not None else 0.0
        except (TypeError, ValueError):
            nx = ny = 0.0
        props = n.find("Properties")
        c = props.find("Configuration") if props is not None else None
        if c is None:
            c = ET.Element("Configuration")

        # A tool we cannot translate becomes a PLACEHOLDER rather than being dropped.
        # Dropping it would delete its edges too, orphaning everything downstream and
        # turning one unsupported step into a dead half-workflow. As a placeholder the
        # graph stays whole: every other branch still compiles, and a pass-through
        # placeholder even lets the chain through it keep running.
        if not short:
            eng = n.find("EngineSettings")
            macro = (eng.get("Macro") if eng is not None else "") or ""
            # The stock Header macro is just a title + date + logo band, which
            # Velocity renders natively — recognise it by its control parameters
            # rather than dropping a whole report banner on the floor.
            hdr = _header_macro(c)
            if hdr is not None:
                hcfg, hiss = hdr
                issues += [f"Tool {nid}: {m}" for m in hiss]
                nodes.append({"id": nid, "toolId": "velocity.headerfooter", "config": hcfg,
                              "x": nx, "y": ny})
                tool_of[nid] = "velocity.headerfooter"
                if hcfg.get("logoPath"):
                    unresolved.append({"nodeId": nid, "path": hcfg["logoPath"],
                                       "sheet": "", "kind": "image"})
                continue
            if re.sub(r"\.yxmc$", "", macro.split("\\")[-1], flags=re.I).lower() == "base64_encoder":
                # The stock Base64 Encoder macro runs natively (same output, padding quirk included).
                fmap = "".join(v.itertext()) if (v := c.find("Value[@name='Input.Macro Input']")) is not None else ""
                m = re.search(r"^Text=(.*)$", fmap, re.M)
                nodes.append({"id": nid, "toolId": "velocity.base64", "x": nx, "y": ny,
                              "config": {"field": m.group(1).strip() if m else ""}})
                tool_of[nid] = "velocity.base64"
                continue
            label = f"the macro {macro}" if macro else "an embedded macro"
            body =(macros or {}).get(macro) or (macros or {}).get(macro.split("\\")[-1])
            if body:
                pending_macros.append((nid, macro, body))
                nodes.append({"id": nid, "toolId": "velocity.macro",
                              "config": {"macro": macro}, "x": nx, "y": ny})
                tool_of[nid] = "velocity.macro"
                continue
            issues.append(f"Tool {nid}: {label} was not imported — a .yxmd stores only "
                          f"the macro's name, so supply {macro or 'the .yxmc'} alongside "
                          f"the workflow to inline it. Pass-through placeholder for now.")
            nodes.append({"id": nid, "toolId": "velocity.placeholder",
                          "config": {"originalTool": label, "originalPlugin": macro},
                          "x": nx, "y": ny})
            tool_of[nid] = "velocity.placeholder"
            placeholders.append({"nodeId": nid, "originalTool": macro or "(embedded macro)"})
            unresolved_macros.append({"nodeId": nid, "macro": macro or "(embedded macro)",
                                      "label": label})
            continue

        tool = TOOL_MAP.get(short)
        if tool is None:
            issues.append(f"Tool {nid}: {short} has no Velocity equivalent. It is a "
                          f"pass-through placeholder — the rest of the workflow is intact.")
            nodes.append({"id": nid, "toolId": "velocity.placeholder",
                          "config": {"originalTool": short, "originalPlugin": plugin},
                          "x": nx, "y": ny})
            tool_of[nid] = "velocity.placeholder"
            placeholders.append({"nodeId": nid, "originalTool": short})
            continue

        try:
            cfg, tool = _build_config(tool, short, plugin, c, nid, issues, unresolved, pos)
        except Exception as e:  # noqa: BLE001
            # A config we cannot read is contained to its own node: the tool becomes a
            # pass-through placeholder and the import keeps going. One corrupt tool
            # must never cost the user the other 120.
            issues.append(f"Tool {nid}: could not read the {short} configuration "
                          f"({type(e).__name__}: {e}). Imported as a pass-through "
                          f"placeholder.")
            tool, cfg = "velocity.placeholder", {"originalTool": short, "originalPlugin": plugin}
            placeholders.append({"nodeId": nid, "originalTool": short})

        node: dict[str, Any] = {"id": nid, "toolId": tool, "config": cfg, "x": nx, "y": ny}
        nodes.append(node)
        tool_of[nid] = tool

    for conn in root.iter("Connection"):
        o, i = conn.find("Origin"), conn.find("Destination")
        if o is None or i is None:
            continue
        s, t = o.get("ToolID"), i.get("ToolID")
        if s not in tool_of or t not in tool_of:
            continue                     # an endpoint was outside this document
        st, tt = tool_of[s], tool_of[t]
        sa = (OUT_ANCHOR.get(st, {}).get(o.get("Connection") or "Output")
              or OUT_DEFAULT.get(st, "output"))
        ta = (IN_ANCHOR.get(tt, {}).get(i.get("Connection") or "Input")
              or IN_DEFAULT.get(tt, "input"))
        # Velocity's WorkflowEdge carries an id; without one React Flow keys the
        # edge list by index and warns about duplicates, and parallel connections
        # between the same pair collide.
        edges.append({"id": f"e{len(edges)}_{s}_{sa}_{t}_{ta}",
                      "source": s, "target": t, "sourceAnchor": sa, "targetAnchor": ta,
                      **({"wireless": True} if (conn.get("Wireless") or "").lower() == "true" else {}),
                      **({"name": conn.get("name")} if conn.get("name") else {})})

    # A DISABLED tool container switches off every tool inside it. Alteryx simply
    # does not run those, so importing them as live would make Velocity execute
    # steps the original workflow skips — a correctness difference, not cosmetics.
    disabled_kids: set[str] = set()
    for cont in root.iter("Node"):
        gs = cont.find("GuiSettings")
        if not (gs is not None and (gs.get("Plugin") or "").endswith(("ToolContainer", "ControlContainer"))):
            continue
        cc = cont.find("./Properties/Configuration")
        if cc is None or not _bool(cc.find("Disabled")):
            continue
        kids = cont.find("./ChildNodes")
        ids_ = [k.get("ToolID") for k in (kids or []) if k.get("ToolID")]
        disabled_kids.update(i for i in ids_ if i)
        issues.append(f"Tool {cont.get('ToolID')}: container "
                      f"{_txt(cc.find('Caption')) or '(unnamed)'!r} is DISABLED; its "
                      f"{len(ids_)} tools are imported switched off, because Alteryx "
                      f"does not run them either.")
    if disabled_kids:
        for nd in nodes:
            if nd["id"] in disabled_kids:
                nd.setdefault("config", {})["disabled"] = True
    cc_of: dict[str, str] = {}
    for cont in root.iter("Node"):
        gs = cont.find("GuiSettings")
        if gs is None or not (gs.get("Plugin") or "").endswith("ControlContainer"):
            continue
        for kid in cont.findall("./ChildNodes/Node"):  # nearest container wins (inner ones set later)
            if kid.get("ToolID"):
                cc_of[kid.get("ToolID")] = cont.get("ToolID")
    for nd in nodes:
        if nd["id"] in cc_of:
            nd.setdefault("config", {})["controlContainer"] = cc_of[nd["id"]]

    # Inline every macro whose .yxmc the caller supplied. Done after the graph is
    # complete so the splice can see the macro node's real neighbours.
    if pending_macros:
        from . import macros as _macros
        for nid, name, body_xml in pending_macros:
            try:
                body = _macros.inline(nid, body_xml, lambda x: convert(x, macros))
            except ET.ParseError as e:
                issues.append(f"Tool {nid}: {name} is not a readable macro ({e}).")
                continue
            issues += body["issues"]
            unresolved += body["unresolvedInputs"]
            placeholders += body["placeholders"]
            if body["kind"] == "batch":
                # A batch macro cannot be spliced statically: it runs once per
                # control value, which is data. Keep the body for run-time
                # expansion (see macros.expand_batches).
                ctrl_in = [e for e in edges
                           if e["target"] == nid and e.get("targetAnchor") == "control"]
                node = next(n for n in nodes if n["id"] == nid)
                node["toolId"] = "velocity.batchmacro"
                out_id = (body["roles"].get("output") or [None])[0]
                producers = [e["source"] for e in body["edges"] if e["target"] == out_id]
                in_id = (body["roles"].get("input") or [None])[0]
                boundary = set(sum(body["roles"].values(), []))
                # The body runs between the macro's boundary tools; record where the
                # caller's records enter it so each iteration can be re-wired.
                entries = [{"target": e["target"], "targetAnchor": e["targetAnchor"]}
                           for e in body["edges"] if e["source"] == in_id]
                data_in = [e for e in edges
                           if e["target"] == nid and e.get("targetAnchor") != "control"]
                node["config"] = {
                    "macro": name,
                    "bodyNodes": [n for n in body["nodes"] if n["id"] not in boundary],
                    "bodyEdges": [e for e in body["edges"]
                                  if e["source"] not in boundary and e["target"] not in boundary],
                    "entries": entries,
                    "dataFrom": [{"source": e["source"], "sourceAnchor": e["sourceAnchor"]}
                                 for e in data_in],
                    "outputOf": producers[0] if producers else None,
                    "controlFrom": ctrl_in[0]["source"] if ctrl_in else None,
                    "targets": [], "unionBy": "name",
                }
                issues.append(f"Tool {nid}: {name} is a BATCH macro; it runs once per "
                              f"control value and the iterations are unioned.")
            else:
                issues += _macros.splice(nid, body, nodes, edges)

        live = {n["id"] for n in nodes}
        placeholders = [p for p in placeholders if p["nodeId"] in live]
        issues = [m for m in issues
                  if not re.search(r"(MacroInput|MacroOutput|ControlParam)", m)]

    _promote_file_macros(nodes, edges, unresolved_macros, issues, placeholders, unresolved)
    _space_layout(nodes)

    return {"nodes": nodes, "edges": edges, "issues": issues,
            "unresolvedInputs": unresolved, "placeholders": placeholders,
            "settings": _workflow_settings(root.find("Properties"))}


def _workflow_settings(p: "ET.Element | None") -> dict:
    """Designer's Workflow Configuration (Runtime + Constants + Meta Info)."""
    if p is None:
        return {}

    def val(tag: str) -> str:
        el = p.find(tag)
        return (el.get("value") or "") if el is not None else ""
    consts = []
    for c in p.findall("Constants/Constant"):
        ns, name = _txt(c.find("Namespace")), _txt(c.find("Name"))
        if ns.lower() != "user" or not name:
            continue  # Engine.* are built in; Question.* belong to app interfaces
        num = c.find("IsNumeric")
        consts.append({"name": f"User.{name}", "value": "".join(c.find("Value").itertext()) if c.find("Value") is not None else "",
                       "numeric": num is not None and (num.get("value") or "").lower() == "true"})
    meta = p.find("MetaInfo")
    return {
        "recordLimit": int(val("GlobalRecordLimit") or 0),
        "disableBrowse": val("DisableBrowse").lower() == "true",
        "disableOutput": val("DisableAllOutput").lower() == "true",
        "cancelOnError": val("CancelOnError").lower() == "true",
        "constants": consts,
        "meta": {k.lower(): _txt(meta.find(k)) for k in ("Description", "Author", "Company", "Copyright")}
        if meta is not None else {},
    }


# Velocity draws a tool as a 176x69 card while Alteryx paints a ~30px icon, so
# coordinates that read fine in Designer overlap here. The whole layout scales
# by (3.0, 1.5) — relative geometry, alignment and container containment are
# linear-transform invariant — which clears every normally spaced pair with a
# >=16px gap. The rare pair Designer stacked nearly on top of each other (a
# Browse tucked under a Join) is then nudged straight down until clear.
LAYOUT_SX, LAYOUT_SY = 3.0, 1.5
_CARD_W, _CARD_H, _CARD_GAP = 176, 69, 16
_BACKGROUND = ("velocity.container", "velocity.comment")


def _space_layout(nodes: list) -> None:
    for n in nodes:
        n["x"] = round(float(n.get("x") or 0) * LAYOUT_SX, 1)
        n["y"] = round(float(n.get("y") or 0) * LAYOUT_SY, 1)
        if n["toolId"] in _BACKGROUND:
            cfg = n.get("config") or {}
            for key, s in (("width", LAYOUT_SX), ("height", LAYOUT_SY)):
                if isinstance(cfg.get(key), (int, float)):
                    cfg[key] = round(cfg[key] * s, 1)
    placed = []
    order = sorted((m for m in nodes if m["toolId"] not in _BACKGROUND),
                   key=lambda m: (m["y"], m["x"], m["id"]))
    for n in order:
        guard = 0
        moved = True
        while moved and guard < 100:
            moved = False
            guard += 1
            for p in placed:
                if (abs(n["x"] - p["x"]) < _CARD_W + _CARD_GAP
                        and abs(n["y"] - p["y"]) < _CARD_H + _CARD_GAP):
                    n["y"] = p["y"] + _CARD_H + _CARD_GAP
                    moved = True
        placed.append(n)



def _promote_file_macros(nodes: list, edges: list, unresolved: list,
                         issues: list, placeholders: list, unresolved_inputs: list) -> None:
    """A missing macro fed by a Directory listing READS those files: import it as a
    Dynamic Input so the workflow can run, instead of a pass-through that would
    hand the listing itself to the tools downstream."""
    if not unresolved:
        return
    by_id = {n["id"]: n for n in nodes}
    incoming: dict = {}
    for e in edges:
        incoming.setdefault(e["target"], []).append(e["source"])

    def directories_of(nid: str, depth: int = 0) -> list:
        """Directory tools upstream of nid (through Filter/Select-style pass-throughs)."""
        return [d for d, _ in listing_chain(nid, depth)]

    def listing_chain(nid: str, depth: int = 0) -> list:
        """(directory id, [ids of the tools between it and nid]) for every Directory
        upstream of nid."""
        if depth > 12:
            return []
        out: list = []
        for src in incoming.get(nid, []):
            n = by_id.get(src)
            if n is None:
                continue
            if n.get("toolId") == "velocity.directory":
                out.append((src, []))
            for d, mid in listing_chain(src, depth + 1):
                out.append((d, mid + [src]))
        return out

    def from_directory(nid: str) -> bool:
        return bool(directories_of(nid))

    for u in unresolved:
        nid = u["nodeId"]
        node = by_id.get(nid)
        if node is None or not from_directory(nid):
            continue
        node["toolId"] = "velocity.dynamicinput"
        node["config"] = {
            "sources": [], "unionBy": "position", "filenameField": "FileName",
            "originalTool": u["label"], "originalPlugin": u["macro"],
            "importNotes": [
                f"{u['label']} read the files a Directory tool listed; a .yxmd cannot "
                f"carry the macro itself. It is imported as a Dynamic Input — add the "
                f"same folder's files below and the workflow runs. Columns are matched "
                f"by POSITION, so a file whose heading is spelled differently still "
                f"lands in the right field."],
        }
        issues[:] = [m for m in issues if not m.startswith(f"Tool {nid}:")]
        issues.append(f"Tool {nid}: {u['label']} reads the files a Directory tool lists, "
                      f"so it was imported as a Dynamic Input. Add that folder's files to it.")
        placeholders[:] = [p_ for p_ in placeholders if p_.get("nodeId") != nid]
        unresolved_inputs.append({"nodeId": nid, "path": u["macro"], "sheet": "",
                                  "kind": "files"})
        # The Directory tool only listed the folder for the macro; its listing is
        # replaced by the files added to the Dynamic Input, so the import dialog
        # must not ask for that folder as well.
        for did, between in listing_chain(nid):
            unresolved_inputs[:] = [x for x in unresolved_inputs if x.get("nodeId") != did]
            dn = by_id[did]
            dn.setdefault("config", {}).setdefault("importNotes", []).append(
                f"This folder listing fed {u['label']}, now a Dynamic Input (tool {nid}) that "
                f"reads its files directly — nothing to bind here.")
            # Switch the listing chain off (as Alteryx skips a disabled container):
            # a Directory with no folder would otherwise fail every Run, for a
            # listing nothing consumes any more.
            for oid in [did] + between:
                by_id[oid].setdefault("config", {})["disabled"] = True

def _cfg_textinput(c: ET.Element) -> str:
    """Alteryx Text Input <Fields>/<Data><r><c> grid -> the inline CSV Velocity stores."""
    import csv
    import io
    names = [f.get("name", "") for f in c.findall("Fields/Field")]
    rows = [["".join(cell.itertext()) for cell in r.findall("c")] for r in c.findall("Data/r")]
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(names)
    w.writerows(rows)
    return buf.getvalue()


def _build_config(tool: str, short: str, plugin: str, c: ET.Element, nid: str,
                  issues: list[str], unresolved: list[dict],
                  pos: "ET.Element | None" = None) -> tuple[dict, str]:
    """Translate one tool's <Configuration>. Returns (config, toolId) — the toolId
    can change (a canvas TextBox and a Report Text share one Alteryx plugin name)."""
    cfg: dict[str, Any] = {}
    if True:
        if tool == "velocity.input":
            cfg = _cfg_input(c)
            unresolved.append({"nodeId": nid, "path": cfg.get("sourcePath", ""),
                               "sheet": cfg.get("sheet", "")})
        elif tool == "velocity.output":
            f = c.find("File")
            full = _txt(f)
            path, sheet = (full.split("|||", 1) + [""])[:2] if "|||" in full else (full, "")
            # The browser cannot write to the author's C:\ — the output is a download
            # named after the file Designer wrote; the original path is kept for the panel.
            cfg = {"path": path.rstrip("\\/").split("\\")[-1].split("/")[-1],
                   "format": "xlsx" if ".xls" in path.lower() else "yxdb" if path.lower().endswith(".yxdb") else "csv"}
            if sheet.strip("`$ "):
                cfg["sheet"] = sheet.strip("`$ ")
            if path:
                cfg["originalPath"] = full
                cfg["importNotes"] = [f"Designer wrote this file to {path!r}. Velocity downloads it in "
                                      f"the browser as {cfg['path']!r}."]
        elif tool == "velocity.textinput":
            cfg = {"csv": _cfg_textinput(c)}
        elif tool == "velocity.select":
            cfg = _cfg_select(c)
        elif tool == "velocity.filter":
            cfg, iss = _cfg_filter(c)
            issues += [f"Tool {nid}: {m}" for m in iss]
        elif tool == "velocity.dynamicselect":
            mode = _txt(c.find("Mode")).lower()
            cfg = {"mode": "formula", "expression": _txt(c.find("Expression"))} if mode == "formula" else                   {"mode": "types", "types": [t for t in _txt(c.find("FieldTypes")).split(",") if t]}
        elif tool == "velocity.dynamicrename":
            cfg = _cfg_dynamicrename(c)
        elif tool in DEV_CFG:
            cfg = DEV_CFG[tool](c)
        elif tool == "velocity.formula":
            cfg = _cfg_formula(c)
        elif tool == "velocity.findreplace":
            cfg = _cfg_findreplace(c)
        elif tool == "velocity.summarize":
            cfg, iss = _cfg_summarize(c)
            issues += [f"Tool {nid}: {m}" for m in iss]
        elif tool == "velocity.join":
            cfg = _cfg_join(c)
        elif tool == "velocity.joinmulti":
            cfg = _cfg_joinmulti(c)
        elif tool == "velocity.unique":
            cfg = {"keys": [f.get("field") for f in c.findall("./UniqueFields/Field")
                            if f.get("field")]}
        elif tool == "velocity.sort":
            cfg = {"keys": [{"column": f.get("field"),
                             "dir": "desc" if (f.get("order") or "").lower().startswith("desc") else "asc"}
                            for f in c.findall("./SortInfo/Field") if f.get("field")]}
        elif tool == "velocity.arrange":
            cfg, iss = _cfg_arrange(c)
            issues += [f"Tool {nid}: {m}" for m in iss]
        elif tool == "velocity.directory":
            cfg = {"source": "", "sourcePath": _txt(c.find("Directory")),
                   "pattern": _txt(c.find("FileSpec"), "*.*"),
                   "recursive": _bool(c.find("IncludeSubDirs"))}
            unresolved.append({"nodeId": nid, "path": cfg["sourcePath"], "sheet": ""})
        elif tool == "velocity.textbox":
            if short == "TextBox":                       # canvas comment
                cfg = {"text": _txt(c.find("Text"))}
                tool = "velocity.comment"
            else:                                        # Report Text
                rtf = _txt(c.find("RichTextString"))
                cfg = {"text": rtf_to_text(rtf) or _txt(c.find("Message"))}
                rich = rtf_to_html(rtf, node_images(c))
                if rich:
                    cfg["html"] = rich
                out = _txt(c.find("Output"))
                if out:
                    cfg["outputField"] = out
                # Report Text has three modes. 'Create new field' (above) makes a
                # standalone snippet; 'Attach to existing field' places this text
                # above/below/left/right of the snippet already on the record, so
                # the incoming report must be rendered too or the letter built so
                # far is discarded.
                if _bool(c.find("HeaderMode")):
                    cfg["attach"] = (_txt(c.find("Position"), "Above") or "Above").lower()
                    cfg["attachField"] = _txt(c.find("HeaderField"))
                if _bool(c.find("RawMode")):
                    issues.append(f"Tool {nid}: Report Text is in Expert (raw PCXML) mode; "
                                  f"its markup is imported as text.")
        elif tool == "velocity.table":
            cfg, iss = _cfg_table(c)
            issues += [f"Tool {nid}: {m}" for m in iss]
        elif tool == "velocity.layout":
            cfg, iss = _cfg_layout(c)
            issues += [f"Tool {nid}: {m}" for m in iss]
        elif tool == "velocity.render":
            cfg = _cfg_render(c)
        elif tool == "velocity.emailsend":
            cfg = _cfg_email(c)
        elif tool == "velocity.container":
            cfg = {"label": _txt(c.find("Caption"))}
            if pos is not None:
                for attr, key in (("width", "width"), ("height", "height")):
                    if pos.get(attr):
                        try:
                            cfg[key] = float(pos.get(attr))
                        except (TypeError, ValueError):
                            pass
            st = c.find("Style")
            if st is not None:
                for attr, key in (("FillColor", "fill"), ("BorderColor", "border"),
                                  ("TextColor", "textColor")):
                    if st.get(attr):
                        cfg[key] = st.get(attr)
            if _bool(c.find("Disabled")):
                cfg["disabled"] = True
            if _bool(c.find("Folded")):
                cfg["folded"] = True
        elif tool == "velocity.comment":
            # A canvas TextBox is a SIZED annotation panel (456x600 in places), not a
            # label. Ignoring its box turned 35 notes into small pills scattered
            # across the canvas, which read as orphaned tools.
            cfg = {"text": _txt(c.find("Text"))}
            if pos is not None:
                for attr in ("width", "height"):
                    if pos.get(attr):
                        try:
                            cfg[attr] = float(pos.get(attr))
                        except (TypeError, ValueError):
                            pass
            fc = c.find("FillColor")
            if fc is not None and fc.get("r") is not None:
                try:
                    cfg["fill"] = "#%02x%02x%02x" % (int(fc.get("r", 255)),
                                                     int(fc.get("g", 255)),
                                                     int(fc.get("b", 255)))
                except (TypeError, ValueError):
                    pass
            tc = c.find("TextColor")
            if tc is not None and tc.get("name"):
                cfg["textColor"] = tc.get("name").lower()
            fn = c.find("Font")
            if fn is not None and fn.get("size"):
                cfg["fontSize"] = fn.get("size")
    return cfg, tool
