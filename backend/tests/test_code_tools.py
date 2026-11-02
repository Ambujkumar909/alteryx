"""Python / R / Run Command / Download / API Output / Control Container — through the API.

These tools run code or reach the network on the server, so they are OFF by default.
This suite expects the test stack to switch some on (and leaves others off on purpose):
  VELOCITY_ALLOW_CODE=python,runcommand   VELOCITY_RUNCOMMAND_ALLOW=cp
  VELOCITY_DOWNLOAD_HOSTS=example.com,localhost
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import API, auth_headers, Suite, WF as Wf, _post_json, rows_of  # noqa: E402

S = Suite("Python, R, Run Command, Download, API Output, Control Container — via the API")


def run_graph(wf) -> dict:
    req = urllib.request.Request(API + "/api/run/graph", data=json.dumps({"workflow": wf}).encode(),
                                 headers={"Content-Type": "application/json", **auth_headers()})
    with urllib.request.urlopen(req) as r:
        return {e["nodeId"]: e for e in map(json.loads, r) if "nodeId" in e}


def run(wf, nid, anchor="output"):
    try:
        return rows_of(_post_json("/api/run", {"workflow": wf, "nodeId": nid, "anchor": anchor, "limit": 100}))
    except Exception as e:  # noqa: BLE001
        return f"ERROR {e}"


DATA = {"csv": "a,b\n1,x\n2,y\n3,z\n"}

# ---- Python: Designer's ayx API over pandas -----------------------------------------
w = Wf()
w.node("velocity.textinput", DATA, nid="ti")
w.node("velocity.python", {"script": "from ayx import Alteryx\ndf = Alteryx.read('#1')\n"
                                     "df['c'] = df['a'] * 10\nAlteryx.write(df, 1)\n"
                                     "Alteryx.write(df[['b']].head(1), 2)\nprint('rows', len(df))"}, nid="py")
w.edge("ti", "py")
S.check("Python", "Alteryx.read / write round-trips the data", [r["c"] for r in run(w.json(), "py", "output1")],
        [10, 20, 30])
S.check("Python", "a second output anchor", run(w.json(), "py", "output2"), [{"b": "x"}])
ev = run_graph(w.json())
S.check("Python", "Designer's SUCCESS lines and print() land in the Messages panel",
        [m["text"] for m in ev.get("py", {}).get("messages", [])],
        ['SUCCESS: reading input data "#1"', "SUCCESS: writing outgoing connection data 1",
         "SUCCESS: writing outgoing connection data 2", "rows 3"])
w_bad = Wf()
w_bad.node("velocity.textinput", DATA, nid="ti")
w_bad.node("velocity.python", {"script": "raise SystemExit('boom')"}, nid="py")
w_bad.edge("ti", "py")
S.check("Python", "a failing script is an error with its message", "boom" in str(run(w_bad.json(), "py", "output1")),
        True)

# ---- R: switched off on this stack (and R is not installed) -> clear refusal ---------
w_r = Wf()
w_r.node("velocity.textinput", DATA, nid="ti")
w_r.node("velocity.r", {"script": "write.Alteryx(read.Alteryx('#1'), 1)"}, nid="r")
w_r.edge("ti", "r")
S.check("R", "refused while switched off on the server", "switched off" in str(run(w_r.json(), "r", "output1")), True)

# ---- Run Command: only allowlisted programs --------------------------------------------
w_c = Wf()
w_c.node("velocity.textinput", DATA, nid="ti")
w_c.node("velocity.runcommand", {"command": "cp", "arguments": "in.csv out.csv", "writeSource": "in.csv",
                                 "readResults": "out.csv"}, nid="cmd")
w_c.edge("ti", "cmd")
S.check("Run Command", "write source -> program -> read results", [r["b"] for r in run(w_c.json(), "cmd")],
        ["x", "y", "z"])
w_c2 = Wf()
w_c2.node("velocity.textinput", DATA, nid="ti")
w_c2.node("velocity.runcommand", {"command": "rm", "arguments": "-rf /data", "readResults": "out.csv"}, nid="cmd")
w_c2.edge("ti", "cmd")
S.check("Run Command", "a program not on the allowlist is refused", "allowlist" in str(run(w_c2.json(), "cmd")), True)

# ---- Download: allowlisted public hosts only -------------------------------------------
w_d = Wf()
w_d.node("velocity.textinput", {"csv": "URL\nhttps://example.com/\nhttp://localhost:8000/api/health\n"
                                       "https://www.alteryx.com/\n"}, nid="ti")
w_d.node("velocity.download", {"urlField": "URL"}, nid="dl")
w_d.edge("ti", "dl")
rows = run(w_d.json(), "dl")
if isinstance(rows, list) and len(rows) == 3:
    S.check("Download", "an allowlisted public page arrives", "Example Domain" in (rows[0]["DownloadData"] or ""), True)
    S.check("Download", "the server's own network is never reachable",
            rows[1]["DownloadData"] is None and "not a public address" in (rows[1]["DownloadHeaders"] or ""), True)
    S.check("Download", "a host off the allowlist is refused",
            rows[2]["DownloadData"] is None and "allowlist" in (rows[2]["DownloadHeaders"] or ""), True)
else:
    S.check("Download", "three rows back", rows, "3 rows")

# ---- API Output: quoted CSV lines in the Messages panel --------------------------------
w_a = Wf()
w_a.node("velocity.textinput", {"csv": 'a,b\n1,say "hi"\n2,\n'}, nid="ti")
w_a.node("velocity.apioutput", {}, nid="api")
w_a.edge("ti", "api")
S.check("API Output", "field names, then rows, quote-qualified",
        [m["text"] for m in run_graph(w_a.json()).get("api", {}).get("messages", [])],
        ['"a","b"', '"1","say ""hi"""', '"2","[Null]"'])  # exactly what Designer printed

