"""Workflow Configuration (Designer: Workflow > Runtime / Constants) on the engine.

Evidence: designer/workflows/workflow-configuration.html in the Alteryx help.
Runs on DuckDB directly — no Docker needed:  python backend/tests/test_workflow_config.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import duckdb  # noqa: E402

from app import ayx_functions  # noqa: E402
from app.engine import apply_settings, compile_workflow  # noqa: E402

CON = duckdb.connect()
ayx_functions.register(CON)
FAILS = []


def check(name, got, want):
    print(f"  [{'OK  ' if got == want else 'FAIL'}] {name}")
    if got != want:
        FAILS.append(name)
        print(f"         want {want!r}\n         got  {got!r}")


def wf(settings, formula="[User.Rate] * [n]"):
    return {"name": "cfg", "settings": settings, "nodes": [
        {"id": "in", "toolId": "velocity.textinput", "config": {"csv": "n,city\n1,Pune\n2,Delhi\n3,Mumbai\n"}},
        {"id": "f", "toolId": "velocity.formula", "config": {"formulas": [
            {"target": "x", "type": "auto", "expression": formula}]}},
        {"id": "b", "toolId": "velocity.browse", "config": {}},
        {"id": "o", "toolId": "velocity.output", "config": {"path": "%User.Folder%\\out.csv"}},
    ], "edges": [
        {"id": "e1", "source": "in", "sourceAnchor": "output", "target": "f", "targetAnchor": "input"},
        {"id": "e2", "source": "f", "sourceAnchor": "output", "target": "b", "targetAnchor": "input"},
        {"id": "e3", "source": "f", "sourceAnchor": "output", "target": "o", "targetAnchor": "input"},
    ]}


def rows(w, node="f"):
    return CON.execute(compile_workflow(w, node, "output", lambda s: s)).fetchall()


consts = [{"name": "User.Rate", "value": "10", "numeric": True},
          {"name": "User.Label", "value": "West", "numeric": False},
          {"name": "User.Folder", "value": "C:\\Reports", "numeric": False}]

check("numeric user constant in a formula", [r[2] for r in rows(wf({"constants": consts}))], [10, 20, 30])
check("text user constant in a formula",
      [r[2] for r in rows(wf({"constants": consts}, '[User.Label] + "-" + [city]'))][0], "West-Pune")
check("engine constant resolves", isinstance(rows(wf({"constants": consts}, "[Engine.TempFilePath]"))[0][2], str), True)
check("record limit caps every input", len(rows(wf({"constants": consts, "recordLimit": 2}))), 2)
s = apply_settings(wf({"constants": consts, "disableBrowse": True, "disableOutput": True}))
by = {n["id"]: n["config"] for n in s["nodes"]}
check("disable all Browse", by["b"].get("disabled"), True)
check("disable all Output", by["o"].get("disabled"), True)
check("%User.X% substitutes into text settings", by["o"]["path"], "C:\\Reports\\out.csv")
check("no settings -> workflow untouched", apply_settings(wf({}))["nodes"][1]["config"].get("disabled"), None)

print(f"\nWorkflow Configuration: {8 - len(FAILS)}/8 pass")
sys.exit(1 if FAILS else 0)
