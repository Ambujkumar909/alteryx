"""End-to-end: import the real 'SM File Cleaning Workflow' .yxmd and RUN it.

Fixtures reproduce the four mapping workbooks and the shipper transaction file
the original workflow reads off the D'Decor OneDrive share. The expected values
are computed by hand from the workflow's own logic, so a pass means Velocity
reproduces Alteryx's result, not merely that the query executed.
"""
import sys, os, io, json, urllib.request, uuid
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import upload_csv, rows_of, Suite, _post_json, API
from harness import auth_headers  # noqa: E402

WF_PATH = ("C:/Users/ambuj/Downloads/alteryx/smple_workflow/"
           "SM File Cleaning Workflow (Normalized Shipper) v5 16022026 - Apr25 to Mar26h - Copy.yxmd")

S = Suite('E2E — SM File Cleaning Workflow (imported from .yxmd)')

# --------------------------------------------------------------- fixtures ---
# Transactions. Weight drives two filters: node 40 keeps the FALSE branch
# (Weight >= 2) and node 50 keeps the FALSE branch of Weight < 10 (>= 10).
TXN = """Current Date,Shipper Name,NEW CONSIGNEE,Destination,Pincode,Weight,Master AWB No,Category
01.04.2025,D'DECOR EXPORTS,ALPHA FURNISHING,MUMBAI,400001,25.0,AWB1001,X
02.04.2025,D'DECOR EXPORTS,BETA DECOR,PUNE,411001,15.0,AWB1002,X
03/04/2025,GAMMA TEXTILES,ALPHA FURNISHING,MUMBAI,400001,1.5,AWB1003,X
04.04.2025,DELTA MILLS,GAMMA RETAIL,DELHI,110001,40.0,AWB1004,X
05.04.2025,EPSILON LTD,ZETA STORES,CHENNAI,600001,5.0,AWB1005,X
06.04.2025,D'DECOR EXPORTS,ALPHA FURNISHING,MUMBAI,400001,30.0,AWB1006,X
"""
SHIPMAP = """Shipper Name,Normalized Shipper
D'DECOR EXPORTS,DDecor
GAMMA TEXTILES,Gamma
"""
CITYMAP = """City,Cleaned City,Cleaned State,City Tier
MUMBAI,Mumbai,Maharashtra,Tier 1
PUNE,Pune,Maharashtra,Tier 2
DELHI,New Delhi,Delhi,Tier 1
CHENNAI,Chennai,Tamil Nadu,Tier 1
"""
CONSMAP = """Consignee-Destination,Normalized Consignee,DD Customer Name,ParentCode
ALPHA FURNISHING [MUMBAI],Alpha,Alpha Furnishing Pvt Ltd,P10
GAMMA RETAIL [DELHI],Gamma Retail,Gamma Retail Ltd,P11
"""
AWBMAP = """AWB No.,DD Category
AWB1001,Cat A
AWB1002,Cat A
AWB1004,Cat B
AWB1006,Cat A
"""

print('uploading fixtures...')
DS = {
    'txn':  upload_csv('txn.csv', TXN),
    'ship': upload_csv('shipmap.csv', SHIPMAP),
    'city': upload_csv('citymap.csv', CITYMAP),
    'cons': upload_csv('consmap.csv', CONSMAP),
    'awb':  upload_csv('awbmap.csv', AWBMAP),
}

# ------------------------------------------------------------- import wf ----
def import_yxmd(path):
    boundary = '----v' + uuid.uuid4().hex
    body = io.BytesIO()
    body.write(f'--{boundary}\r\n'.encode())
    body.write(f'Content-Disposition: form-data; name="file"; filename="{os.path.basename(path)}"\r\n'.encode())
    body.write(b'Content-Type: application/xml\r\n\r\n')
    body.write(open(path, 'rb').read())
    body.write(f'\r\n--{boundary}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/import/yxmd', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                          **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())

wf = import_yxmd(WF_PATH)
nodes = {n['id']: n for n in wf['nodes']}
print(f"  imported {len(wf['nodes'])} nodes / {len(wf['edges'])} edges; "
      f"{len(wf['issues'])} issues, {len(wf['unresolvedInputs'])} unresolved inputs")
