"""Tools vs REAL Alteryx: one Designer run, then Velocity must reproduce every output.

  python backend/tests/test_tools_truth.py --make-truth
      writes alteryx_truth/tools_truth.yxmd — many small flows (Text Input -> tool ->
      Output). Open it in Alteryx Designer and press Run once; each flow writes
      alteryx_truth/tools_truth/<case>.csv.
  python backend/tests/test_tools_truth.py
      imports that SAME .yxmd through Velocity's importer, runs every flow on the
      engine (DuckDB, locally) and compares each Output with Designer's CSV.

So a case checks the importer and the engine against Alteryx itself, not against
anyone's reading of the help pages. Needs only `pip install duckdb tzdata`.
"""
import csv
import math
import os
import sys
from xml.sax.saxutils import escape, quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import duckdb  # noqa: E402

from app import ayx_functions, yxmd  # noqa: E402
from app import devtools  # noqa: E402
from app.engine import Compiler, compile_workflow, q  # noqa: E402
from app.udfs import register_udfs  # noqa: E402

TRUTH = os.path.join(HERE, "alteryx_truth")
WF_PATH = os.path.join(TRUTH, "tools_truth.yxmd")
OUT_DIR = os.path.join(TRUTH, "tools_truth")
BASE = "AlteryxBasePluginsEngine.dll"


def tool(plugin: str, entry: str, config: str, dll: str = BASE, **kw) -> dict:
    """kw: out = output anchor written to the CSV (None = no Output; the case is checked
    from Designer's Results messages instead), conn = connection name (#1) on the input."""
    return {"plugin": plugin, "entry": entry, "dll": dll, "config": config, **kw}


def dev(name: str, config: str, **kw) -> dict:
    return tool(f"AlteryxBasePluginsGui.{name}.{name}", f"Alteryx{name}", config, **kw)


def blob(to: bool, field: str, mode: str, cp: str = "") -> dict:
    d = "to" if to else "from"
    return dev("BlobConvert", f'<ToBlob value="{to}" /><{d}_Field>{field}</{d}_Field><{d}_Mode>{mode}</{d}_Mode>'
               + (f"<{d}_textCodePage>{cp}</{d}_textCodePage>" if cp else ""))


def replace(value_is_expr: bool, unmatched: str, mode: str, **kw) -> dict:
    return dev("DynamicReplace", "<Field_FieldName>FieldName</Field_FieldName><Field_OutputValue>Value</Field_OutputValue>"
               f'<Field_Expression>Expr</Field_Expression><ValueIsExpression value="{value_is_expr}" />'
               f"<Unmatched_Behavior>{unmatched}</Unmatched_Behavior><FieldTypeMode>{mode}</FieldTypeMode>"
               '<OutputFieldType type="V_String" size="254" scale="0" />', **kw)


def message(when: str, kind: str, expr: str, flt: str = "") -> dict:
    return dev("Message", f"<When>{when}</When><Filter>{escape(flt)}</Filter><Type>{kind}</Type>"
               f"<Priority>Normal</Priority><Transient>False</Transient>"
               f"<MessageExpression>{escape(expr)}</MessageExpression>")


def rename(mode: str, fields: str, extra: str = "", expression: str = "") -> dict:
    return tool("AlteryxBasePluginsGui.DynamicRename.DynamicRename", "AlteryxDynamicRename",
                f"<RenameMode>{mode}</RenameMode><Fields orderChanged=\"False\">{fields}</Fields>"
                f"<Expression>{escape(expression)}</Expression>{extra}")


def flds(*names, off=()) -> str:
    return "".join(f'<Field name="{n}"{" selected=\"False\"" if n in off else ""} />' for n in names)


CUST = "CustomerID,FirstName,LastName,ZIP,Zip4,Spend\n1,Ann,Lee,80301,1234,12.5\n2,Bo,Kim,80302,,7\n"
MIXED = "id,name,amount,when,flag\n1,Pune,2.5,2024-01-02,True\n2,Delhi,3,2024-02-03,False\n"
TYPES = ("big,lower,dt,tm,lead,sci,neg,mix,blank\n3000000000,true,2024-01-02 03:04:05,13:45:00,007,1e5,-5,1,\n"
         "1,false,2024-02-03 00:00:00,01:02:03,010,2.5e-3,-7,2.5,\n")
