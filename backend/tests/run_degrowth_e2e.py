"""End-to-end run of the REAL 'Apr26- Degrowth Intimation.yxmd'.

Imports the workflow through /api/import/yxmd, binds its single Excel input to a
seed dataset built to the schema the workflow's own Formula/Filter/Arrange nodes
demand, then renders the Render node (node 168) to PDF — one document per
customer, exactly as the Alteryx Render tool's Group Field specifies.

    python backend/tests/run_degrowth_e2e.py [outdir]

Nothing is emailed. The workflow's Email node (271) is never invoked.
"""
import base64
import io
import json
import os
import sys
import urllib.request
import uuid
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import upload_csv, rows_of, _post_json, API      # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
WF = os.path.join(REPO, 'smple_workflow', 'Apr26- Degrowth Intimation.yxmd')
ASSETS = os.path.join(REPO, 'frontend', 'public', 'assets')
OUT = sys.argv[1] if len(sys.argv) > 1 else REPO

RENDER_NODE = '168'          # PortfolioComposerRender, grouped by Proper

# --------------------------------------------------------------------- seed --
# Every column the workflow actually reads, traced from its own nodes:
#   250 Formula  -> Proper, City, Till Date, Growth %, 2025-26(fabric),
#                   2025-26(fabricare), 2025+26(Fabric+ Fabricare)2,
#                   2026+27(Fabric+ Fabricare)
#   263/270 Filter -> Subscription, ChannelNew, Growth %, Type
#   155/158/161/187 Join Multiple -> Customer Id
#   271 Email (not run) -> TO, Subject
# Growth % is a FRACTION here (the filter tests < -0.1 and the formula ×100).
SEED_COLUMNS = [
    'Customer Id', 'Proper', 'City', 'Subscription', 'ChannelNew', 'Type', 'Parent',
    'Till Date', 'Growth %', '2025-26(fabric)', '2025-26(fabricare)',
    '2025+26(Fabric+ Fabricare)2', '2026+27(Fabric+ Fabricare)', 'TO', 'Subject',
]
SEED_ROWS = [
    # degrowth beyond -10% -> passes both filters
    ['C001', 'aditya foam & furnishing', 'korba', 'HI', 'MBO', 'Main', 'P10',
     '2026-06-30', -0.7565, 281623, 0, 281623, 68581,
     'aditya@example.invalid', 'Degrowth Intimation - Aditya Foam & Furnishing'],
    ['C002', 'alankar mangal decor furnishings p.', 'pune', 'Aura', 'MBO', 'Main', 'P11',
     '2026-06-30', -0.1492, 359778, 50710, 469022, 399048,
     'alankar@example.invalid', 'Degrowth Intimation - Alankar Mangal'],
    ['C003', 'shree balaji furnishings', 'nagpur', 'HI', 'MBO', 'Main', 'P12',
     '2026-06-30', -0.3120, 150000, 12000, 162000, 111500,
     'balaji@example.invalid', 'Degrowth Intimation - Shree Balaji'],
    # growing -> must be filtered OUT (Growth % >= -0.1)
    ['C004', 'growing decor house', 'indore', 'HI', 'MBO', 'Main', 'P13',
     '2026-06-30', 0.2200, 100000, 5000, 105000, 128100,
     'growing@example.invalid', 'n/a'],
    # not subscribed -> filtered OUT
    ['C005', 'unsubscribed traders', 'raipur', 'Not yet subscribed', 'MBO', 'Main', 'P14',
     '2026-06-30', -0.5000, 90000, 0, 90000, 45000,
     'unsub@example.invalid', 'n/a'],
    # wrong channel -> filtered OUT
    ['C006', 'other channel co', 'bhopal', 'HI', 'LFS', 'Main', 'P15',
     '2026-06-30', -0.4000, 80000, 0, 80000, 48000,
     'other@example.invalid', 'n/a'],
]