# ---- Control Container: gating + Log ---------------------------------------------------
w_cc = Wf()
w_cc.node("velocity.textinput", {"csv": "flag\nN\n"}, nid="ti")
w_cc.node("velocity.filter", {"mode": "expression", "expression": '[flag] = "Y"'}, nid="f")
w_cc.node("velocity.controlcontainer", {}, nid="10")
w_cc.node("velocity.controlcontainer", {}, nid="20")
w_cc.node("velocity.textinput", {"csv": "x\n1\n", "controlContainer": "10"}, nid="11")
w_cc.node("velocity.message", {"when": "First", "type": "Message", "expression": '"inside Y"',
                               "controlContainer": "10"}, nid="12")
w_cc.node("velocity.textinput", {"csv": "x\n1\n", "controlContainer": "20"}, nid="21")
w_cc.node("velocity.message", {"when": "First", "type": "Warning", "expression": '"inside N"',
                               "controlContainer": "20"}, nid="22")
w_cc.edge("ti", "f")
w_cc.edge("f", "10", "true", "control")
w_cc.edge("f", "20", "false", "control")
w_cc.edge("11", "12")
w_cc.edge("21", "22")
ev = run_graph(w_cc.json())
S.check("Control Container", "no records on the Control input: its tools do not run",
        ev.get("12", {}).get("status"), "skipped")
S.check("Control Container", "records on the Control input: its tools run", ev.get("22", {}).get("status"), "done")
w_cc.node("velocity.browse", {}, nid="log20")
w_cc.edge("20", "log20", "log", "input")
S.check("Control Container", "the Log: activated, the tools' messages, completed",
        [(r["ToolID"], r["MessageType"], r["Message"]) for r in run(w_cc.json(), "20", "log")],
        [(20, "Info", "Control Container Activated."), (20, "Info", "Control Container Completed.")])
ev = run_graph(w_cc.json())
S.check("Control Container", "in a run, the Log carries the messages of the tools inside",
        ev.get("20", {}).get("rows"), 4)  # Designer: Activated, '1 record was output', the message, Completed
S.check("Control Container", "Text Input reports its records as Designer does",
        ev.get("21", {}).get("messages"), [{"level": "info", "text": "1 record was output"}])

sys.exit(1 if S.summary() else 0)
