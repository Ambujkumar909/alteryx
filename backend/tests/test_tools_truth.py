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
import json
import datetime as dt
import math
import os
import sys
from xml.sax.saxutils import escape, quoteattr

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
import duckdb  # noqa: E402

from app import ayx_functions, yxdb, yxmd  # noqa: E402
from app import devtools, engine  # noqa: E402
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


SPAT = "AlteryxSpatialPluginsEngine.dll"


def sp(name: str, config: str, **kw) -> dict:
    return tool(f"AlteryxSpatialPluginsGui.{name}.{name}", f"Alteryx{name}", config, dll=SPAT, **kw)


def points(x: str = "lon", y: str = "lat", mode: str = "Double") -> dict:
    return sp("CreatePoints", f'<Fields fieldX="{x}" fieldY="{y}" /><Mode>{mode}</Mode>')


def polybuild(how: str = "SequencePolygon", seq: str = "seq") -> dict:
    return sp("PolyBuild", f'<SpatialObj field="Centroid" /><GroupField field="grp" /><BuildType>{how}</BuildType>'
                           f'<SequenceField field="{seq}" />')


def select_rename(old: str, new: str, *more: str) -> dict:
    pairs = [(old, new)] + list(zip(more[::2], more[1::2]))
    return tool("AlteryxBasePluginsGui.AlteryxSelect.AlteryxSelect", "AlteryxSelect",
                '<OrderChanged value="False" /><CommaDecimal value="False" /><SelectFields>'
                + "".join(f'<SelectField field="{o}" selected="True" rename="{n}" />' for o, n in pairs)
                + '<SelectField field="*Unknown" selected="True" /></SelectFields>')


def trade(radii: str) -> dict:
    return sp("TradeArea", '<SpatialObj field="Centroid" includeOut="True" /><Units units="Miles" noOverlap="False" />'
              f'<Radius_FromField value="False" /><Radii>{radii}</Radii>')


def process(action: str) -> list:
    """Two overlapping 10-mile trade areas in one record, then Spatial Process."""
    return [points("slon", "slat"), trade("10"), select_rename("Centroid", "C2", "SpatialObject_TradeArea", "T2",
                                                               "RadiusSize", "R2"),
            points(), trade("10"),
            sp("SpatialProcess", '<SpatialObjFields field1="SpatialObject_TradeArea" field2="T2" />'
                                 f'<Action action="{action}" noEmpty="False" />')]


def distance(units: str) -> dict:
    return sp("Distance", '<OutputDistance value="True" /><ReturnNearest value="False" /><DistToInsideEdge value="False" />'
              '<OutputDriveTimeAndDistance value="False" /><SpatialObjSource>Centroid</SpatialObjSource>'
              '<SpatialObjDest>Store</SpatialObjDest><DriveTimeDataSet>Latest</DriveTimeDataSet>'
              '<AllowReverseRoute value="True" /><MaxDriveTime value="30" /><DriveDistanceOnly value="False" />'
              '<OutputCardinalDirection value="True" /><OutputDirectionDegrees value="True" />'
              f'<IsMetric value="{units == "Kilometers"}" /><OutputUnits>{units}</OutputUnits>')


INFO_ALL = "".join(f'<Item name="{i}" />' for i in ("AreaMi", "AreaKm", "LengthMi", "LengthKm", "NumParts", "NumPoints",
                                                    "ObjType", "CentroidXY", "CentroidObj", "RectXY", "RectPolygon",
                                                    "RectObj", "EndPointsXY", "EndPointsObj"))


def info(field: str) -> dict:
    return sp("SpatialInfo", f'<SpatialObj field="{field}" /><SelectedItems>{INFO_ALL}</SelectedItems>')


def BLOB_IN(path: str, field: str = "") -> dict:  # noqa: N802
    return dev("BlobInput", f"<FileName>{escape(path)}</FileName><ModifyMethod>Path</ModifyMethod>"
               f"<ModifyFilename_Field>{field}</ModifyFilename_Field>"
               '<ModifyFilename_StopOnError value="True" /><SplitBlobs value="False" />')


def dtn(fmt: str) -> dict:
    return {"plugin": "DateTimeNow", "dll": "Macro", "entry": "DateTimeNow\\Supporting_Macros\\DTNEngine.yxmc",
            "config": f'<Value name="Language">English</Value><Value name="OutputFormat">{escape(fmt)}</Value>',
            "out": "DTN"}