def seed_csv() -> str:
    def cell(v):
        s = '' if v is None else str(v)
        return f'"{s}"' if (',' in s or '"' in s) else s
    lines = [','.join(cell(c) for c in SEED_COLUMNS)]
    lines += [','.join(cell(v) for v in r) for r in SEED_ROWS]
    return '\n'.join(lines) + '\n'


def data_uri(name: str) -> str:
    with open(os.path.join(ASSETS, name), 'rb') as fh:
        return 'data:image/png;base64,' + base64.b64encode(fh.read()).decode()


# ------------------------------------------------------------------ import ---
def import_yxmd(path: str) -> dict:
    b = '----v' + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{os.path.basename(path)}"\r\n'
            f'Content-Type: application/xml\r\n\r\n').encode()
    with open(path, 'rb') as fh:
        body += fh.read()
    body += f'\r\n--{b}--\r\n'.encode()
    req = urllib.request.Request(API + '/api/import/yxmd', data=body,
                                 headers={'Content-Type': f'multipart/form-data; boundary={b}'})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


def main() -> int:
    print('1. importing the workflow')
    wf = import_yxmd(WF)
    nodes = {n['id']: n for n in wf['nodes']}
    print(f"   {len(wf['nodes'])} tools, {len(wf['edges'])} connections, "
          f"{len(wf['placeholders'])} placeholders, {len(wf['issues'])} issues")

    print('2. binding the data source')
    ds = upload_csv('degrowth-seed.csv', seed_csv())
    bound = 0
    for u in wf['unresolvedInputs']:
        n = nodes[u['nodeId']]
        if n['toolId'] == 'velocity.input':
            n['config']['source'] = f'upload:{ds}'
            bound += 1
            print(f"   node {u['nodeId']} <- seed ({len(SEED_ROWS)} customers)")
        elif n['toolId'] == 'velocity.headerfooter':
            n['config']['logo'] = data_uri('ddecor-logo.png')
            print(f"   node {u['nodeId']} <- Home Ideas logo")
    if not bound:
        print('   ! no Input node to bind'); return 1

    print('3. checking the filters select the right customers')
    filt = rows_of(_post_json('/api/run', {'workflow': wf, 'nodeId': '270',
                                           'anchor': 'true', 'limit': 100}))
    print(f"   {len(filt)} of {len(SEED_ROWS)} pass "
          f"(subscribed AND MBO AND Growth% < -0.1 AND Main): "
          f"{[r['Placeholder'] for r in filt]}")

    print('4. rendering node 168 (grouped by Proper)')
    body = json.dumps({'workflow': wf, 'nodeId': RENDER_NODE,
                       'title': 'Letter of Concern', 'groupBy': 'Proper',
                       'format': 'pdf'}).encode()
    req = urllib.request.Request(API + '/api/render', data=body,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=300) as resp:
            blob = resp.read()
            ctype = resp.headers.get('Content-Type', '')
    except urllib.error.HTTPError as e:
        print('   FAILED:', e.read().decode()[:1500])
        return 1

    os.makedirs(OUT, exist_ok=True)
    if blob[:2] == b'PK':          # grouped -> zip of per-customer PDFs
        path = os.path.join(OUT, 'Degrowth-Intimation.zip')
        with open(path, 'wb') as fh:
            fh.write(blob)
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            names = z.namelist()
            for nm in names:
                p = os.path.join(OUT, nm)
                with open(p, 'wb') as fh:
                    fh.write(z.read(nm))
        print(f'   wrote {path} ({len(blob):,} bytes) containing {len(names)} PDFs:')
        for nm in names:
            print('     -', nm)
    else:
        path = os.path.join(OUT, 'Degrowth-Intimation.pdf')
        with open(path, 'wb') as fh:
            fh.write(blob)
        print(f'   wrote {path} ({len(blob):,} bytes, {ctype})')
    return 0


if __name__ == '__main__':
    sys.exit(main())