for u in wf['unresolvedInputs']:
    print(f"    node {u['nodeId']}: {os.path.basename(u['path'])}")

# ------------------------------------- bind the file inputs to fixtures -----
# Match by the original filename recorded in the .yxmd.
BIND = {'2. Shipper Mapping': 'ship', '3. City-State-Zone': 'city',
        '4. Consignee Mapping': 'cons', 'AWB Mapping': 'awb'}
bound = 0
for u in wf['unresolvedInputs']:
    base = os.path.basename(u['path'])
    for frag, key in BIND.items():
        if base.startswith(frag):
            nodes[u['nodeId']]['config']['source'] = f"upload:{DS[key]}"
            bound += 1
            break
S.check('Import', 'every mapping workbook input was matched', bound, 4)

# The batch macro (SM_Excel_Fixer) that reads each Excel in the directory imports
# as a PASS-THROUGH placeholder, so the graph stays whole. To make the workflow
# runnable we feed the transaction fixture into the placeholder in place of the
# Directory scan it used to consume — exactly the substitution the importer's
# issue message asks for. Everything downstream is untouched.
ph = [n['id'] for n in wf['nodes'] if n['toolId'] == 'velocity.placeholder']
S.check('Import', 'the batch macro became a pass-through placeholder', len(ph), 1)
wf['nodes'].append({'id': 'TXN', 'toolId': 'velocity.input',
                    'config': {'source': f"upload:{DS['txn']}"}})
wf['edges'] = [e for e in wf['edges'] if e['target'] != ph[0]]
wf['edges'].append({'source': 'TXN', 'target': ph[0],
                    'sourceAnchor': 'output', 'targetAnchor': 'input'})

S_ph = ph[0]

def run(nid, anchor='output', limit=200):
    return rows_of(_post_json('/api/run', {'workflow': wf, 'nodeId': nid,
                                           'anchor': anchor, 'limit': limit}))

# ------------------------------------------------------------ stage checks --
# Node 3  Select: keep 7 fields, rename Pincode -> Consignee Pin
T = 'Node 3 · Select'
S.run(T, 'renames Pincode to Consignee Pin', lambda: 'Consignee Pin' in run('3')[0], True)
S.run(T, 'drops the deselected columns', lambda: 'Category' in run('3')[0], False)
S.run(T, 'passes all 6 records', lambda: len(run('3')), 6)

# Node 40 Filter [Weight] < 2 — the workflow consumes the FALSE branch
T = 'Node 40 · Filter'
S.run(T, 'False branch keeps Weight >= 2', lambda: len(run('40', 'false')), 5)
S.run(T, 'True branch is the light shipment', lambda:
      [r['Master AWB No'] for r in run('40', 'true')], ['AWB1003'])

# Node 38 Find Replace: AWB No. -> DD Category (whole word, FindAny)
T = 'Node 38 · Find Replace'
S.run(T, 'appends DD Category without changing row count', lambda: len(run('38')), 5)
S.run(T, 'matched AWB gets its category', lambda:
      {r['Master AWB No']: r.get('DD Category') for r in run('38')}['AWB1001'], 'Cat A')
S.run(T, 'unmatched AWB gets NULL', lambda:
      {r['Master AWB No']: r.get('DD Category') for r in run('38')}['AWB1005'], None)

# Node 52 Filter [DD Category] = "Other Cat" — FALSE branch continues
T = 'Node 52 · Filter'
S.run(T, 'False branch drops nothing here (no Other Cat rows)', lambda: len(run('52', 'false')), 5)

# Node 43 Formula: CleanDate / Month  (Quarter is enabled='false' -> must be skipped)
T = 'Node 43 · Formula'
S.run(T, 'CleanDate parses dd.mm.yyyy', lambda:
      str(run('43')[0]['CleanDate'])[:10], '2025-04-01')
S.run(T, 'CleanDate parses dd/mm/yyyy via the ELSEIF branch', lambda:
      all(r['CleanDate'] is not None for r in run('43')), True)
