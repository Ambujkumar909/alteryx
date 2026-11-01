"""Verify Velocity against the REAL D'Decor production workbook.

`Anupam Sir/All Cats Excel/Performa ALL CATs till 31st July'26 - Copy.xlsx` is the
actual file the '1 Click Performa' workflow reads (sheet `Performa`, 2,988 dealer
rows x 100 columns). This script:

  1. uploads the workbook and re-parses it to the `Performa` sheet (timed),
  2. imports the real .yxmd and binds the input,
  3. runs the workflow's Formula node 137 (45 expressions) over every row,
  4. recomputes every formula INDEPENDENTLY in Python from the raw Excel values,
  5. diffs Velocity against the independent computation cell by cell,
  6. checks the reference PDF's time-invariant figure (Full FY25 = 1,561,635).

A pass means Velocity reproduces the workbook arithmetic on all ~134k computed
cells, not merely that the queries executed.
"""
from __future__ import annotations

import io
import json
import math
import os
import re
import sys
import time
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import auth_headers, Suite, _post_json, API      # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
XLSX = os.path.join(REPO, 'Anupam Sir', 'All Cats Excel',
                    "Performa ALL CATs till 31st July'26 - Copy.xlsx")
YXMD = os.path.join(REPO, 'smple_workflow', '1 Click Performa to Dealers -30th June.yxmd')

S = Suite('Velocity vs REAL production data — 1 Click Performa')
TIMES: dict[str, float] = {}


def timed(label):
    def deco(fn):
        def wrap(*a, **k):
            t0 = time.perf_counter()
            out = fn(*a, **k)
            TIMES[label] = time.perf_counter() - t0
            return out
        return wrap
    return deco


# ------------------------------------------------------------------ upload ---
@timed('upload workbook')
def upload_xlsx(path: str) -> dict:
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
        return json.loads(r.read())


@timed('reparse to Performa sheet')
def reparse(dsid: str) -> dict:
    return _post_json(f'/api/datasets/{dsid}/reparse',
                      {'sheet': 'Performa', 'firstRowHeader': True})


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


# --------------------------------------------- independent ground truth -----
def title_case(s):
    if s is None:
        return None
    return re.sub(r"[^\W_]+", lambda m: m.group(0)[0].upper() + m.group(0)[1:], str(s).lower())


def alt_round(x, mult):
    """Alteryx Round(x, mult): nearest MULTIPLE of mult, halves round UP.

    Confirmed by a Designer (AMP) run, backend/tests/alteryx_truth: Round(-26302.5, 1)
    = -26302 and Round(-1.5, 1) = -1 (this used to say "half away from zero", which
    gave -26303 for dealer 104934's Base Sale)."""
    if x is None:
        return None
    return math.floor(float(x) * (1.0 / mult) + 0.5) * mult


def tostring(x, dec, sep):
    if x is None:
        return None
    if sep:
        return f'{float(x):,.{dec}f}'
    return f'{float(x):.{dec}f}'


