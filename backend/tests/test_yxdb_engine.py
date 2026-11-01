""".yxdb through the running engine: upload as an Input, export from an Output.

The exported file is opened with ALTERYX's own reader (bin/PyYXDBReader.pyd) via
alteryx_truth/yxdb_readback.py, so "Designer can open what Velocity writes" is
checked, not assumed. Engine must be up (VELOCITY_API); Alteryx install optional
(the read-back step is skipped without it).
    python backend/tests/test_yxdb_engine.py
"""
import glob
import json
import os
import subprocess
import sys
import tempfile
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, ".."))
from harness import API, WF, Suite, auth_headers, rows_of, upload_bytes  # noqa: E402
from app import yxdb  # noqa: E402

AYX = os.environ.get("ALTERYX_HOME", os.path.expandvars(r"%LOCALAPPDATA%\Alteryx"))
AYX_PY = os.path.join(AYX, "bin", "Python", "python-3.10.18-embed-amd64", "python.exe")
S = Suite(".yxdb through the engine")
T = "yxdb"

sample = next(iter(glob.glob(os.path.join(AYX, "Samples", "**", "City Populations.yxdb"), recursive=True)), None)
if not sample:
    print("SKIP: needs Alteryx's sample City Populations.yxdb")
    sys.exit(0)

fields, rows = yxdb.read(sample)
rows = list(rows)
ds = upload_bytes("City Populations.yxdb", open(sample, "rb").read())["id"]
w = WF()
src = w.src(ds)
res = w.run(src, limit=5)
S.check(T, "upload: column names", [c["name"] for c in res["schema"]], [f["name"] for f in fields])
S.check(T, "upload: row count", res["total"], len(rows))
S.check(T, "upload: first row values", list(rows_of(res)[0].values()), rows[0])

out = w.node("velocity.output", {"path": "cities.yxdb", "format": "yxdb"})
w.edge(src, out)
req = urllib.request.Request(f"{API}/api/export/file", method="POST",
                             data=json.dumps({"workflow": w.json(), "nodeId": out, "format": "yxdb",
                                              "name": "cities.yxdb"}).encode(),
                             headers={"Content-Type": "application/json", **auth_headers()})
tmp = tempfile.mkdtemp(prefix="yxdb_export_")
path = os.path.join(tmp, "cities.yxdb")
with urllib.request.urlopen(req, timeout=300) as r:
    open(path, "wb").write(r.read())
f2, r2 = yxdb.read(path)
r2 = list(r2)
S.check(T, "export: Velocity reads its own file back", (len(r2), r2[0], r2[-1]), (len(rows), rows[0], rows[-1]))

if os.path.exists(AYX_PY):
    truth = os.path.join(tmp, "truth.json")
    json.dump({"file": sample, "meta": [{"name": f["name"], "type": f["type"]} for f in fields],
               "n": len(rows), "rows": rows}, open(truth, "w"))
    json.dump([{"written": path, "truth": truth}], open(os.path.join(tmp, "manifest.json"), "w"))
    out_txt = subprocess.run([AYX_PY, os.path.join(HERE, "alteryx_truth", "yxdb_readback.py"), tmp],
                             capture_output=True, text=True).stdout
    S.check(T, "export: Alteryx's own reader opens it with identical values", out_txt.strip().splitlines()[-1],
            "Alteryx read back 1/1 Velocity-written files identically")
sys.exit(1 if S.summary() else 0)