DR_D = "a,b\n1,5\n7,12\n3,\n"
DR_R = "FieldName,Expr,Value\na,[_CurrentField_] < 5,low\na,[_CurrentField_] < 10,mid\nb,[b] > 10,big\n"
DR_R2 = "FieldName,Expr,Value\na,[_CurrentField_] > 2,[_CurrentField_] * 10\nb,1 = 1,[a] + [b]\n"
B64 = "msg,n\nWriting Macros is fun!,1\nab,2\nabc,3\nPune ☢,4\n"
BLOB = "name,h,b\nPune,48656C6C6F,SGVsbG8=\nDelhi ☢,414243,QUJD\n"
EXP_E = "x,y,z\n1,a,2.5\n2,b,3.5\n"
EXP_A = "x,z,y\n1,2.5,A\n2,3.0,b\n3,1,c\n"
FIRST = "Field1,Field2,Field3,Field4,Field5\nAddress,City,ZIP,,\n3825 Iris Ave,Boulder,80301,x,y\n"

# (case name, Text Input csv, tool, optional right-input csv)
CASES = [
    ("fieldinfo_mixed", MIXED, tool("AlteryxBasePluginsGui.FieldInfo.FieldInfo", "AlteryxFieldInfo", ""), None),
    ("fieldinfo_customers", CUST, tool("AlteryxBasePluginsGui.FieldInfo.FieldInfo", "AlteryxFieldInfo", ""), None),
    ("dynselect_numeric", CUST, tool("AlteryxBasePluginsGui.DynamicSelect.DynamicSelect", "AlteryxDynamicSelect",
     "<Mode>FieldTypes</Mode><FieldTypes>Byte,Int16,Int32,Int64,FixedDecimal,Float,Double</FieldTypes>"), None),
    ("dynselect_strings", CUST, tool("AlteryxBasePluginsGui.DynamicSelect.DynamicSelect", "AlteryxDynamicSelect",
     "<Mode>FieldTypes</Mode><FieldTypes>String,V_String,WString,V_WString</FieldTypes>"), None),
    ("dynselect_fieldnumber", CUST, tool("AlteryxBasePluginsGui.DynamicSelect.DynamicSelect", "AlteryxDynamicSelect",
     "<Mode>Formula</Mode><Expression>([FieldNumber] = 1) OR ([FieldNumber] = 3)</Expression>"), None),
    ("dynselect_name", CUST, tool("AlteryxBasePluginsGui.DynamicSelect.DynamicSelect", "AlteryxDynamicSelect",
     "<Mode>Formula</Mode><Expression>Contains([Name], \"name\") OR [IsNumeric]</Expression>"), None),
    ("dynrename_formula", CUST, rename("Formula", flds("CustomerID", "FirstName", "LastName", "ZIP", "Zip4", "Spend", "*Unknown"),
     expression='IF Contains([_CurrentField_], "Zip") THEN [_CurrentField_]+"_Code" ELSE [_CurrentField_] ENDIF'), None),
    ("dynrename_add_prefix", CUST, rename("Add", flds("Spend", "ZIP", "CustomerID", "FirstName", "LastName", "Zip4", "*Unknown",
     off=("CustomerID", "FirstName", "LastName", "Zip4", "*Unknown")),
     "<AddPrefixSuffix><Type>Prefix</Type><Text>Total_</Text></AddPrefixSuffix>"), None),
    ("dynrename_add_suffix", CUST, rename("Add", flds("CustomerID", "FirstName", "LastName", "ZIP", "Zip4", "Spend", "*Unknown"),
     "<AddPrefixSuffix><Type>Suffix</Type><Text>_x</Text></AddPrefixSuffix>"), None),
    ("dynrename_remove_suffix", CUST, rename("Remove", flds("FirstName", "LastName", "CustomerID", "ZIP", "Zip4", "Spend", "*Unknown",
     off=("CustomerID", "ZIP", "Zip4", "Spend", "*Unknown")),
     "<RemovePrefixSuffix><Type>Suffix</Type><Text>Name</Text><OnError>Warn</OnError></RemovePrefixSuffix>"), None),
    ("dynrename_remove_prefix_partial", CUST, rename("Remove", flds("CustomerID", "FirstName", "LastName", "ZIP", "Zip4", "Spend", "*Unknown"),
     "<RemovePrefixSuffix><Type>Prefix</Type><Text>Z</Text><OnError>Ignore</OnError></RemovePrefixSuffix>"), None),
    ("dynrename_firstrow", FIRST, rename("FirstRow", flds("Field1", "Field2", "Field3", "Field4", "Field5", "*Unknown"),
     "<FirstRow><OnError>Warn</OnError></FirstRow>"), None),
    ("dynrename_rightmeta", "a,b,c\n1,2,3\n", rename("RightInputMetadata", flds("a", "b", "c", "*Unknown"),
     "<NamesFromMetadata><OnError>Warn</OnError><ChangeFields>False</ChangeFields></NamesFromMetadata>"),
     "Alpha,Beta,Gamma\nx,y,z\n"),
    ("dynrename_rightrows_position", "a,b,c\n1,2,3\n", rename("RightInputRows", flds("a", "b", "c", "*Unknown"),
     "<NamesFromRows><OnError>Warn</OnError><InputMode>Positional</InputMode><NewName>New</NewName></NamesFromRows>"),
     "New\nOne\nTwo\nThree\n"),
    ("dynrename_rightrows_mapped", "a,b,c\n1,2,3\n", rename("RightInputRows", flds("a", "b", "c", "*Unknown"),
     "<NamesFromRows><OnError>Warn</OnError><InputMode>Mapped</InputMode><OldName>Old</OldName>"
     "<NewName>New</NewName></NamesFromRows>"), "Old,New\nc,Charlie\na,Alpha\n"),
    # --- appended after run 1: how Text Input types edge-case columns, and their values
    ("fieldinfo_textinput_types", TYPES, tool("AlteryxBasePluginsGui.FieldInfo.FieldInfo", "AlteryxFieldInfo", ""), None),
    ("textinput_values", TYPES, tool("AlteryxBasePluginsGui.DynamicSelect.DynamicSelect", "AlteryxDynamicSelect",
     "<Mode>Formula</Mode><Expression>1 = 1</Expression>"), None),
    # --- Developer tools batch 2
    ("dynreplace_static", DR_D, replace(False, "Warn", "Autofield"), DR_R),
    ("dynreplace_counts", DR_D, replace(False, "Warn", "Autofield", out="Counts"), DR_R),
    ("dynreplace_expr_keep", DR_D, replace(True, "Allow", "Keep"), DR_R2),
    ("dynreplace_expr_auto", DR_D, replace(True, "Allow", "Autofield"), DR_R2),
    ("detour_left", DR_D, dev("Detour", '<DetourRight value="False" />', out="Left"), None),
    ("detour_right", DR_D, dev("Detour", '<DetourRight value="True" />', out="Right"), None),
    ("base64_encoder", B64, {"macro": "Base64_Encoder.yxmc",
                             "config": '<Value name="Input.Macro Input"><![CDATA[Text=msg\n]]></Value>'}, None),
    ("blob_text_hex", BLOB, [blob(True, "name", "Text", "65001"), blob(False, "name", "Hex")], None),
    ("blob_utf16_base64", BLOB, [blob(True, "name", "Text", "UTF16"), blob(False, "name", "Base64")], None),
    ("blob_md5", BLOB, [blob(True, "name", "Text", "65001"), blob(False, "name", "MD5")], None),
    ("blob_sha256", BLOB, [blob(True, "name", "Text", "65001"), blob(False, "name", "SHA256")], None),
    ("blob_hex_text", BLOB, [blob(True, "h", "HEX"), blob(False, "h", "Text", "65001")], None),
    ("blob_base64_text", BLOB, [blob(True, "b", "Base64"), blob(False, "b", "Text", "65001")], None),
    ("blob_to_only", BLOB, blob(True, "name", "Text", "65001"), None),
    # Message / Test / Expect Equal: checked against the Results messages Designer prints.
    ("message_filter", DR_D, message("Filter", "Warning", '"row " + ToString([_RecordNumber_]) + " a=" + ToString([a])',
                                     "[a] > 2"), None),
    ("message_first", DR_D, message("First", "FieldConversionError", '"first b=" + ToString([b])'), None),
    ("message_last", DR_D, message("Last", "Message", '"last a=" + ToString([a])'), None),
    ("test_tool", DR_D, dev("Test", "<Tests>"
     "<Test><Name>count3</Name><Connection>#1</Connection><Type>RecCountValue</Type><Value>3</Value></Test>"
     "<Test><Name>count5</Name><Connection>#1</Connection><Type>RecCountValue</Type><Value>5</Value></Test>"
     "<Test><Name>all small</Name><Connection>#1</Connection><Type>ExpAll</Type><Value>[a] &lt; 5</Value></Test>"
     "<Test><Name>first is 1</Name><Connection>#1</Connection><Type>ExpFirst</Type><Value>[a] = 1</Value></Test>"
     '</Tests><DontReportSubsequent value="False" />', out=None, conn="#1"), None),
    ("expect_equal", EXP_E, dev("ExpectEqual", "", out=None), EXP_A),
    ("expect_equal_types", "f,g\n1,x\n", dev("ExpectEqual", "", out=None), "f,g\nx,x\n"),
]

