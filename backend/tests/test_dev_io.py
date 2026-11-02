"""Blob Input / Blob Output / Macro Input / In-DB Browse + Transpose / Spatial — through the API.

Needs the running stack (docker compose): the In-DB cases query the compose Postgres
(host 'db') with an inline SELECT, so no table is created there.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import sys
import urllib.request
import uuid
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import API, auth_headers, Suite, WF as Wf, _post_json, rows_of  # noqa: E402

S = Suite("Blob I/O, Macro Input, In-DB Browse/Transpose, Spatial — via the API")
FILES = {"a.txt": b"hello", "b.csv": b"x,y\n1,2\n"}


def upload_bundle(files: dict) -> str:
    boundary = "----velocity" + uuid.uuid4().hex
    body = io.BytesIO()
    for name, data in files.items():
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="files"; filename="{name}"\r\n'
                   f"Content-Type: application/octet-stream\r\n\r\n".encode() + data + b"\r\n")
    body.write(f"--{boundary}--\r\n".encode())
    req = urllib.request.Request(API + "/api/bundles", data=body.getvalue(),
                                 headers={"Content-Type": f"multipart/form-data; boundary={boundary}", **auth_headers()})
    with urllib.request.urlopen(req) as r:
        return json.loads(r.read())["id"]


def run_graph(wf) -> dict:
    req = urllib.request.Request(API + "/api/run/graph", data=json.dumps({"workflow": wf}).encode(),
                                 headers={"Content-Type": "application/json", **auth_headers()})
    with urllib.request.urlopen(req) as r:
        return {e["nodeId"]: e for e in map(json.loads, r) if "nodeId" in e}


def run(wf, nid) -> list:
    return rows_of(_post_json("/api/run", {"workflow": wf, "nodeId": nid, "anchor": "output", "limit": 100}))


# ---- Blob Input -> Blob Convert (MD5) --------------------------------------
bid = upload_bundle(FILES)
w = Wf()
w.node("velocity.blobinput", {"source": bid}, nid="bi")
w.node("velocity.blobconvert", {"toBlob": False, "field": "Blob", "mode": "md5"}, nid="md5")
w.edge("bi", "md5")
got = sorted(r["Blob"] for r in run(w.json(), "md5"))  # Designer outputs only the Blob field
S.check("Blob Input", "reads every file of the bundle, bytes intact (MD5)", got,
        sorted(hashlib.md5(v).hexdigest() for v in FILES.values()))

# ---- Blob Output: files land in a new bundle, downloadable as a zip ----------
w2 = Wf()
w2.node("velocity.textinput", {"csv": "FileName\na.txt\nb.csv\n"}, nid="names")
w2.node("velocity.blobinput", {"source": bid, "field": "FileName"}, nid="bi")
w2.node("velocity.bloboutput", {"blobField": "Blob", "nameField": "FileName", "modify": "FileName"}, nid="bo")
w2.edge("names", "bi")
w2.edge("bi", "bo")
ev = run_graph(w2.json())
msg = " ".join(m["text"] for m in ev.get("bo", {}).get("messages", []))
S.check("Blob Output", "reports the bundle it wrote", "2 files written" in msg, True)
out_bid = msg.split("(id ")[1][:12] if "(id " in msg else ""
if out_bid:
    req = urllib.request.Request(f"{API}/api/bundles/{out_bid}/download", headers=auth_headers())
    with urllib.request.urlopen(req) as r:
        z = zipfile.ZipFile(io.BytesIO(r.read()))
    S.check("Blob Output", "the zip holds the same files and bytes", {n: z.read(n) for n in z.namelist()}, FILES)

# ---- Macro Input (a macro run on its own plays its template rows) -----------
w3 = Wf()
w3.node("velocity.macroinput", {"csv": "a,b\n1,x\n2,y\n"}, nid="mi")
w3.node("velocity.macrooutput", {}, nid="mo")
w3.edge("mi", "mo")
S.check("Macro Input", "template rows flow to Macro Output", [(r["a"], r["b"]) for r in run(w3.json(), "mo")],
        [(1, "x"), (2, "y")])

# ---- In-DB Transpose + Browse on Postgres -----------------------------------
conn = _post_json("/api/connections", {"name": "indb-test", "type": "postgres", "host": "db", "port": 5432,
                                      "database": "velocity", "user": "velocity", "password": "velocity"})
cid = conn["id"]
try:
    q = "SELECT 1 AS id, 10 AS x, 20 AS y UNION ALL SELECT 2, 30, 40"
    w4 = Wf()
    w4.node("velocity.indb.connect", {"connId": cid, "query": q}, nid="c")
    w4.node("velocity.indb.transpose", {"keys": ["id"], "data": ["x", "y"]}, nid="t")
    w4.node("velocity.indb.stream", {}, nid="s")
    w4.node("velocity.indb.browse", {"n": 1}, nid="b")
    w4.edge("c", "t")
    w4.edge("t", "s")
    w4.edge("c", "b")
    rows = sorted((r["id"], r["Name"], str(r["Value"])) for r in run(w4.json(), "s"))
    S.check("Transpose In-DB", "keys stay; each data field becomes Name/Value",
            rows, [(1, "x", "10"), (1, "y", "20"), (2, "x", "30"), (2, "y", "40")])
    S.check("Browse In-DB", "shows the first N records", len(run(w4.json(), "b")), 1)
finally:
    req = urllib.request.Request(f"{API}/api/connections/{cid}", method="DELETE", headers=auth_headers())
    urllib.request.urlopen(req).read()

# ---- Spatial runs inside the engine container (shapely present) -------------
w5 = Wf()
w5.node("velocity.textinput", {"csv": "lon,lat,slon,slat\n-105.27,40.015,-104.99,39.74\n"}, nid="ti")
w5.node("velocity.createpoints", {"x": "slon", "y": "slat"}, nid="p1")
w5.node("velocity.select", {"grid": {"order": ["Centroid"], "cols": {"Centroid": {"keep": True, "rename": "Store"}}},
                            "unknown": True}, nid="rn")
w5.node("velocity.createpoints", {"x": "lon", "y": "lat"}, nid="p2")
w5.node("velocity.distance", {"source": "Centroid", "dest": "Store", "outputDistance": True, "cardinal": True,
                              "units": "Miles"}, nid="d")
for a, b in (("ti", "p1"), ("p1", "rn"), ("rn", "p2"), ("p2", "d")):
    w5.edge(a, b)
r = run(w5.json(), "d")[0]
S.check("Spatial", "Boulder -> Denver miles, as Designer prints", round(r["DistanceMiles"], 6), 24.099785)
S.check("Spatial", "cardinal direction", r["Direction"], "SE")

sys.exit(1 if S.summary() else 0)
