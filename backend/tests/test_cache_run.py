"""Cache and Run Workflow (designer/workflows/workflow-optimization.html).
Engine must be up:  python backend/tests/test_cache_run.py"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import API, WF, Suite, auth_headers, upload_csv  # noqa: E402

S = Suite("Cache and Run")
T = "Cache and Run"
DS = upload_csv("cache_run.csv", "a,b\n3,x\n1,y\n2,x\n")


def run(wf):
    req = urllib.request.Request(f"{API}/api/run/graph", data=json.dumps({"workflow": wf}).encode(),
                                 headers={"Content-Type": "application/json", **auth_headers()})
    with urllib.request.urlopen(req, timeout=300) as r:
        ev = [json.loads(line) for line in r]
    return {e["nodeId"]: e for e in ev if "nodeId" in e and e.get("status") != "start"}


def build(expr):
    w = WF()
    src = w.src(DS)
    f = w.chain(src, ("velocity.formula", {"formulas": [{"target": "c", "type": "auto", "expression": expr}]}))
    s = w.chain(f, ("velocity.sort", {"keys": [{"column": "a", "dir": "asc"}], "cacheRun": True}))
    b = w.chain(s, ("velocity.browse", {}))
    side = w.chain(src, ("velocity.browse", {}))  # the input also feeds a second branch
    return w.json(), src, f, s, b, side


wf, src, f, s, b, side = build("[a] * 10")
r1 = run(wf)
S.check(T, "first run computes the cached tool", (r1[s]["status"], r1[s].get("cached")), ("done", None))
r2 = run(wf)
S.check(T, "second run reads the cache", (r2[s]["status"], r2[s].get("cached"), r2[s]["rows"]), ("done", True, 3))
S.check(T, "tool upstream of the cache is skipped", r2[f]["status"], "skipped")
S.check(T, "downstream still runs on the cached rows", (r2[b]["status"], r2[b]["rows"]), ("done", 3))
S.check(T, "an input that feeds another branch still runs", r2[src]["status"], "done")
wf3 = build("[a] * 100")[0]
r3 = run(wf3)
S.check(T, "editing an upstream tool invalidates the cache", (r3[f]["status"], r3[s].get("cached")), ("done", None))
sys.exit(1 if S.summary() else 0)