S.run(T, 'Month formats as %b-%y', lambda: run('43')[0]['Month'], 'Apr-25')
S.run(T, 'DISABLED formula (Quarter) is not evaluated', lambda:
      'Quarter' in run('43')[0], False,
      "the .yxmd marks Quarter enabled='false'")

# Node 42 Summarize: group by 5 fields, Sum(Weight)
T = 'Node 42 · Summarize'
S.run(T, 'groups to distinct shipper/consignee/destination rows', lambda: len(run('42')), 4)
S.run(T, 'sums Weight per group', lambda:
      sorted(r['Weight'] for r in run('42')), [15.0, 40.0, 55.0, 5.0][::1] if False else [5.0, 15.0, 40.0, 55.0],
      'MUMBAI/ALPHA via DDecor = 25 + 30 = 55')

# Node 50 Filter [Weight] < 10 — FALSE branch continues
T = 'Node 50 · Filter'
S.run(T, 'False branch keeps summed Weight >= 10', lambda: len(run('50', 'false')), 3)

# Node 12 Find Replace + Node 13 Formula: Normalized Shipper, NULL -> "Others"
T = 'Node 12/13 · Find Replace + Formula'
S.run(T, 'Normalized Shipper appended', lambda: 'Normalized Shipper' in run('12')[0], True)
S.run(T, 'NULL normalized shipper becomes "Others"', lambda:
      sorted({r['Normalized Shipper'] for r in run('13')}), ['DDecor', 'Others'],
      'DELTA MILLS is not in the mapping -> Others')
S.run(T, 'formula OVERWRITES the existing column (no duplicate)', lambda:
      len([k for k in run('13')[0] if k == 'Normalized Shipper']), 1)

# Node 17/19: city cleanup + Consignee [Destination] concatenation
T = 'Node 17/19 · Find Replace + Formula'
S.run(T, 'Cleaned City / State / Tier appended', lambda:
      all(k in run('17')[0] for k in ('Cleaned City', 'Cleaned State', 'City Tier')), True)
S.run(T, 'Cleaned City resolves', lambda:
      sorted({r['Cleaned City'] for r in run('19')}), ['Mumbai', 'New Delhi', 'Pune'])
S.run(T, 'Consignee [Destination] built by string +', lambda:
      sorted(r['Consignee [Destination]'] for r in run('19')),
      ['ALPHA FURNISHING [MUMBAI]', 'BETA DECOR [PUNE]', 'GAMMA RETAIL [DELHI]'],
      'Alteryx: [NEW CONSIGNEE] + " [" + [Destination] + "]"')

# Node 22/23: consignee mapping, Shipment Type + Normalized Weight
T = 'Node 22/23 · Consignee + classification'
S.run(T, 'Normalized Consignee appended', lambda: 'Normalized Consignee' in run('22')[0], True)
S.run(T, 'DD Customer Name renamed to Customer by node 72', lambda:
      'Customer' in run('72')[0], True)
S.run(T, 'Shipment Type computed', lambda:
      sorted({r['Shipment Type'] for r in run('23')}) != [], True)
S.run(T, 'Normalized Weight is signed by Shipment Type', lambda:
      all((r['Normalized Weight'] or 0) <= 0 or r['Shipment Type'] == 'sales'
          for r in run('23')), True)

# Terminal select
T = 'Node 71 · final Select'
S.run(T, 'workflow runs end-to-end to the terminal node', lambda: len(run('71')) > 0, True)
S.run(T, 'final schema matches the .yxmd selection', lambda:
      [k for k in run('71')[0]],
      ['Month', 'Shipper Name', 'Customer', 'Consignee Pin', 'Cleaned State',
       'Cleaned City', 'City Tier', 'Shipment Type', 'Normalized Distributor',
       'Normalized Weight', 'ParentCode'])

# The placeholder must be transparent: node 3 sees exactly what TXN produced.
T = 'Macro placeholder'
S.run(T, 'placeholder passes the substituted data through untouched', lambda:
      len(run(S_ph)), 6, 'an untranslatable step must not become a wall')
S.run(T, 'placeholder preserves the full schema', lambda:
      'Master AWB No' in run(S_ph)[0], True)

sys.exit(1 if S.summary() else 0)
