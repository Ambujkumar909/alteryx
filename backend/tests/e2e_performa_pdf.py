"""End-to-end: real Performa workbook -> 1 Click Performa workflow -> PDF.

Uploads the real 'Performa ALL CATs' xlsx (sheet Performa), imports the
'1 Click Performa' .yxmd, binds the header logo, runs the WHOLE graph through
/api/run/graph (reporting every node — especially the Formula and Browse
tools the user says are misbehaving), then renders ONE representative dealer's
report to a real PDF and saves it in the repo root.
"""
from __future__ import annotations

import base64
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import API, auth_headers                              # noqa: E402
from verify_real_data import XLSX, YXMD, upload_xlsx, reparse, import_yxmd  # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
LOGO = os.path.join(REPO, 'frontend', 'public', 'assets', 'ddecor-logo.png')
OUT_PDF = os.path.join(REPO, 'Performa_generated.pdf')


def post(path, body, stream=False):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    r = urllib.request.urlopen(req, timeout=1800)
    if stream:
        return r
    return json.loads(r.read())


def post_raw(path, body):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(),
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    return urllib.request.urlopen(req, timeout=1800)


print('1) upload the real Performa workbook (sheet=Performa)…')
info = reparse(upload_xlsx(XLSX)['id'])
print(f'   dataset {info["id"]}  rows={info["rows"]}  cols={len(info["columns"])}')

print('2) import the 1 Click Performa workflow…')
wf = import_yxmd(YXMD)
nodes = {n['id']: n for n in wf['nodes']}
nodes['37']['config']['source'] = f'upload:{info["id"]}'
# bind the header logo (node 104) as a data URI, exactly like the UI does
with open(LOGO, 'rb') as fh:
    nodes['104']['config']['logo'] = 'data:image/png;base64,' + base64.b64encode(fh.read()).decode()
print(f'   {len(wf["nodes"])} nodes, {len(wf["edges"])} edges; logo bound to 104')

print('3) run the WHOLE graph…')
body = json.dumps({'workflow': wf}).encode()
req = urllib.request.Request(API + '/api/run/graph', data=body,
                             headers={'Content-Type': 'application/json', **auth_headers()})
done = err = skip = 0
by_id = {}
errors = []
with urllib.request.urlopen(req, timeout=1800) as r:
    for line in r:
        ev = json.loads(line)
        s = ev.get('status')
        if s == 'done':
            done += 1; by_id[ev['nodeId']] = ev.get('rows')
        elif s == 'error':
            err += 1; errors.append((ev['nodeId'], ev.get('message', '')[:100]))
        elif s == 'skipped':
            skip += 1
        if ev.get('done'):
            final = ev
print(f'   done={done} error={err} skipped={skip}  totalRows={final["totalRows"]}  ms={final["ms"]}')

TOOL = {n['id']: n['toolId'].replace('velocity.', '') for n in wf['nodes']}
# spotlight the tools the user flagged
print('   FORMULA nodes:', {i: by_id.get(i) for i in TOOL if TOOL[i] == 'formula'})
print('   BROWSE  nodes:', {i: by_id.get(i) for i in TOOL if TOOL[i] == 'browse'})
if errors:
    print('   ERRORS:')
    for e in errors:
        print('     ', e)

# confirm a Browse output is actually inspectable (what the UI double-click does)
print('4) fetch a Browse node output (node 145) as the UI preview would…')
prev = post('/api/run', {'workflow': wf, 'nodeId': '145', 'anchor': 'output', 'limit': 3})
print(f'   browse 145: {prev["total"]} rows, {len(prev["schema"])} cols; first col={prev["schema"][0]["name"]!r}')

# also confirm formula 137 produced its computed columns
print('5) confirm Formula 137 computed columns present…')
f137 = post('/api/run', {'workflow': wf, 'nodeId': '137', 'anchor': 'output', 'limit': 1})
cols137 = {c['name'] for c in f137['schema']}
for c in ('FileName', 'Full FY25', 'Combo'):
    print(f'   formula 137 has {c!r}: {c in cols137}')

print('6) render ONE representative dealer to PDF…')
# the Render node (168) groups per FileName; pick one dealer and filter to it so
# we get a single, reference-comparable letter instead of 784 concatenated pages
r168 = post('/api/run', {'workflow': wf, 'nodeId': '168', 'anchor': 'output', 'limit': 5})
fn_col = next((c['name'] for c in r168['schema'] if c['name'].endswith('FileName')), None)
target = None
if fn_col:
    for row in r168['rows']:
        v = row.get(fn_col)
        if v:
            target = v
            break
print(f'   grouping field={fn_col!r}  target dealer={target!r}')

# insert a Filter keeping only that dealer, feeding the Render node
render_src = [e for e in wf['edges'] if e['target'] == '168']
wf['nodes'].append({'id': 'ONE', 'toolId': 'velocity.filter', 'x': 0, 'y': 0,
                    'config': {'mode': 'basic', 'column': fn_col, 'op': '==',
                               'value': str(target)}})
for e in render_src:
    wf['nodes'].append  # noop
    # rewire: source -> ONE -> 168
    wf['edges'].append({'id': 'eone_in', 'source': e['source'], 'target': 'ONE',
                        'sourceAnchor': e['sourceAnchor'], 'targetAnchor': 'input'})
wf['edges'] = [e for e in wf['edges'] if e['target'] != '168'] + \
    [{'id': 'eone_out', 'source': 'ONE', 'target': '168',
      'sourceAnchor': 'true', 'targetAnchor': 'input'}]

resp = post_raw('/api/render', {'workflow': wf, 'nodeId': '168', 'format': 'pdf',
                                'title': 'Year till Date Report'})
pdf = resp.read()
with open(OUT_PDF, 'wb') as f:
    f.write(pdf)
ok = pdf[:5] == b'%PDF-'
print(f'   wrote {OUT_PDF}  ({len(pdf):,} bytes)  valid PDF: {ok}')
print('DONE' if ok and err == 0 else 'DONE WITH ISSUES')
