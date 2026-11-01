""".yxdb reader vs Alteryx's OWN reader, on every .yxdb that ships with Designer.

1. alteryx_truth/yxdb_oracle.py runs under Alteryx's bundled Python and dumps each
   file through bin/PyYXDBReader.pyd (Alteryx's reader) to JSON.
2. Velocity's pure-Python app/yxdb.py reads the same files; every value must match.

Needs a local Designer install (ALTERYX_HOME, default %LOCALAPPDATA%\\Alteryx).
    python backend/tests/test_yxdb.py
"""
import base64
import glob
import json
import math
import os
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
from app import yxdb  # noqa: E402

AYX = os.environ.get("ALTERYX_HOME", os.path.expandvars(r"%LOCALAPPDATA%\Alteryx"))
AYX_PY = os.path.join(AYX, "bin", "Python", "python-3.10.18-embed-amd64", "python.exe")


def same(a, b, t):
    if a is None or b is None:
        return a is None and b is None
    if t == "blob":
        return base64.b64encode(a).decode() == b
    if isinstance(a, float) or isinstance(b, float):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-9)
    return a == b


def main() -> int:
    if not os.path.exists(AYX_PY):
        print(f"SKIP: no Alteryx install at {AYX} (the reference reader is Alteryx's own)")
        return 0
    out = tempfile.mkdtemp(prefix="yxdb_truth_")
    subprocess.run([AYX_PY, os.path.join(HERE, "alteryx_truth", "yxdb_oracle.py"), out], check=True)
    ok, bad = 0, []
    for f in sorted(glob.glob(os.path.join(out, "*.json"))):
        d = json.load(open(f))
        name = os.path.basename(d["file"])
        fields, rows = yxdb.read(d["file"])
        rows = list(rows)
        err = None
        if [x["name"] for x in fields] != [m["name"] for m in d["meta"]]:
            err = "field names differ"
        elif [x["type"] for x in fields] != [m["type"] for m in d["meta"]]:
            err = "field types differ"
        elif len(rows) != d["n"]:
            err = f"{len(rows)} rows vs {d['n']}"
        else:
            for i, (r1, r2) in enumerate(zip(rows, d["rows"])):
                j = next((j for j, m in enumerate(d["meta"]) if not same(r1[j], r2[j], m["type"])), None)
                if j is not None:
                    err = f"row {i} [{d['meta'][j]['name']}]: velocity {str(r1[j])[:60]!r} alteryx {str(r2[j])[:60]!r}"
                    break
        if err:
            bad.append(f"{name}: {err}")
        else:
            ok += 1
    print(f".yxdb reader vs Alteryx's PyYXDBReader: {ok}/{ok + len(bad)} files identical")
    for b in bad:
        print("  FAIL", b)

    # Writer: Velocity re-writes each file, Alteryx's reader must get the same values back.
    wdir = tempfile.mkdtemp(prefix="yxdb_written_")
    manifest = []
    for f in sorted(glob.glob(os.path.join(out, "*.json"))):
        d = json.load(open(f))
        fields, rows = yxdb.read(d["file"])
        if any(x["type"] == "spatialobj" for x in fields):
            continue  # writing shapes needs the spatial encoder (spatial phase)
        path = os.path.join(wdir, os.path.basename(f).replace(".json", ".yxdb"))
        yxdb.write(path, [dict(x) for x in fields], rows)
        manifest.append({"written": path, "truth": f})
    json.dump(manifest, open(os.path.join(wdir, "manifest.json"), "w"))
    res = subprocess.run([AYX_PY, os.path.join(HERE, "alteryx_truth", "yxdb_readback.py"), wdir],
                         capture_output=True, text=True)
    print(res.stdout.strip().splitlines()[-1] if res.stdout.strip() else res.stderr[-400:])
    wbad = sum(1 for line in res.stdout.splitlines() if line.startswith(("DIFF", "ALTERYX COULD NOT")))
    return len(bad) + wbad + (res.returncode != 0)


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