# What Designer printed in the Results window for each case (tools_truth run, 2026-11-02).
MESSAGES = {
    "dynreplace_static": [("warn", 'Unmatched value "5" in field "b".'), ("warn", 'Unmatched value "[Null]" in field "b".')],
    "dynreplace_counts": [("warn", 'Unmatched value "5" in field "b".'), ("warn", 'Unmatched value "[Null]" in field "b".')],
    "message_filter": [("warn", "row 2 a=7"), ("warn", "row 3 a=3")],
    "message_first": [("conv", "first b=5")],
    "message_last": [("info", "last a=3")],
    "test_tool": [("error", 'The test "all small" failed'),
                  ("error", 'The test "count5" failed: ExpectedNumRecords==5, NumRecords(#1)==3')],
    "expect_equal": [("error", "Different field order. Expected: ..., y, z; Actual: ..., z, y"),
                     ("error", 'Record 1 field y: Expected "a", Actual "A"'),
                     ("error", "Record 2 field z: Expected 3.5, Actual 3"),
                     ("error", "Actual had more records than expected: 1")],
    "expect_equal_types": [("error", "Field f is expected to be type Int32, but is actually type V_String 2147483647")],
}

# Input anchor names Designer uses per tool (main, right).
ANCHORS = {"AlteryxDynamicRename": ("Targets", "Source"), "AlteryxDynamicReplace": ("Input", "Expressions"),
           "AlteryxExpectEqual": ("Expected", "Actual"), "macro": ("Macro Input", "")}