def num(x):
    if x is None:
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def expected_row(d: dict) -> dict:
    """Formula 137, recomputed from the raw Excel row. NULL-propagating."""
    out = {}
    out['Placeholder'] = title_case(d.get('Proper'))
    out['City_Proper'] = title_case(d.get('City'))
    for src, dst in [('Fabric Reg %Chg', 'Fabric Reg %Chg'),
                     ('Fabricare Reg %Chg', 'Fabricare Reg %Chg'),
                     ('Surplus %Chg', 'Surplus %Chg'),
                     ('Roll Module %Chg', 'Roll Module %Chg'),
                     ('MTM Reg %Chg', 'Mtm %Chg'),
                     ('Wallpaper %Chg', 'Wallpaper %Chg'),
                     ('Fur Mkt Reg %Chg', 'Fur Mkt %Chg'),
                     ('Bed & Bath %Chg', 'Bed & Bath %Chg'),
                     ('Total Sale %Chg', 'Total Sale %Chg'),
                     ('SL 0-1 DAYS', 'SL 0-1 DAYS'), ('SL 2-3 DAYS', 'SL 2-3 DAYS'),
                     ('SL 4-10 DAYS', 'SL 4-10 DAYS'), ('SL 10+ DAYS', 'SL 10+ DAYS')]:
        v = num(d.get(src))
        out[dst] = None if v is None else v * 100
    out['Start Month'] = 'April'
    td = d.get('Till Date')
    out['Last Month'] = td.strftime('%d, %B, %Y') if td is not None else None

    def money(src):
        v = num(d.get(src))
        return None if v is None else tostring(alt_round(v, 1), 0, 1)

    out['Total Reward'] = money('Reward\nTotal')
    out['Base Sale'] = money('BASE SALE\nFY23')
    out['Current Year'] = money('SALE\nOverall')

    def pct(src):
        v = num(d.get(src))
        return None if v is None else tostring(v * 100, 1, 0) + '%'

    out['Reward % of Sale'] = pct('Reward\nAs % of SALE')
    for n in (10, 20, 30, 50):
        out[f'{n}% RAPOS'] = pct(f'TOTAL\n{n}% REWARD\n% of SALE')
        bal = d.get(f'BALANCE\n{n}% TARGET')
        if bal is not None and str(bal) != 'Achieved':
            v = num(bal)
            out[f'{n}% Balance'] = None if v is None else tostring(v, 0, 1)
        else:
            out[f'{n}% Balance'] = 'Achieved' if bal is not None else None
        out[f'{n}% Reward'] = money(f'TOTAL\n{n}% REWARD')
        out[f'{n}% Tgt'] = money(f'{n}% Target')
    out['0_30'] = money('0 - 30')
    out['30_60'] = money('30 - 60')
    out['60_90'] = money('60 - 90')
    out['>90'] = money('90+')
    out['OD'] = money('Total Overdue')
    out['OS'] = money('Total Outstanding')
    out['FY24 Full'] = money('Reg + FC+ MTM')
    parts = [d.get('Sales Rep'), d.get('Zone'), d.get('Parent Name')]
    out['FileName'] = (None if any(p is None for p in parts)
                       else f'{parts[0]}_{parts[1]}_{parts[2]}')
    return out


# Excel formula-error values. Alteryx's Input tool reads these as Null; openpyxl
# (data_only) hands back the cached error TEXT, so the ground-truth reader must
# normalise or it would demand the engine reproduce '#N/A' strings Alteryx never
# emits. The engine's calamine ingest already yields Null.
EXCEL_ERRORS = {'#N/A', '#REF!', '#DIV/0!', '#VALUE!', '#NAME?', '#NULL!', '#NUM!',
                '#GETTING_DATA', '#SPILL!', '#CALC!'}


def cell_norm(v):
    if isinstance(v, str) and v in EXCEL_ERRORS:
        return None
    return v


def key_of(v) -> str:
    """Cust ID arrives as 100742 from openpyxl and 100742.0 from the engine."""
    f = num(v)
    if f is not None and float(f).is_integer():
        return str(int(f))
    return str(v).strip()


def load_truth() -> dict:
    from openpyxl import load_workbook
    wb = load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb['Performa']
    it = ws.iter_rows(values_only=True)
    hdr = [str(h) if h is not None else f'col{i}' for i, h in enumerate(next(it))]
    truth = {}
    for r in it:
        d = {k: cell_norm(v) for k, v in zip(hdr, r)}
        cid = d.get('Cust ID')
        if cid is None:
            continue
        truth[key_of(cid)] = expected_row(d)
    wb.close()
    return truth


def close(a, b) -> bool:
    """Value equality that tolerates float representation, not arithmetic drift."""
    if a is None and (b is None or b == ''):
        return True
    if b is None and (a is None or a == ''):
        return True
    na, nb = num(a), num(b)
    if na is not None and nb is not None:
        return math.isclose(na, nb, rel_tol=1e-9, abs_tol=1e-6)
    return str(a) == str(b)