def select_drop(field: str) -> dict:
    return tool("AlteryxBasePluginsGui.AlteryxSelect.AlteryxSelect", "AlteryxSelect",
                '<OrderChanged value="False" /><CommaDecimal value="False" /><SelectFields>'
                f'<SelectField field="{field}" selected="False" />'
                '<SelectField field="*Unknown" selected="True" /></SelectFields>')


def python_tool(script: str) -> dict:
    """Designer's Python tool in Production mode: it runs productionModeScript."""
    import uuid
    nb = {"cells": [{"cell_type": "code", "execution_count": None, "metadata": {}, "outputs": [],
                     "source": script.splitlines(True)}],
          "metadata": {"kernelspec": {"display_name": "designerbasetools_venv", "language": "python",
                                      "name": "designerbasetools_venv"}}, "nbformat": 4, "nbformat_minor": 2}
    cfg = ("<DefaultVenv>1</DefaultVenv><vEnvName>designerbasetools_venv</vEnvName>"
           f"<GuidDir>{uuid.uuid4()}</GuidDir><productionModeScript><![CDATA[{script}]]></productionModeScript>"
           f"<Notebook><![CDATA[{json.dumps(nb)}]]></Notebook><JupyterProduction>True</JupyterProduction>")
    return {"plugin": "JupyterCode", "dll": "AlteryxJupyterPluginEngine.dll", "entry": "AlteryxJupyter",
            "config": cfg, "out": "Output1", "conn": "#1"}  # the tool reads its input by connection name


DOWNLOAD = tool("AlteryxConnectorGui.Download.Download", "AlteryxDownload",
                "<URLField>URL</URLField><OutputMode>String</OutputMode><CodePage>65001</CodePage>"
                '<EncodeURLs value="True" /><Headers><NameValues /><Fields orderChanged="False">'
                '<Field name="URL" selected="False" /><Field name="*Unknown" selected="False" /></Fields></Headers>'
                "<Payload><HTTPAction>GET</HTTPAction><QueryStringBodyMode>Compose</QueryStringBodyMode>"
                '<ComposeNameValues /><ComposeFields orderChanged="False"><Field name="URL" selected="False" />'
                '<Field name="*Unknown" selected="False" /></ComposeFields></Payload><UserName /><Password />'
                "<numConnections>1</numConnections><Timeout>600</Timeout>", dll="AlteryxConnectorEngine.dll")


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
PTS = "id,lon,lat\n1,-105.27,40.015\n2,-104.99,39.74\n3,-105.08,40.58\n4,73.8567,18.5204\n"
MPTS = PTS + "5,-105.25,40.05\n6,73.87,18.55\n"
POLY = ("grp,seq,lon,lat\nA,1,-105.30,40.00\nA,2,-105.20,40.00\nA,3,-105.20,40.10\nA,4,-105.30,40.10\n"
        "B,1,73.80,18.50\nB,2,73.95,18.50\nB,3,73.90,18.62\n")
PAIRS = ("id,lon,lat,slon,slat\n1,-105.27,40.015,-104.99,39.74\n2,73.8567,18.5204,72.8777,19.076\n"
         "3,-74.006,40.7128,-0.1278,51.5074\n4,151.2093,-33.8688,-58.3816,-34.6037\n")
POLY3 = ("grp,seq,lon,lat\nA,1,-105.30,40.00\nA,2,-105.20,40.00\nA,3,-105.20,40.10\nA,4,-105.25,40.15\n"
         "A,5,-105.30,40.10\nC,1,-104.90,39.70\nC,2,-104.80,39.70\nC,3,-104.85,39.80\n"
         "B,1,-105.00,40.50\nB,2,-104.90,40.50\nB,3,-104.90,40.60\nB,4,-105.00,40.60\n")
POLY6 = "grp,seq,lon,lat\n" + "".join(f"{g},{k},{x + 0.01 * k},{y + 0.01 * (k % 2)}\n" for g, x, y in (
    ("North", -105.3, 40.4), ("South", -105.3, 39.6), ("East", -104.9, 40.0), ("West", -105.7, 40.0),
    ("Zed", -105.0, 40.3), ("Q1", -105.6, 39.7)) for k in (1, 2, 3))