def _chain(t) -> list:
    return t if isinstance(t, list) else [t]


def _has_output(t) -> bool:
    return _chain(t)[-1].get("out", "Output") is not None


def _text_input(tid: int, csv_text: str, x: int, y: int) -> str:
    rows = list(csv.reader(csv_text.strip("\n").split("\n")))
    head, body = rows[0], rows[1:]
    data = "".join("<r>" + "".join(f"<c>{escape(v)}</c>" for v in r) + "</r>" for r in body)
    return (f'<Node ToolID="{tid}"><GuiSettings Plugin="AlteryxBasePluginsGui.TextInput.TextInput">'
            f'<Position x="{x}" y="{y}" /></GuiSettings><Properties><Configuration>'
            f'<NumRows value="{len(body)}" /><Fields>' + "".join(f"<Field name={quoteattr(h)} />" for h in head)
            + f"</Fields><Data>{data}</Data></Configuration></Properties>"
            f'<EngineSettings EngineDll="{BASE}" EngineDllEntryPoint="AlteryxTextInput" /></Node>')


def make_truth() -> None:
    nodes, conns = [], []
    for k, (name, data, t, right) in enumerate(CASES):
        base, y = 100 * (k + 1), 60 + 120 * k
        src, out, rsrc = base + 1, base + 3, base + 4
        nodes.append(_text_input(src, data, 50, y))
        prev, prev_anchor = src, "Output"
        for j, s in enumerate(_chain(t)):
            mid = base + 2 if j == 0 else base + 4 + j
            if "macro" in s:
                nodes.append(f'<Node ToolID="{mid}"><GuiSettings><Position x="{200 + 60 * j}" y="{y}" /></GuiSettings>'
                             f'<Properties><Configuration>{s["config"]}</Configuration></Properties>'
                             f'<EngineSettings Macro="{s["macro"]}" /></Node>')
            else:
                nodes.append(f'<Node ToolID="{mid}"><GuiSettings Plugin="{s["plugin"]}"><Position x="{200 + 60 * j}" '
                             f'y="{y}" /></GuiSettings><Properties><Configuration>{s["config"]}</Configuration>'
                             f'</Properties><EngineSettings EngineDll="{s["dll"]}" '
                             f'EngineDllEntryPoint="{s["entry"]}" /></Node>')
            main_in, right_in = ANCHORS.get("macro" if "macro" in s else s["entry"], ("Input", "Right"))
            conns.append((prev, prev_anchor, mid, main_in, s.get("conn")))
            if right and j == 0:
                nodes.append(_text_input(rsrc, right, 50, y + 60))
                conns.append((rsrc, "Output", mid, right_in, None))
            prev, prev_anchor = mid, s.get("out", "Output")
        if prev_anchor is None:
            continue
        nodes.append(f'<Node ToolID="{out}"><GuiSettings Plugin="AlteryxBasePluginsGui.DbFileOutput.DbFileOutput">'
                     f'<Position x="450" y="{y}" /></GuiSettings><Properties><Configuration>'
                     f'<File FileFormat="0">.\\tools_truth\\{name}.csv</File><FormatSpecificOptions>'
                     f"<Delimeter>,</Delimeter><ForceQuotes>True</ForceQuotes><HeaderRow>True</HeaderRow>"
                     f"<CodePage>65001</CodePage></FormatSpecificOptions></Configuration></Properties>"
                     f'<EngineSettings EngineDll="{BASE}" EngineDllEntryPoint="AlteryxDbFileOutput" /></Node>')
        conns.append((prev, prev_anchor, out, "Input", None))
    xml = ('<?xml version="1.0"?>\n<AlteryxDocument yxmdVer="2025.1" RunE2="T"><Nodes>' + "".join(nodes)
           + "</Nodes><Connections>"
           + "".join(f'<Connection{f" name={quoteattr(cn)}" if cn else ""}><Origin ToolID="{a}" Connection="{ac}" />'
                     f'<Destination ToolID="{b}" Connection="{bc}" /></Connection>' for a, ac, b, bc, cn in conns)
           + '</Connections><Properties><Memory default="True" /><RunWithE2 value="True" />'
           '<GlobalRecordLimit value="0" /><TempFiles default="True" /><Annotation on="True" includeToolName="False" />'
           '<ConvErrorLimit value="10" /><ConvErrorLimit_Stop value="False" /><CancelOnError value="False" />'
           '<DisableBrowse value="False" /><DisableAllOutput value="False" /><MetaInfo>'
           "<NameIsFileName value=\"True\" /><Name>tools_truth</Name><Description>Velocity parity: every "
           "tool case once in Alteryx. Run once.</Description></MetaInfo></Properties></AlteryxDocument>")
    os.makedirs(OUT_DIR, exist_ok=True)
    open(WF_PATH, "w", encoding="utf8").write(xml)
    print(f"wrote {WF_PATH} ({len(CASES)} cases)\nOpen it in Alteryx Designer and press Run (Ctrl+R) once.")


