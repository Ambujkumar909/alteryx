"""Input Data reads a file inside a .zip or .gz (designer/file-types-support/zip-file-support).
Engine must be up:  python backend/tests/test_archive_input.py"""
import gzip
import io
import os
import sys
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import WF, Suite, rows_of, upload_bytes  # noqa: E402

S = Suite("Input Data — zip / gzip")
CSV = b"city,n\nPune,1\nDelhi,2\n"


def rows(name, blob):
    w = WF()
    return [tuple(r.values()) for r in rows_of(w.run(w.src(upload_bytes(name, blob)["id"])))]


buf = io.BytesIO()
with zipfile.ZipFile(buf, "w") as z:
    z.writestr("readme.md", "not data")
    z.writestr("data/sales.csv", CSV)
S.check("zip", "reads the data file inside the zip", rows("sales.zip", buf.getvalue()), [("Pune", 1), ("Delhi", 2)])
S.check("gzip", "reads a gzipped csv", rows("sales.csv.gz", gzip.compress(CSV)), [("Pune", 1), ("Delhi", 2)])

bad = io.BytesIO()
with zipfile.ZipFile(bad, "w") as z:
    z.writestr("notes.md", "nothing")
try:
    rows("empty.zip", bad.getvalue())
    S.check("zip", "a zip with no data file is refused", "accepted", "400")
except Exception as e:  # noqa: BLE001 - urllib HTTPError carries the status
    S.check("zip", "a zip with no data file is refused", str(getattr(e, "code", e)), "400")
sys.exit(1 if S.summary() else 0)