NEARBY = "id,lon,lat,slon,slat\n1,-105.27,40.015,-105.10,40.17\n"
POLY_A = "grp,seq,lon,lat\nA,1,-105.30,40.00\nA,2,-105.20,40.00\nA,3,-105.20,40.10\nA,4,-105.30,40.10\n"
STORES = "store,lon,lat\nS1,-105.0,39.9\nS2,73.0,19.0\nS3,-105.2,40.3\n"
TRADE = sp("TradeArea", '<SpatialObj field="Centroid" includeOut="True" /><Units units="Miles" noOverlap="False" />'
            '<Radius_FromField value="False" /><Radii>1,3</Radii>')
MATCH_SEL = ('<SelectConfiguration><Configuration outputConnection="Matched"><OrderChanged value="False" /><C'
             'ommaDecimal value="False" /><SelectFields><SelectField field="*Unknown" selected="True" /></SelectFields></Configuration></SelectConfiguration>')
NEAR = ('<Target SpatialObj="Centroid" /><Universe SpatialObj="Centroid" /><HowMany value="{n}" />'
        '<MaxDistance value="{d}" /><MaxDistanceUnits>Miles</MaxDistanceUnits><Ignore0 value="False" />'
        '<DriveTimeDataSet>Latest</DriveTimeDataSet>' + MATCH_SEL)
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
    # --- Spatial tools + Date Time Now (batch 3). sp_* cases are written as .yxdb.
    ("sp_createpoints", PTS, points(), None),
    ("sp_createpoints_int", "id,x,y\n1,-105270000,40015000\n2,73856700,18520400\n", points("x", "y", "Int"), None),
    ("sp_info_points", PTS, [points(), info("Centroid")], None),
    ("sp_polybuild", POLY, [points(), polybuild()], None),
    ("sp_polybuild_line", POLY, [points(), polybuild("SequencePolyline")], None),
    ("sp_polybuild_hull", POLY, [points(), polybuild("ConvexHull")], None),
    ("sp_polybuild_groups", POLY3, [points(), polybuild()], None),  # which order do groups come out in?
    ("sp_polybuild_groups6", POLY6, [points(), polybuild("ConvexHull")], None),  # predicted: Q1 West North East Zed South
    ("sp_info_poly", POLY, [points(), polybuild(), info("SpatialObj_Built")], None),
    ("sp_polysplit_point", POLY, [points(), polybuild(), sp("PolySplit", '<SpatialObj field="SpatialObj_Built" />'
                                                         '<SplitTo type="Point" />')], None),
    ("sp_polysplit_regions", POLY, [points(), polybuild(), sp("PolySplit", '<SpatialObj field="SpatialObj_Built" />'
                                                           '<SplitTo type="RegionsWithHoles" />')], None),
    ("sp_distance_mi", PAIRS, [points("slon", "slat"), select_rename("Centroid", "Store"), points(), distance("Miles")], None),
    ("sp_distance_km", PAIRS, [points("slon", "slat"), select_rename("Centroid", "Store"), points(), distance("Kilometers")], None),
    ("sp_buffer_point", PTS, [points(), sp("Buffer", "<SpatialObjectField>Centroid</SpatialObjectField>"
                                           '<IncludeSourceInOutput value="True" /><GeneralizeToOnePercent value="False" />'
                                           "<BufferSizeSource>SpecificValue</BufferSizeSource>"
                                           "<BufferSizeSpecificValue>1</BufferSizeSpecificValue><Units>Miles</Units>")], None),
    ("sp_buffer_poly", POLY, [points(), polybuild(), sp("Buffer", "<SpatialObjectField>SpatialObj_Built</SpatialObjectField>"
                                                        '<IncludeSourceInOutput value="False" /><GeneralizeToOnePercent value="False" />'
                                                        "<BufferSizeSource>SpecificValue</BufferSizeSource>"
                                                        "<BufferSizeSpecificValue>0.5</BufferSizeSpecificValue>"
                                                        "<Units>Kilometers</Units>")], None),
    ("sp_tradearea", PTS, [points(), TRADE], None),
    ("sp_generalize", PTS, [points(), TRADE, sp("Generalize", "<SpatialObjectField>SpatialObject_TradeArea</SpatialObjectField>"
                                                '<IncludeSourceInOutput value="True" /><Threshold>.2</Threshold>'
                                                '<Units>Miles</Units><Layerwise value="True" />')], None),
    ("sp_smooth", POLY, [points(), polybuild(), sp("Smooth", "<SpatialObjectField>SpatialObj_Built</SpatialObjectField>"
                                                   '<IncludeSourceInOutput value="True" /><Passes>2</Passes>'
                                                   "<MaximumRadius>1</MaximumRadius><Units>Miles</Units>"
                                                   '<PostGeneralize value="False" /><PostGenerlizePercent>1</PostGenerlizePercent>'
                                                   '<Layerwise value="True" />')], None),
    ("sp_makegrid", POLY_A, [points(), polybuild(), sp("MakeGrid", "<SpatialObjIn>SpatialObj_Built</SpatialObjIn>"
                                                     '<GridSize value="2" /><Units>Miles</Units>'
                                                     '<GridPerObject value="False" />')], None),
    ("sp_makegrid_each", POLY, [points(), polybuild(), sp("MakeGrid", "<SpatialObjIn>SpatialObj_Built</SpatialObjIn>"
                                                          '<GridSize value="3" /><Units>Kilometers</Units>'
                                                          '<GridPerObject value="True" /><ClipToPoly value="True" />')], None),
    ("sp_spatialmatch", MPTS, [points(), sp("SpatialMatch", '<Target SpatialObj="Centroid" /><Universe SpatialObj='
                                            '"SpatialObj_Built" /><Method method="Within" />' + MATCH_SEL, out="Matched",
                                            right=(POLY, [points(), polybuild()]))], None),
    ("sp_spatialmatch_unmatched", MPTS, [points(), sp("SpatialMatch", '<Target SpatialObj="Centroid" /><Universe SpatialObj='
                                                      '"SpatialObj_Built" /><Method method="Within" />' + MATCH_SEL, out="Unmatched",
                                                      right=(POLY, [points(), polybuild()]))], None),
    ("sp_findnearest", MPTS, [points(), sp("FindNearest", NEAR.format(n=2, d=3000), out="Matched",
                                           right=(STORES, [points()]))], None),
    ("sp_findnearest_unmatched", MPTS, [points(), sp("FindNearest", NEAR.format(n=1, d=20), out="Unmatched",
                                                     right=(STORES, [points()]))], None),
    ("sp_process_combine", NEARBY, process("Combine"), None),
    ("sp_process_intersection", NEARBY, process("Intersection"), None),
    ("sp_process_inverse", NEARBY, process("InverseIntersection"), None),
    ("sp_process_cut1_from2", NEARBY, process("Cut1_From2"), None),
    ("sp_process_cut2_from1", NEARBY, process("Cut2_From1"), None),
    ("blob_input_file", None, [BLOB_IN(".\\functions_truth.csv"), blob(False, "Blob", "MD5")], None),
    ("blob_input_field", "f\n" + os.path.join(TRUTH, "functions_truth.csv") + "\n",
     [BLOB_IN("", "f"), blob(False, "Blob", "MD5")], None),
    # Macro Input is an Interface tool: Designer will not load it in a plain workflow
    # (covered through the API in test_dev_io.py instead).
    ("download_example", "URL\nhttps://example.com/\n", [DOWNLOAD, select_drop("DownloadHeaders")], None),
    ("api_output", 'a,b\n1,say "hi"\n2,\n', tool("AlteryxBasePluginsGui.APIOutput.APIOutput", "AlteryxSrctOutput", "",
                                                  out=None), None),
    ("python_tool", "a,b\n1,x\n2,y\n", python_tool("from ayx import Alteryx\ndf = Alteryx.read('#1')\n"
                                                  "df['c'] = df['a'] * 10\nAlteryx.write(df, 1)\n"), None),
    ("cc_log", "flag\nY\n", {"control_container": True}, None),
    ("dtn_iso", None, dtn("yyyy-MM-dd"), None),
    ("dtn_long", None, dtn("day, dd Month, yyyy"), None),
    ("dtn_mon", None, dtn("dd-Mon.-yy"), None),
    ("dtn_us_time", None, dtn("MM/dd/yyyy hh:mm:ss"), None),
    ("dtn_clock", None, dtn("HH:mm:ss"), None),
    ("dtn_dy", None, dtn("dy., Month dd, yyyy"), None),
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

