"""Run with ALTERYX's Python: decode each .yxdb Designer wrote (AMP writes the newer
'e2' format) with Alteryx's own PyYXDBReader into <file>.yxdb.json for the truth check.

  <Alteryx>\\bin\\Python\\python-3.10.18-embed-amd64\\python.exe yxdb_to_json.py <folder>
"""
import base64
import glob
import json
import os
import sys

BIN = os.path.dirname(os.path.dirname(os.path.dirname(sys.executable)))  # <Alteryx>/bin
sys.path.insert(0, BIN)
os.add_dll_directory(BIN)
import PyYXDBReader as m  # noqa: E402

folder = os.path.abspath(sys.argv[1])
for f in sorted(glob.glob(os.path.join(folder, "*.yxdb"))):
    y = m.AlteryxYXDB()
    y.open(f)
    fields = [{"name": d["name"], "type": str(d["type"]).split(".")[-1], "size": d["size"], "scale": d["scale"]}
              for d in y.get_record_meta()]
    rows = []
    for _ in range(y.get_num_records()):
        rows.append([base64.b64encode(v).decode() if isinstance(v, (bytes, bytearray)) else v for v in y.read_record()])
    y.close()
    json.dump({"fields": fields, "rows": rows}, open(f + ".json", "w", encoding="utf-8"), default=str)
    print("ok", os.path.basename(f), len(rows))
