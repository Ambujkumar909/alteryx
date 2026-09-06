"""SM File Cleaning — full certification on the REAL data, the way a user does it.

Imports the real .yxmd through /api/import/yxmd (what the Import dialog calls),
binds the 13 monthly workbooks to the Dynamic Input and the three mappings the
way the dialog writes them, then:

  1. runs EVERY node and anchor of the imported graph (nothing may error),
  2. with the AWB lookup absent (Alteryx: no match -> False anchor), compares the
     final output with the Alteryx output file: every Alteryx row must exist in
     ours (the AWB step can only remove records), fetched in ONE request,
  3. proves the AWB path with a synthetic mapping built from the real AWB numbers
     (numeric + text cells, leading zeros, the '100' whole-word trap, conflicting
     duplicates, 1.4M unmatched) — every check computed server-side,
  4. runs the final node twice and demands identical results (determinism),
  5. runs the Output Data tool the way the Download button does (one request,
     up to 1,000,000 rows) and checks it carries the whole result,
  6. checks the error a user sees when the AWB mapping is left unbound,
  7. with the REAL AWB mapping on disk, demands the Alteryx output EXACTLY
     (441,754 rows, every row identical).

Skips (exit 0) when the real files are not on this machine.
"""
import hashlib
import io
import json
import os
import sys
import time
import urllib.request
from collections import Counter

from harness import API, Suite, auth_headers, upload_bytes

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
YXMD = os.path.join(ROOT, "SM File Cleaning Workflow (Normalized Shipper) v5 16022026 - Apr25 to Mar26h - Copy.yxmd")
MONTHS = os.path.join(ROOT, 'Last 13 Month file')
MAPS = os.path.join(ROOT, 'Sm Mapping')
TRUTH = os.path.join(ROOT, "Jul'25-Jul'26 SM output file.xlsx")
SCR = os.path.join(os.path.dirname(__file__), '_sm_full_cache.json')
XL = 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'

for need in (YXMD, MONTHS, MAPS, TRUTH):
    if not os.path.exists(need):
        print(f'SKIP: {need} not present')
        sys.exit(0)

S = Suite('SM File Cleaning — full certification on real data')
TIMES: dict[str, float] = {}