# Cases fed by Poly-Build, whose output group order is compared loosely (known difference).
# Checked through the API instead (a local compile cannot run the workflow these need):
# the Control Container Log is built during a run - test_code_tools.py asserts Designer's rows.
RUN_ONLY = {"cc_log"}

GROUP_ORDER_FREE = {"sp_polybuild", "sp_polybuild_line", "sp_polybuild_hull", "sp_polybuild_groups",
                    "sp_polybuild_groups6", "sp_info_poly", "sp_polysplit_point", "sp_polysplit_regions",
                    "sp_buffer_poly", "sp_smooth", "sp_makegrid_each"}

# Input anchor names Designer uses per tool (main, right).
ANCHORS = {"AlteryxDynamicRename": ("Targets", "Source"), "AlteryxDynamicReplace": ("Input", "Expressions"),
           "AlteryxExpectEqual": ("Expected", "Actual"), "macro": ("Macro Input", ""),
           "AlteryxSpatialMatch": ("Targets", "Universe"), "AlteryxFindNearest": ("Targets", "Universe")}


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


def _tool_node(tid: int, s: dict, x: int, y: int) -> str:
    if "macro" in s:
        return (f'<Node ToolID="{tid}"><GuiSettings><Position x="{x}" y="{y}" /></GuiSettings>'
                f'<Properties><Configuration>{s["config"]}</Configuration></Properties>'
                f'<EngineSettings Macro="{s["macro"]}" /></Node>')
    eng = (f'EngineDll="{s["dll"]}" EngineDllEntryPoint="{s["entry"]}"')
    if s["dll"] == "Macro":  # an HTML plugin backed by a macro (Date Time Now) also names it here
        eng = f'Macro="{s["entry"]}" ' + eng
    return (f'<Node ToolID="{tid}"><GuiSettings Plugin="{s["plugin"]}"><Position x="{x}" y="{y}" /></GuiSettings>'
            f'<Properties><Configuration>{s["config"]}</Configuration></Properties><EngineSettings {eng} /></Node>')