# ------------------------------------------------------------------ check ---

def _probe(con):
    def probe(sql, stats=False):
        rel = con.sql(f"SELECT * FROM ({sql}) _pb LIMIT 0")
        return [{"name": n, "type": str(t), "raw": str(t)} for n, t in zip(rel.columns, rel.types)]
    probe.fetchrow = lambda sql: con.execute(sql).fetchone()
    return probe


def _same(a: str, b) -> bool:
    if b is None:
        return a == ""
    if isinstance(b, bool):
        return a in (("True", "1") if b else ("False", "0"))
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return a == str(b)


def check() -> int:
    if not os.path.exists(WF_PATH):
        print(f"no {WF_PATH}: run with --make-truth first")
        return 1
    con = duckdb.connect()
    register_udfs(con)
    ayx_functions.register(con)
    wf = yxmd.convert(open(WF_PATH, "rb").read())
    outs = {os.path.splitext(os.path.basename(str(n["config"].get("originalPath") or n["config"].get("path"))))[0]: n
            for n in wf["nodes"] if n["toolId"] == "velocity.output"}
    probe = _probe(con)
    fails, ran, missing = [], 0, []
    for name, _d, t, _r in CASES:
        if not _has_output(t):
            continue  # judged from Designer's Results messages, not a CSV
        path = os.path.join(OUT_DIR, f"{name}.csv")
        if not os.path.exists(path):
            missing.append(name)
            continue
        ran += 1
        want = list(csv.reader(open(path, encoding="utf-8-sig")))
        try:
            node = outs[name]
            sql = compile_workflow(wf, node["id"], "output", lambda s: s, probe=probe)
            keep = [c for c, t in zip(con.sql(sql).columns, con.sql(sql).types) if str(t) != "BLOB"]
            rel = con.execute(f"SELECT {', '.join(q(c) for c in keep)} FROM ({sql}) _o")  # CSV omits Blob fields
            head = [d[0] for d in rel.description]
            got = rel.fetchall()
        except Exception as e:  # noqa: BLE001
            fails.append((name, f"ERROR {str(e)[:300]}"))
            continue
        if head != want[0]:
            fails.append((name, f"columns: velocity {head} alteryx {want[0]}"))
            continue
        if len(got) != len(want) - 1:
            fails.append((name, f"rows: velocity {len(got)} alteryx {len(want) - 1}"))
            continue
        bad = next(((i, j, w, g) for i, (wr, gr) in enumerate(zip(want[1:], got))
                    for j, (w, g) in enumerate(zip(wr, gr)) if not _same(w, g)), None)
        if bad:
            i, j, w, g = bad
            fails.append((name, f"row {i} [{head[j]}]: velocity {g!r} alteryx {w!r}"))
    # Message / Test / Expect Equal / Dynamic Replace: Designer's Results messages, word for word.
    ids = {name: str(100 * (k + 1) + 2) for k, (name, *_r) in enumerate(CASES)}
    for name, want_msgs in MESSAGES.items():
        ran += 1
        try:
            got_msgs = [(m["level"], m["text"]) for m in
                        devtools.messages(con, Compiler(wf, lambda s: s, probe), ids[name], 0)]
        except Exception as e:  # noqa: BLE001
            fails.append((name, f"messages ERROR {str(e)[:300]}"))
            continue
        if got_msgs != want_msgs:
            fails.append((name, f"messages: velocity {got_msgs} alteryx {want_msgs}"))
    print(f"Tools vs REAL Alteryx output: {ran - len(fails)}/{ran} cases identical"
          + (f", {len(missing)} not yet run in Designer" if missing else ""))
    for name, why in fails:
        print(f"  FAIL {name}: {why}")
    return len(fails)


if __name__ == "__main__":
    if "--make-truth" in sys.argv:
        make_truth()
        sys.exit(0)
    sys.exit(1 if check() else 0)
