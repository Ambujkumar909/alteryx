"""Prepare the three non-Performa workflows for a UI run + headless baselines.

For each workflow: import the .yxmd, bind its inputs (real SM mapping workbooks;
seed data for Degrowth/email whose real files are not in the repo), run it once
headless through /api/run/graph, and write both the bound workflow JSON and the
per-node baseline to the scratchpad. The browser then loads the SAME workflow,
presses Run, and every node's row count must match this baseline exactly.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import auth_headers, upload_csv                                   # noqa: E402
from verify_real_data import REPO, import_yxmd                   # noqa: E402
from verify_real_sm import upload_file, read_map                 # noqa: E402

OUT = sys.argv[1] if len(sys.argv) > 1 else '.'


def run_graph(wf):
    body = json.dumps({'workflow': wf}).encode()
    req = urllib.request.Request('http://localhost:8000/api/run/graph', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    events = []
    with urllib.request.urlopen(req) as r:
        for line in r:
            events.append(json.loads(line))
    return events


def save(tag, wf, events):
    base = {e['nodeId']: e for e in events if 'nodeId' in e}
    final = next(e for e in events if e.get('done'))
    errs = [(n, e.get('message', '')[:120]) for n, e in base.items()
            if e['status'] == 'error']
    json.dump({'workflow': wf, 'baseline': base, 'final': final},
              open(os.path.join(OUT, f'ui_{tag}.json'), 'w'))
    print(f"{tag}: nodesRun={final['nodesRun']} totalRows={final['totalRows']} "
          f"errors={len(errs)} ms={final['ms']}")
    for e in errs:
        print('   ERR', e)


# ---------------------------------------------------------------- Degrowth ---
CUST = list(range(101, 113))
SUBS = ['Subscribed', 'Not yet subscribed'] * 6
CHAN = ['MBO', 'MBO', 'EBO'] * 4
TYPE = ['Main', 'Sub'] * 6
GROW = [-0.35, -0.22, -0.5, -0.1, -0.05, 0.2, -0.9, -0.11, 0.0, -0.3, -0.15, -0.101]
TO = [f'dealer{i}@example.invalid' if i % 4 else '' for i in range(12)]
PROPER = ['ram FURNISHINGS', 'shree decor', 'ALPHA fabrics', 'beta Home', 'gamma decor',
          'delta traders', 'epsilon LLP', 'zeta mart', 'eta house', 'theta co',
          'iota style', 'kappa living']
rows_csv = ['Customer Id,Proper,City,Parent,Cust ID,Parent code,Till Date,Growth %,'
            '2025-26(fabric),2025-26(fabricare),2025+26(Fabric+ Fabricare)2,'
            '2026+27(Fabric+ Fabricare),Subscription,ChannelNew,Type,To,CC,Bcc,Subject']
for i in range(12):
    pc = '' if i in (2, 7) else f'P{i:03}'
    rows_csv.append(
        f'{CUST[i]},{PROPER[i]},city {i},parent {i},X{i},{pc},2026-06-30,'
        f'{GROW[i]},{1000.4 + i},{2000.6 + i},{3500.25 + i},{2900.75 + i},'
        f'{SUBS[i]},{CHAN[i]},{TYPE[i]},{TO[i]},cc@example.invalid,,Sales Update {i}')
DEG_DS = upload_csv('ui_degrowth_seed.csv', '\n'.join(rows_csv))
wf = import_yxmd(os.path.join(REPO, 'smple_workflow', 'Apr26- Degrowth Intimation.yxmd'))
for n in wf['nodes']:
    if n['id'] == '37':
        n['config']['source'] = f'upload:{DEG_DS}'
wf['name'] = 'Apr26- Degrowth Intimation'
save('degrowth', wf, run_graph(wf))

# ------------------------------------------------------------------- email ---
erows = ['To,Subject,File Path']
for i in range(8):
    to = f'partner{i}@example.invalid' if i % 3 else ''
    erows.append(f'{to},Update {i},letter_{i}.pdf')
EML_DS = upload_csv('ui_email_seed.csv', '\n'.join(erows))
wf = import_yxmd(os.path.join(REPO, 'smple_workflow', 'New Workflow1 email.yxmd'))
for n in wf['nodes']:
    if n['id'] == '1':
        n['config']['source'] = f'upload:{EML_DS}'
wf['name'] = 'New Workflow1 email'
save('email', wf, run_graph(wf))

# ---------------------------------------------------------------------- SM ---
SM_DIR = os.path.join(REPO, 'Anupam Sir', 'Sm Mapping')
ship_p = os.path.join(SM_DIR, "2. Shipper Mapping - Master Feb'26.xlsx")
city_p = os.path.join(SM_DIR, "3. City-State-Zone Mapping - Feb'26.xlsx")
cons_p = os.path.join(SM_DIR, "4. Consignee Mapping - Feb'26.xlsx")
ds_ship = upload_file(ship_p, 'Sheet1')
ds_city = upload_file(city_p, 'Sheet1')
ds_cons = upload_file(cons_p, 'Sheet1')

ship = read_map(ship_p, 'Sheet1')
city = read_map(city_p, 'Sheet1')
cons = read_map(cons_p, 'Sheet1')
kship = list(ship[0].keys())
kcity = list(city[0].keys())
kcons = list(cons[0].keys())


def cell(v):
    s = '' if v is None else str(v)
    return '"' + s.replace('"', '""') + '"' if (',' in s or '"' in s) else s


hdr = ('Master AWB No,Shipper Name,NEW CONSIGNEE,Consignee Code,Orgin,Destination,'
       'Shipping Address1,Pincode,Customer Code,Product,Weight,Current Date,Category')
txn_rows = [
    ['AWB1', ship[0][kship[0]], cons[0][kcons[0]], 'CC1', 'BOM', city[0][kcity[0]],
     'Addr 1', '400001', 'CU1', 'Fabric', 5.5, '2026-04-02', 'Sample'],
    ['AWB2', ship[1][kship[0]] if len(ship) > 1 else ship[0][kship[0]],
     cons[1][kcons[0]] if len(cons) > 1 else cons[0][kcons[0]], 'CC2', 'DEL',
     city[1][kcity[0]] if len(city) > 1 else city[0][kcity[0]],
     'Addr 2', '110001', 'CU2', 'Fabricare', 1.2, '2026-04-03', 'Sample'],
    ['AWB3', 'unmapped shipper xyz', 'unmapped consignee', 'CC3', 'MAA', 'noWhere',
     'Addr 3', '600001', 'CU3', 'MTM', 3.0, '2026-04-04', 'Sample'],
]
txn_csv = hdr + '\n' + '\n'.join(','.join(cell(c) for c in r) for r in txn_rows) + '\n'
ds_txn = upload_csv('ui_sm_txn.csv', txn_csv)
ds_awb = upload_csv('ui_sm_awb.csv', 'AWB No.,DD Category\nAWB1,Cat A\n')

wf = import_yxmd(os.path.join(
    REPO, 'smple_workflow',
    'SM File Cleaning Workflow (Normalized Shipper) v5 16022026 - Apr25 to Mar26h - Copy.yxmd'))
BIND = {'2. Shipper Mapping': ds_ship['id'], '3. City-State-Zone': ds_city['id'],
        '4. Consignee Mapping': ds_cons['id'], 'AWB Mapping': ds_awb}
nodes = {n['id']: n for n in wf['nodes']}
for u in wf.get('unresolvedInputs', []):
    base = os.path.basename(u['path'])
    for frag, dsid in BIND.items():
        if base.startswith(frag):
            nodes[u['nodeId']]['config']['source'] = f'upload:{dsid}'
            break

# The batch macro's .yxmc is not in the repo; its placeholder passes records
# through, so feed the transaction fixture where the Directory scan once fed it
# — the substitution the importer's issue message describes.
ph = [n['id'] for n in wf['nodes'] if n['toolId'] == 'velocity.placeholder'][0]
wf['nodes'].append({'id': 'TXN', 'toolId': 'velocity.input', 'x': 54, 'y': 300,
                    'config': {'source': f'upload:{ds_txn}'}})
wf['edges'] = [e for e in wf['edges'] if e['target'] != ph]
wf['edges'].append({'id': 'eTXN', 'source': 'TXN', 'target': ph,
                    'sourceAnchor': 'output', 'targetAnchor': 'input'})
# The Directory scan (57 -> filter 78) fed the macro on the Designer machine;
# with the fixture in its place that branch has no folder to scan — switch it
# off rather than leave a dangling input error.
for did in ('57', '78'):
    nodes[did]['config']['disabled'] = True
wf['name'] = 'SM File Cleaning Workflow (fixture-fed)'
save('sm', wf, run_graph(wf))