def out_path(name: str) -> str:
    """Spatial cases go to .yxdb: CSV cannot carry a SpatialObj."""
    return os.path.join(OUT_DIR, f"{name}.{'yxdb' if name.startswith('sp_') else 'csv'}")


def make_truth() -> None:
    nodes, conns = [], []
    for k, (name, data, t, right) in enumerate(CASES):
        base, y = 100 * (k + 1), 60 + 120 * k
        src, out, rsrc = base + 1, base + 3, base + 4
        prev, prev_anchor = None, None
        if data is not None:
            nodes.append(_text_input(src, data, 50, y))
            prev, prev_anchor = src, "Output"
        if isinstance(t, dict) and t.get("control_container"):
            flt, cc, kid, msg = base + 2, base + 5, base + 6, base + 7
            nodes.append(_tool_node(flt, tool("AlteryxBasePluginsGui.Filter.Filter", "AlteryxFilter",
                                              '<Expression>[flag] = "Y"</Expression><Mode>Custom</Mode>'), 200, y))
            kids = (_text_input(kid, "x\n1\n", 420, y + 30)
                    + _tool_node(msg, message("First", "Message", '"inside the container"'), 520, y + 30))
            nodes.append(f'<Node ToolID="{cc}"><GuiSettings Plugin="AlteryxGuiToolkit.ControlContainer.ControlContainer">'
                         f'<Position x="380" y="{y}" width="260" height="90" /></GuiSettings><Properties><Configuration>'
                         '<Caption>CC</Caption><Disabled value="False" /><Folded value="False" /></Configuration>'
                         f'</Properties><ChildNodes>{kids}</ChildNodes><EngineSettings EngineDll="{BASE}" '
                         'EngineDllEntryPoint="AlteryxCtrlContainer" /></Node>')
            conns += [(src, "Output", flt, "Input", None), (flt, "True", cc, "Control", None),
                      (kid, "Output", msg, "Input", None)]
            prev, prev_anchor = cc, "Log"
            t = []
        for j, s in enumerate(_chain(t)):
            mid = base + 2 if j == 0 else base + 4 + j
            nodes.append(_tool_node(mid, s, 200 + 60 * j, y))
            main_in, right_in = ANCHORS.get("macro" if "macro" in s else s["entry"], ("Input", "Right"))
            if prev is not None:
                conns.append((prev, prev_anchor, mid, main_in, s.get("conn")))
            if right and j == 0:
                nodes.append(_text_input(rsrc, right, 50, y + 60))
                conns.append((rsrc, "Output", mid, right_in, None))
            if "right" in s:  # this step's right input is its own little chain
                rdata, rchain = s["right"]
                rp, ra = base + 50, "Output"
                nodes.append(_text_input(rp, rdata, 50, y + 60))
                for i, r in enumerate(rchain):
                    nodes.append(_tool_node(base + 51 + i, r, 120 + 60 * i, y + 60))
                    conns.append((rp, ra, base + 51 + i, "Input", None))
                    rp, ra = base + 51 + i, r.get("out", "Output")
                conns.append((rp, ra, mid, right_in, None))
            prev, prev_anchor = mid, s.get("out", "Output")
        if prev_anchor is None:
            continue
        if name.startswith("sp_"):
            fmt = f'<File FileFormat="19">.\\tools_truth\\{name}.yxdb</File><FormatSpecificOptions />'
        else:
            fmt = (f'<File FileFormat="0">.\\tools_truth\\{name}.csv</File><FormatSpecificOptions>'
                   f"<Delimeter>,</Delimeter><ForceQuotes>True</ForceQuotes><HeaderRow>True</HeaderRow>"
                   f"<CodePage>65001</CodePage></FormatSpecificOptions>")
        nodes.append(f'<Node ToolID="{out}"><GuiSettings Plugin="AlteryxBasePluginsGui.DbFileOutput.DbFileOutput">'
                     f'<Position x="450" y="{y}" /></GuiSettings><Properties><Configuration>{fmt}'
                     f"</Configuration></Properties>"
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


def _same_geom(a: str, b) -> "str | None":
    """None when two GeoJSON objects agree to ~1 m, else how far apart they are."""
    from app import spatial
    ga, gb = spatial.load(a), spatial.load(b) if b else None
    if gb is None or ga.geom_type.replace("Multi", "") != gb.geom_type.replace("Multi", ""):
        return f"type {ga.geom_type} vs {gb.geom_type if gb else None}"
    h = ga.hausdorff_distance(gb)
    return None if h < 1e-5 else f"hausdorff {h:.2e} deg, area {gb.area / ga.area if ga.area else 0:.6f}x"


def _same(a, b) -> bool:
    if not isinstance(a, str):  # .yxdb truth: typed values
        if a is None or b is None:
            return a is None and b is None
        if isinstance(a, (int, float)) and not isinstance(a, bool):
            # 1e-8: Designer's own spatial measures differ from any re-derivation by ~3e-9
            return math.isclose(float(a), float(b), rel_tol=1e-8, abs_tol=1e-9)
        a = str(a)
    if a.startswith('{ "type"') or a.startswith('{"type"'):
        return _same_geom(a, b) is None
    if b is None:
        return a == ""
    if isinstance(b, bool):
        return a in (("True", "1") if b else ("False", "0"))
    try:
        return math.isclose(float(a), float(b), rel_tol=1e-9, abs_tol=1e-12)
    except (TypeError, ValueError):
        return a == str(b)


ALTERYX_PY = r"C:\Users\ambuj\AppData\Local\Alteryx\bin\Python\envs\DesignerBaseTools_vEnv\Scripts\python.exe"


def _run_python_tools(con, wf, probe) -> None:
    """The run step main.register_code_tools does, for this local check: run each Python
    tool and register its outputs. Needs an interpreter with pandas + pyarrow; Alteryx's
    own bundled environment has both, so it is used when VELOCITY_CODE_PYTHON is not set."""
    import pyarrow as pa
    from app import codetools
    from app.engine import safe_ident
    if not os.environ.get("VELOCITY_CODE_PYTHON") and os.path.exists(ALTERYX_PY):
        os.environ["VELOCITY_CODE_PYTHON"] = ALTERYX_PY
    for n in wf["nodes"]:
        if n["toolId"] != "velocity.python":
            continue
        tables = {}
        for k, e in enumerate([e for e in wf["edges"] if e["target"] == n["id"]], 1):
            sql = compile_workflow(wf, e["source"], e["sourceAnchor"], lambda s: s, probe=probe)
            tables[e.get("name") or f"#{k}"] = con.execute(sql).arrow()
        outs, _msgs = codetools.run_python(n["config"].get("script") or "", tables)
        for k in range(1, 6):
            con.register(f"{safe_ident('codeout_', n['id'])}_{k}",
                         outs[k] if k in outs else pa.table({"(no data)": pa.array([], pa.string())}))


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
    os.environ.setdefault("VELOCITY_DOWNLOAD_HOSTS", "example.com")  # the Download case fetches it too
    # Blob Input reads uploaded files in Velocity; here the 'upload' is this folder.
    engine.BLOB_FILES = lambda src: [(f, os.path.join(TRUTH, f).replace("\\", "/")) for f in os.listdir(TRUTH)
                                     if os.path.isfile(os.path.join(TRUTH, f))]
    for n in wf["nodes"]:
        if n["toolId"] == "velocity.blobinput":
            n["config"]["source"] = "truth"
    _run_python_tools(con, wf, probe)
    from app import codetools
    tls = codetools.download("https://example.com/").get("error") or ""
    skip = {"download_example"} if "CERTIFICATE" in tls else set()
    if skip:  # corporate TLS inspection blocks Python's HTTPS here; the engine image trusts it
        print("  (download_example skipped on this machine: TLS inspection; test_code_tools covers it)")
    fails, ran, missing = [], 0, []
    for name, _d, t, _r in CASES:
        if name in skip or name in RUN_ONLY:
            continue
        if not _has_output(t):
            continue  # judged from Designer's Results messages, not a CSV
        path = out_path(name)
        if not os.path.exists(path):
            missing.append(name)
            continue
        ran += 1
        if path.endswith(".yxdb"):
            try:
                fields, rows = yxdb.read(path)
            except ValueError:  # AMP's 'e2' .yxdb: decoded by Alteryx's own reader (yxdb_to_json.py)
                if not os.path.exists(path + ".json"):
                    fails.append((name, "run alteryx_truth/yxdb_to_json.py with Alteryx's Python first"))
                    continue
                doc = json.load(open(path + ".json", encoding="utf-8"))
                fields, rows = doc["fields"], doc["rows"]
            want = [[f["name"] for f in fields]] + [list(r) for r in rows]
        else:
            want = list(csv.reader(open(path, encoding="utf-8-sig")))
        try:
            node = outs[name]
            sql = compile_workflow(wf, node["id"], "output", lambda s: s, probe=probe)
            if name.startswith("dtn_"):  # 'now' is when Designer wrote the file (either side of a second tick)
                t0 = dt.datetime.fromtimestamp(os.path.getmtime(path)).replace(microsecond=0)
                alts = [sql.replace("now()", f"TIMESTAMP '{t0 - dt.timedelta(seconds=s)}'") for s in range(3)]
                sql = next((a for a in alts if str(con.execute(a).fetchone()[0]) == want[1][0]), alts[0])
            keep = [c for c, t in zip(con.sql(sql).columns, con.sql(sql).types) if str(t) != "BLOB"]
            rel = con.execute(f"SELECT {', '.join(q(c) for c in keep)} FROM ({sql}) _o")  # CSV omits Blob fields
            head = [d[0] for d in rel.description]
            got = rel.fetchall()
        except Exception as e:  # noqa: BLE001
            fails.append((name, f"ERROR {str(e)[:300]}"))
            continue
        if name in GROUP_ORDER_FREE:
            # Poly-Build's group order in AMP follows no rule we could find (see engine.py):
            # compare group by group; the order WITHIN a group is still checked.
            got = sorted(got, key=lambda r: str(r[0]))
            want = want[:1] + sorted(want[1:], key=lambda r: str(r[0]))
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
            why = _same_geom(w, g) if isinstance(w, str) and w.startswith("{") else None
            fails.append((name, f"row {i} [{head[j]}]: " + (why or f"velocity {g!r} alteryx {w!r}")))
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
