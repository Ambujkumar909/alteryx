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
from app.engine import compile_workflow  # noqa: E402
from app.udfs import register_udfs  # noqa: E402

TRUTH = os.path.join(HERE, "alteryx_truth")
WF_PATH = os.path.join(TRUTH, "tools_truth.yxmd")
OUT_DIR = os.path.join(TRUTH, "tools_truth")
BASE = "AlteryxBasePluginsEngine.dll"


def tool(plugin: str, entry: str, config: str, dll: str = BASE) -> dict:
    return {"plugin": plugin, "entry": entry, "dll": dll, "config": config}


def rename(mode: str, fields: str, extra: str = "", expression: str = "") -> dict:
    return tool("AlteryxBasePluginsGui.DynamicRename.DynamicRename", "AlteryxDynamicRename",
                f"<RenameMode>{mode}</RenameMode><Fields orderChanged=\"False\">{fields}</Fields>"
                f"<Expression>{escape(expression)}</Expression>{extra}")


def flds(*names, off=()) -> str:
    return "".join(f'<Field name="{n}"{" selected=\"False\"" if n in off else ""} />' for n in names)


CUST = "CustomerID,FirstName,LastName,ZIP,Zip4,Spend\n1,Ann,Lee,80301,1234,12.5\n2,Bo,Kim,80302,,7\n"
MIXED = "id,name,amount,when,flag\n1,Pune,2.5,2024-01-02,True\n2,Delhi,3,2024-02-03,False\n"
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
]

# Input anchor names Designer uses per tool (main, right).
ANCHORS = {"AlteryxDynamicRename": ("Targets", "Source")}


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
        src, mid, out, rsrc = base + 1, base + 2, base + 3, base + 4
        nodes.append(_text_input(src, data, 50, y))
        nodes.append(f'<Node ToolID="{mid}"><GuiSettings Plugin="{t["plugin"]}"><Position x="200" y="{y}" />'
                     f'</GuiSettings><Properties><Configuration>{t["config"]}</Configuration></Properties>'
                     f'<EngineSettings EngineDll="{t["dll"]}" EngineDllEntryPoint="{t["entry"]}" /></Node>')
        nodes.append(f'<Node ToolID="{out}"><GuiSettings Plugin="AlteryxBasePluginsGui.DbFileOutput.DbFileOutput">'
                     f'<Position x="350" y="{y}" /></GuiSettings><Properties><Configuration>'
                     f'<File FileFormat="0">.\\tools_truth\\{name}.csv</File><FormatSpecificOptions>'
                     f"<Delimeter>,</Delimeter><ForceQuotes>True</ForceQuotes><HeaderRow>True</HeaderRow>"
                     f"<CodePage>65001</CodePage></FormatSpecificOptions></Configuration></Properties>"
                     f'<EngineSettings EngineDll="{BASE}" EngineDllEntryPoint="AlteryxDbFileOutput" /></Node>')
        main_in, right_in = ANCHORS.get(t["entry"], ("Input", "Right"))
        conns.append((src, "Output", mid, main_in))
        conns.append((mid, "Output", out, "Input"))
        if right:
            nodes.append(_text_input(rsrc, right, 50, y + 60))
            conns.append((rsrc, "Output", mid, right_in))
    xml = ('<?xml version="1.0"?>\n<AlteryxDocument yxmdVer="2025.1" RunE2="T"><Nodes>' + "".join(nodes)
           + "</Nodes><Connections>"
           + "".join(f'<Connection><Origin ToolID="{a}" Connection="{ac}" /><Destination ToolID="{b}" '
                     f'Connection="{bc}" /></Connection>' for a, ac, b, bc in conns)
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
    for name, *_ in CASES:
        path = os.path.join(OUT_DIR, f"{name}.csv")
        if not os.path.exists(path):
            missing.append(name)
            continue
        ran += 1
        want = list(csv.reader(open(path, encoding="utf-8-sig")))
        try:
            node = outs[name]
            rel = con.execute(compile_workflow(wf, node["id"], "output", lambda s: s, probe=probe))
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