def main() -> int:
    print(f'workbook: {os.path.getsize(XLSX)/1e6:.1f} MB')
    info = upload_xlsx(XLSX)
    print(f"uploaded as {info['id']} in {TIMES['upload workbook']:.1f}s "
          f"(sheets: {len(info.get('sheets') or [])})")
    info = reparse(info['id'])
    print(f"reparsed to Performa in {TIMES['reparse to Performa sheet']:.1f}s: "
          f"{info['rows']} rows x {len(info['columns'])} cols")
    S.check('Ingest', 'row count matches the sheet', info['rows'], 2988)

    wf = import_yxmd(YXMD)
    nodes = {n['id']: n for n in wf['nodes']}
    nodes['37']['config']['source'] = f"upload:{info['id']}"

    def run(nid, anchor='output', limit=4000):
        return _post_json('/api/run', {'workflow': wf, 'nodeId': nid,
                                       'anchor': anchor, 'limit': limit})

    t0 = time.perf_counter()
    r176 = run('176', limit=1)
    TIMES['pre-formula (176)'] = time.perf_counter() - t0
    S.check('Pipeline', 'select 176 sees every dealer row', r176['total'], 2988)

    t0 = time.perf_counter()
    r137 = run('137')
    TIMES['formula 137, all rows'] = time.perf_counter() - t0
    rows = r137['rows']
    S.check('Pipeline', 'formula 137 keeps every row', r137['total'], 2988)

    truth = load_truth()
    S.check('Ground truth', 'independent computation covers every dealer',
            len(truth), 2988)

    # ---------------- the deep diff: every formula output, every row ---------
    checked = 0
    diffs: list[str] = []
    per_col: dict[str, int] = {}
    for vr in rows:
        cid = key_of(vr.get('Cust ID'))
        exp = truth.get(cid)
        if exp is None:
            diffs.append(f'row {cid!r}: not in ground truth')
            continue
        for col, want in exp.items():
            got = vr.get(col)
            checked += 1
            if not close(got, want):
                per_col[col] = per_col.get(col, 0) + 1
                if len(diffs) < 12:
                    diffs.append(f'{cid} · {col}: velocity={got!r} expected={want!r}')
    print(f'\ncompared {checked:,} computed cells across {len(rows):,} rows')
    S.check('Deep diff', 'every computed cell matches the independent calculation',
            len(diffs), 0)
    if diffs:
        print('mismatching columns:', per_col)
        for d in diffs:
            print('  DIFF', d)

    # ---------------- the reference-PDF anchor value -------------------------
    al = next((r for r in rows
               if 'alankar mangal' in str(r.get('Proper') or '').lower()), None)
    S.check('Reference PDF', 'the Alankar dealer row is present', al is not None, True)
    if al:
        S.check('Reference PDF', "Full FY25 Sale formats to the PDF's 1,561,635",
                al.get('FY24 Full'), '1,561,635')
        S.check('Reference PDF', 'FileName matches the PDF filename pattern',
                al.get('FileName'), 'Amar_Rest of Mah_Alankar Mangal Decor Furnishings P.')
        S.check('Reference PDF', 'Placeholder is TitleCased for the letter head',
                al.get('Placeholder'), 'Alankar Mangal Decor Furnishings P.')
        S.check('Reference PDF', 'Last Month renders from Till Date',
                al.get('Last Month'), '31, July, 2026')

    # ---------------- downstream: the send-gate filter -----------------------
    t0 = time.perf_counter()
    r167 = run('167', 'true', limit=1)
    TIMES['full chain to filter 167'] = time.perf_counter() - t0
    S.check('Pipeline', 'the final send-gate filter still runs on real data',
            r167['total'] > 0, True)
    print(f"filter 167 (Parent Code not null) passes {r167['total']:,} rows")

    print('\n--- timings ---')
    for k, v in TIMES.items():
        print(f'  {k:28} {v:7.2f}s')
    return S.summary()


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