def post(path, payload, timeout=900, _retry=True):
    req = urllib.request.Request(API + path, data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        if e.code == 401 and _retry:
            # access tokens live 15 minutes; this certification runs longer
            import harness
            harness._token = None
            return post(path, payload, timeout, _retry=False)
        raise RuntimeError(f'{e.code}: {e.read().decode()[:600]}') from None


def import_yxmd(path):
    boundary = '----velocity-sm'
    body = io.BytesIO()
    body.write(f'--{boundary}\r\n'.encode())
    body.write(f'Content-Disposition: form-data; name="file"; filename="{os.path.basename(path)}"\r\n'.encode())
    body.write(b'Content-Type: application/octet-stream\r\n\r\n')
    body.write(open(path, 'rb').read())
    body.write(f'\r\n--{boundary}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/import/yxmd', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={boundary}', **auth_headers()})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read())


cache = json.load(open(SCR)) if os.path.exists(SCR) else {}


def cached_upload(key, path):
    if key in cache:
        try:  # still there?
            post('/api/run', {'workflow': {'nodes': [{'id': 'x', 'toolId': 'velocity.input',
                                                       'config': {'source': f"upload:{cache[key]}"}}], 'edges': []},
                              'nodeId': 'x', 'anchor': 'output', 'limit': 1})
            return cache[key]
        except Exception:  # noqa: BLE001
            pass
    t = time.time()
    cache[key] = upload_bytes(os.path.basename(path), open(path, 'rb').read(), XL)['id']
    TIMES[f'upload {os.path.basename(path)[:22]}'] = time.time() - t
    json.dump(cache, open(SCR, 'w'))
    return cache[key]


# ------------------------------------------------------------ 0. import ----
T = 'Import (the dialog’s call)'
t = time.time()
res = import_yxmd(YXMD)
TIMES['import'] = time.time() - t
wf = {'nodes': res['nodes'], 'edges': res['edges']}
nodes = {n['id']: n for n in wf['nodes']}
unres = {u['nodeId']: u for u in res['unresolvedInputs']}
S.check(T, 'the macro imports as a Dynamic Input', nodes['82']['toolId'], 'velocity.dynamicinput')
S.check(T, 'no pass-through placeholder', res['placeholders'], [])
S.check(T, 'exactly the 4 mappings + the file macro need binding', sorted(unres), ['15', '21', '30', '4', '82'])
S.check(T, 'the Directory folder is not asked for', '57' in unres, False)
S.check(T, 'the Directory chain is switched off so Run never trips on the empty folder',
        (nodes['57']['config'].get('disabled'), nodes['78']['config'].get('disabled')), (True, True))
S.check(T, 'the file macro is a multi-file binding', unres['82'].get('kind'), 'files')
S.check(T, 'FindAny lookups import as anypart',
        {nodes[n]['config']['matchMode'] for n in ('22', '38')}, {'anypart'})
S.check(T, 'the AWB lookup keeps whole-word matching', nodes['38']['config']['wholeWord'], True)
S.check(T, 'the Output tool is a browser download of an xlsx', nodes['63']['config'].get('format'), 'xlsx')

# ------------------------------------------------------------ 1. binding ----
months = sorted(f for f in os.listdir(MONTHS) if f.lower().endswith(('.xlsx', '.xls')) and not f.startswith('~'))
S.check('Binding', '13 monthly workbooks on disk', len(months), 13)
ids = [cached_upload(f'month:{f}', os.path.join(MONTHS, f)) for f in months]
nodes['82']['config']['sources'] = ids                                  # what DynamicInputFiles writes
nodes['82']['config']['names'] = {i: f for i, f in zip(ids, months)}
for nid, frag in (('4', '2. Shipper'), ('15', '3. City'), ('21', '4. Consignee')):
    f = next(x for x in os.listdir(MAPS) if x.startswith(frag))
    nodes[nid]['config']['source'] = f"upload:{cached_upload(f'map:{f}', os.path.join(MAPS, f))}"
    nodes[nid]['config'].pop('sourcePath', None)


def run(nid, anchor='output', limit=1, timeout=900):
    return post('/api/run', {'workflow': wf, 'nodeId': nid, 'anchor': anchor, 'limit': limit}, timeout)


# ------------------------------------------ 6. AWB left unbound: the error ----
T = 'Unbound AWB mapping'
try:
    run('38')
    S.check(T, 'running the AWB lookup without its file fails clearly', 'ran', 'error')
except RuntimeError as e:
    msg = str(e)
    S.check(T, 'running the AWB lookup without its file fails clearly', '400' in msg, True)
    S.check(T, 'the message names the input / file', ('Input' in msg or 'input' in msg or 'file' in msg.lower()), True)

# ------------------------------------- 2. no AWB match -> Alteryx parity ----
# Alteryx sends every unmatched AWB (NULL DD Category) to Filter 52's False anchor,
# which the workflow consumes: an empty mapping is exactly 'no AWB file'.
EMPTY_AWB = cached_upload('awb:empty', os.path.join(MAPS, next(x for x in os.listdir(MAPS) if x.startswith('2. Shipper'))))
# (any workbook works as the R input as long as it lacks matching AWBs; the
#  Shipper mapping has no 'AWB No.' column, so we give node 38 an explicit empty one)
buf = io.BytesIO()
from openpyxl import Workbook, load_workbook  # noqa: E402
wb = Workbook()
ws = wb.active
ws.title = 'Sheet1'
ws.append(['AWB No.', 'DD Category'])
ws.append(['NO-SUCH-AWB', 'Other Cat'])
wb.save(buf)
if 'awb:none' not in cache:
    cache['awb:none'] = upload_bytes('AWB Mapping (none).xlsx', buf.getvalue(), XL)['id']
    json.dump(cache, open(SCR, 'w'))
nodes['30']['config']['source'] = f"upload:{cache['awb:none']}"
nodes['30']['config'].pop('sourcePath', None)

T = 'Every node runs'
t = time.time()
ANCH = {'velocity.filter': ('true', 'false'), 'velocity.join': ('output', 'left', 'right')}
failed = []
for n in wf['nodes']:
    if n['toolId'] in ('velocity.directory', 'velocity.output') or n['config'].get('disabled'):
        continue   # the listing chain is switched off by the importer, like a disabled container
    for a in ANCH.get(n['toolId'], ('output',)):
        try:
            run(n['id'], a)
        except Exception as e:  # noqa: BLE001
            failed.append((n['id'], a, str(e)[:120]))
TIMES['every node/anchor'] = time.time() - t
S.check(T, 'every enabled node/anchor runs without error', failed, [])

T = 'Parity with the Alteryx output (no AWB mapping)'
COLS = ['Month', 'Shipper Name', 'Customer', 'Consignee Pin', 'Cleaned State', 'Cleaned City',
        'City Tier', 'Shipment Type', 'Normalized Distributor', 'Normalized Weight', 'ParentCode']
NW = [c for c in COLS if c != 'Normalized Weight']


def norm(v):
    if v is None:
        return ''
    s = str(v).strip()
    if not s:
        return ''
    try:
        return f'{float(s.replace(",", "")):.4f}'
    except ValueError:
        return s.lower()


def key(row, cols):
    return '\x1f'.join(norm(row.get(c)) for c in cols)


t = time.time()
twb = load_workbook(TRUTH, read_only=True, data_only=True)
tws = twb[twb.sheetnames[0]]
it = tws.iter_rows(values_only=True)
hdr = [str(h).strip() if h is not None else '' for h in next(it)]
S.check(T, 'Alteryx output has the 11 expected columns', hdr[:11], COLS)
idx = {c: hdr.index(c) for c in COLS}
E, EF = Counter(), Counter()
for r in it:
    if not any(v is not None and str(v).strip() for v in r):
        continue
    row = {c: (r[idx[c]] if idx[c] < len(r) else None) for c in COLS}
    E[key(row, NW)] += 1
    EF[key(row, COLS)] += 1
twb.close()
TIMES['read Alteryx xlsx'] = time.time() - t
S.check(T, 'Alteryx output rows', sum(E.values()), 441754)

t = time.time()
r71 = run('71', 'output', 2_000_000)
TIMES['final node, whole result'] = time.time() - t
S.check(T, 'final schema matches Alteryx column for column', [c['name'] for c in r71['schema']], COLS)
S.check(T, 'one request returns the whole result', len(r71['rows']), r71['total'])
G, GF = Counter(), Counter()
for row in r71['rows']:
    G[key(row, NW)] += 1
    GF[key(row, COLS)] += 1
missing = sum((E - G).values())
extra = sum((G - E).values())
exact = sum((EF & GF).values())
S.check(T, 'EVERY Alteryx row exists in ours (weight aside) — the AWB step can only remove', missing, 0)
S.check(T, 'our extra rows are exactly the count difference (groups the AWB filter drops whole)',
        extra, r71['total'] - 441754)
S.check(T, 'exact 11-column match incl. weights is at least 98%', exact / 441754 >= 0.98, True,
        note=f'{exact/441754*100:.2f}% ({exact:,} rows)')
S.check(T, 'Month values are exactly the 13 months Alteryx has',
        sorted({norm(r['Month']) for r in r71['rows']}), sorted({k.split('')[0] for k in E}))
h1 = hashlib.md5('\n'.join(sorted(GF.elements())).encode()).hexdigest()

# ------------------------------------------------------- 4. determinism ----
T = 'Determinism'
t = time.time()
r71b = run('71', 'output', 2_000_000)
TIMES['final node, second run'] = time.time() - t
GF2 = Counter(key(row, COLS) for row in r71b['rows'])
S.check(T, 'a second run returns the identical multiset of rows',
        hashlib.md5('\n'.join(sorted(GF2.elements())).encode()).hexdigest(), h1)
S.check(T, 'and the same row count', r71b['total'], r71['total'])

# ------------------------------------------------------- 5. Output tool ----
T = 'Output Data (Download button)'
t = time.time()
r63 = post('/api/run', {'workflow': wf, 'nodeId': '63', 'anchor': 'output', 'offset': 0, 'limit': 1_000_000})
TIMES['Output tool, 1M cap'] = time.time() - t
S.check(T, 'the download carries every row', len(r63['rows']), r71['total'])
S.check(T, 'with the 11 columns in order', [c['name'] for c in r63['schema']], COLS)
S.check(T, 'Month is text like Apr-26', r63['rows'][0]['Month'][:0] == '' and len(r63['rows'][0]['Month']) == 6, True,
        note=repr(r63['rows'][0]['Month']))
S.check(T, 'Normalized Weight is numeric', isinstance(r63['rows'][0]['Normalized Weight'], (int, float)), True)

# --------------------------------------------- 3. the AWB path, end to end ----
T = 'AWB path (synthetic 1M-row mapping from the real AWBs)'
SYN = os.path.join(os.environ.get('VELOCITY_SM_SCRATCH', ''), 'AWB Mapping SYNTH.xlsx')
EXP = os.path.join(os.environ.get('VELOCITY_SM_SCRATCH', ''), 'awb_expected.json')
if os.path.exists(SYN) and os.path.exists(EXP):
    exp = json.load(open(EXP))
    expected = exp['expected']
    if 'awb:synth' not in cache:
        cache['awb:synth'] = upload_bytes('AWB Mapping SYNTH.xlsx', open(SYN, 'rb').read(), XL)['id']
        json.dump(cache, open(SCR, 'w'))
    if 'awb:expected' not in cache:
        b = io.StringIO()
        b.write('awb,exp_cat\nZZZ_SENTINEL_TEXT,NONE\n')
        for a, c in expected.items():
            b.write(f'{a},{c}\n')
        cache['awb:expected'] = upload_bytes('awb_expected.csv', b.getvalue().encode(), 'text/csv')['id']
        json.dump(cache, open(SCR, 'w'))
    nodes['30']['config']['source'] = f"upload:{cache['awb:synth']}"
    wf['nodes'] += [
        {'id': 'EXP', 'toolId': 'velocity.input', 'config': {'source': f"upload:{cache['awb:expected']}"}},
        {'id': 'J', 'toolId': 'velocity.join', 'config': {'keys': [{'left': 'Master AWB No', 'right': 'awb'}]}},
        {'id': 'GOT', 'toolId': 'velocity.formula', 'config': {'formulas': [
            {'target': 'got', 'expression': 'IIF(IsNull([DD Category]), "NONE", [DD Category])', 'type': 'V_String', 'enabled': True}]}},
        {'id': 'MIS', 'toolId': 'velocity.filter', 'config': {'mode': 'expression', 'expression': '[got] != [exp_cat]'}},
        {'id': 'KEEP', 'toolId': 'velocity.filter', 'config': {'mode': 'expression', 'expression': '[exp_cat] != "Other Cat"'}},
        {'id': 'NN', 'toolId': 'velocity.filter', 'config': {'mode': 'expression', 'expression': '!IsNull([DD Category])'}},
    ]
    wf['edges'] += [
        {'source': '38', 'target': 'J', 'sourceAnchor': 'output', 'targetAnchor': 'left'},
        {'source': 'EXP', 'target': 'J', 'sourceAnchor': 'output', 'targetAnchor': 'right'},
        {'source': 'J', 'target': 'GOT', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
        {'source': 'GOT', 'target': 'MIS', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
        {'source': 'GOT', 'target': 'KEEP', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
        {'source': '38', 'target': 'NN', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
    ]
    t = time.time()
    n38 = run('38')['total']
    TIMES['AWB lookup (1M rows)'] = time.time() - t
    nj = run('J')['total']
    nl = run('J', 'left')['total']
    S.check(T, 'matched + unmatched = every record', nj + nl, n38)
    S.check(T, 'unmatched AWBs are the ones the mapping lacks', nl, exp.get('n_unmatched', nl), note=f'{nl:,}')
    mis = run('MIS', 'true', 5)
    S.check(T, 'ZERO records with a wrong DD Category', mis['total'], 0,
            note='; '.join(f"{r.get('Master AWB No')} exp={r.get('exp_cat')} got={r.get('DD Category')}" for r in mis['rows']))
    S.check(T, 'every unmatched AWB stays NULL', run('NN', 'true')['total'], nj)
    keep_exp = run('KEEP', 'true')['total'] + nl
    f52f = run('52', 'false')['total']
    f52t = run('52', 'true')['total']
    S.check(T, "Filter 52 keeps exactly the non-'Other Cat' records", f52f, keep_exp)
    S.check(T, 'kept + dropped = input', f52f + f52t, n38)
    t = time.time()
    n71 = run('71')['total']
    TIMES['final node with AWB live'] = time.time() - t
    S.check(T, 'the final output shrinks (Other Cat groups removed)', n71 < r71['total'], True, note=f'{n71:,} rows')
    S.check(T, 'the AWB run finishes inside 3 minutes', TIMES['final node with AWB live'] < 180, True,
            note=f"{TIMES['final node with AWB live']:.0f}s")
else:
    print('  (AWB synthetic mapping not available: set VELOCITY_SM_SCRATCH to the folder holding '
          'AWB Mapping SYNTH.xlsx + awb_expected.json)')

# ------------------------------------------- 7. the REAL AWB mapping ----------
T = 'The real AWB mapping (exact Alteryx output)'
REAL_AWB = os.path.join(ROOT, 'AWB Mapping Jul25 to July26.xlsx')
if os.path.exists(REAL_AWB):
    wf['nodes'] = [x for x in wf['nodes'] if x['id'] not in ('EXP', 'J', 'GOT', 'MIS', 'KEEP', 'NN')]
    wf['edges'] = [e for e in wf['edges'] if e['source'] not in ('EXP', 'J', 'GOT')
                   and e['target'] not in ('J', 'GOT', 'MIS', 'KEEP', 'NN')]
    nodes['30']['config']['source'] = f"upload:{cached_upload('awb:real', REAL_AWB)}"
    S.check(T, 'Select 3 retypes Weight to Alteryx Float (4-byte)',
            nodes['3']['config']['grid']['cols']['Weight'].get('type'), 'float32')
    t = time.time()
    rr = run('71', 'output', 2_000_000)
    TIMES['final node, real AWB mapping'] = time.time() - t
    RF = Counter(key(row, COLS) for row in rr['rows'])
    S.check(T, 'row count equals Alteryx exactly', rr['total'], 441754)
    S.check(T, 'EVERY row identical to Alteryx (all 11 columns, weights to 4 decimals)',
            (sum((EF - RF).values()), sum((RF - EF).values())), (0, 0),
            note=f"{sum((EF & RF).values()):,} identical")
else:
    print('  (real AWB mapping not on disk: AWB Mapping Jul25 to July26.xlsx)')

print('\nTIMES:')
for k, v in TIMES.items():
    print(f'  {k:<32} {v:7.1f}s')
sys.exit(1 if S.summary() else 0)
