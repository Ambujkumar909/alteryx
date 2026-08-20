"""Verify the SM File Cleaning workflow against the REAL mapping workbooks.

`Anupam Sir/Sm Mapping/` holds the actual lookup files the workflow reads:
Shipper Mapping (572 rows), City-State-Zone (614), Consignee Mapping (77,882).
Transactions are not in the folder, so a small fixture is built FROM real mapping
entries — every lookup then exercises the production tables, and the expected
outputs are taken independently from the workbooks themselves.
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import auth_headers, upload_csv, rows_of, Suite, _post_json, API   # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
MAPDIR = os.path.join(REPO, 'Anupam Sir', 'Sm Mapping')
YXMD = os.path.join(REPO, 'smple_workflow',
                    'SM File Cleaning Workflow (Normalized Shipper) v5 16022026 '
                    '- Apr25 to Mar26h - Copy.yxmd')

S = Suite('Velocity vs REAL SM mapping workbooks')
TIMES: dict[str, float] = {}


def upload_file(path: str, sheet: str | None = None) -> dict:
    t0 = time.perf_counter()
    b = '----v' + uuid.uuid4().hex
    body = io.BytesIO()
    body.write(f'--{b}\r\n'.encode())
    body.write(f'Content-Disposition: form-data; name="file"; '
               f'filename="{os.path.basename(path)}"\r\n'.encode())
    body.write(b'Content-Type: application/octet-stream\r\n\r\n')
    with open(path, 'rb') as fh:
        body.write(fh.read())
    body.write(f'\r\n--{b}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/datasets', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={b}', **auth_headers()})
    with urllib.request.urlopen(req, timeout=600) as r:
        info = json.loads(r.read())
    if sheet:
        info = _post_json(f"/api/datasets/{info['id']}/reparse",
                          {'sheet': sheet, 'firstRowHeader': True})
    TIMES[os.path.basename(path)[:34]] = time.perf_counter() - t0
    return info


def import_yxmd(path: str) -> dict:
    b = '----v' + uuid.uuid4().hex
    body = io.BytesIO()
    body.write(f'--{b}\r\n'.encode())
    body.write(f'Content-Disposition: form-data; name="file"; '
               f'filename="{os.path.basename(path)}"\r\n'.encode())
    body.write(b'Content-Type: application/xml\r\n\r\n')
    with open(path, 'rb') as fh:
        body.write(fh.read())
    body.write(f'\r\n--{b}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/import/yxmd', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={b}', **auth_headers()})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())


def read_map(path: str, sheet: str) -> list[dict]:
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet]
    it = ws.iter_rows(values_only=True)
    # the engine's ingest drops blank rows before header detection; match it
    first = next(it)
    while not any(v is not None and str(v).strip() for v in first):
        first = next(it)
    hdr = [str(h).replace('\r\n', '\n') if h is not None else f'col{i}'
           for i, h in enumerate(first)]
    out = [dict(zip(hdr, r)) for r in it
           if any(v is not None and str(v).strip() for v in r)]
    wb.close()
    return out


def main() -> int:
    ship_p = os.path.join(MAPDIR, "2. Shipper Mapping - Master Feb'26.xlsx")
    city_p = os.path.join(MAPDIR, "3. City-State-Zone Mapping - Feb'26.xlsx")
    cons_p = os.path.join(MAPDIR, "4. Consignee Mapping - Feb'26.xlsx")

    ship_rows = [r for r in read_map(ship_p, 'Sheet1') if r.get('Shipper Name')]
    city_rows = [r for r in read_map(city_p, 'Sheet1') if r.get('City')]
    cons_rows = [r for r in read_map(cons_p, 'Sheet1')
                 if r.get('Consignee-Destination')]
    print(f'real mappings: shippers={len(ship_rows)} cities={len(city_rows)} '
          f'consignees={len(cons_rows)}')

    # fixture transactions built FROM real mapping entries, plus one unmapped row
    s0, s1 = ship_rows[0], ship_rows[len(ship_rows) // 2]
    c0 = next(r for r in cons_rows if r.get('Normalized Consignee'))
    cd = str(c0['Consignee-Destination'])
    # Consignee-Destination is "NAME [CITY]"
    cons_name, _, cons_city = cd.rpartition(' [')
    cons_city = cons_city.rstrip(']')
    city_lut = {str(r['City']).strip(): r for r in city_rows}
    city_row = city_lut.get(cons_city)

    def cell(v):
        sv = '' if v is None else str(v)
        return '"' + sv.replace('"', '""') + '"'

    txn_rows = [
        ['01.04.2025', s0['Shipper Name'], cons_name, cons_city, '400001', '25.0', 'AWB1', 'X'],
        ['02.04.2025', s1['Shipper Name'], cons_name, cons_city, '400001', '30.0', 'AWB2', 'X'],
        ['03.04.2025', 'ZZ UNMAPPED SHIPPER', cons_name, cons_city, '400001', '15.0', 'AWB3', 'X'],
    ]
    hdr = ('Current Date,Shipper Name,NEW CONSIGNEE,Destination,'
           'Pincode,Weight,Master AWB No,Category')
    txn_csv = hdr + '\n' + '\n'.join(','.join(cell(c) for c in r) for r in txn_rows) + '\n'

    ds_ship = upload_file(ship_p, 'Sheet1')
    ds_city = upload_file(city_p, 'Sheet1')
    ds_cons = upload_file(cons_p, 'Sheet1')
    ds_txn = {'id': upload_csv('sm-txn.csv', txn_csv)}
    ds_awb = {'id': upload_csv('sm-awb.csv', 'AWB No.,DD Category\nAWB1,Cat A\n')}
    S.check('Ingest', 'the 77k-row consignee mapping loads whole',
            ds_cons['rows'], len(cons_rows))

    wf = import_yxmd(YXMD)
    nodes = {n['id']: n for n in wf['nodes']}
    bind = {'2. Shipper Mapping': ds_ship, '3. City-State-Zone': ds_city,
            '4. Consignee Mapping': ds_cons, 'AWB Mapping': ds_awb}
    for u in wf['unresolvedInputs']:
        base = os.path.basename(u['path'])
        for frag, info in bind.items():
            if base.startswith(frag):
                nodes[u['nodeId']]['config']['source'] = f"upload:{info['id']}"
                nodes[u['nodeId']]['config'].pop('sourcePath', None)
    ph = [n['id'] for n in wf['nodes'] if n['toolId'] == 'velocity.placeholder']
    wf['nodes'].append({'id': 'TXN', 'toolId': 'velocity.input', 'x': 0, 'y': 0,
                        'config': {'source': f"upload:{ds_txn['id']}"}})
    wf['edges'] = [e for e in wf['edges'] if e['target'] != ph[0]]
    wf['edges'].append({'id': 'eTXN', 'source': 'TXN', 'target': ph[0],
                        'sourceAnchor': 'output', 'targetAnchor': 'input'})

    def run(nid, anchor='output', limit=100):
        return rows_of(_post_json('/api/run', {'workflow': wf, 'nodeId': nid,
                                               'anchor': anchor, 'limit': limit}))

    t0 = time.perf_counter()
    r13 = run('13')     # Normalized Shipper (real 572-row lookup + Others default)
    TIMES['shipper lookup chain'] = time.perf_counter() - t0
    # Summarize 42 grouped away the AWB, so key the grouped rows by Shipper Name.
    by_ship = {r['Shipper Name']: r for r in r13}
    S.check('Shipper lookup', 'a real shipper resolves to its real normalization',
            by_ship[str(s0['Shipper Name'])].get('Normalized Shipper'),
            str(s0['Normalized Shipper']))
    S.check('Shipper lookup', 'a second real shipper resolves too',
            by_ship[str(s1['Shipper Name'])].get('Normalized Shipper'),
            str(s1['Normalized Shipper']))
    S.check('Shipper lookup', 'an unmapped shipper becomes Others',
            by_ship['ZZ UNMAPPED SHIPPER'].get('Normalized Shipper'), 'Others')

    if city_row is not None:
        r19 = run('19')
        got = {r['Shipper Name']: r for r in r19}
        S.check('City lookup', 'the real city mapping resolves Cleaned City',
                str(got[str(s0['Shipper Name'])].get('Cleaned City')),
                str(city_row.get('Cleaned City')))
        S.check('City lookup', 'and Cleaned State',
                str(got[str(s0['Shipper Name'])].get('Cleaned State')),
                str(city_row.get('Cleaned State')))

    t0 = time.perf_counter()
    r22 = run('22')     # consignee lookup against ALL 77,882 real rows
    TIMES['consignee lookup (77k rows)'] = time.perf_counter() - t0
    got22 = {r['Shipper Name']: r for r in r22}
    S.check('Consignee lookup', 'the 77k-row mapping resolves the consignee',
            str(got22[str(s0['Shipper Name'])].get('Normalized Consignee')),
            str(c0.get('Normalized Consignee')))

    t0 = time.perf_counter()
    r71 = run('71')
    TIMES['full SM chain (node 71)'] = time.perf_counter() - t0
    S.check('End to end', 'the terminal Select emits its 11-column schema',
            len(r71[0].keys()) if r71 else 0, 11)

    print('\n--- timings ---')
    for k, v in TIMES.items():
        print(f'  {k:34} {v:7.2f}s')
    return S.summary()


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
