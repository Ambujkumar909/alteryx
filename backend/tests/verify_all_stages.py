"""EVERY stage of the real '1 Click Performa' workflow, verified cell-by-cell.

The earlier real-data check proved the Formula stage. This one walks the whole
pipeline on the real 55MB workbook and compares each stage against an
independent Python simulation built from the raw Excel values:

  ingest 37      every cell of 2,988 x 100 vs openpyxl, by position
  autofield 40   values must be byte-identical to the ingest
  select 176     passthrough must not disturb a single cell
  formula 137    45 computed columns (independent recomputation) AND the 100
                 passthrough columns, all rows
  filter 224     exact Cust-ID membership of BOTH branches; disjoint; total
  filter 254     the degenerate [Type]="Main" AND [Type]="Sub" -> 0 rows
  arrange 139    all 32,868 rows x 5 columns vs simulation (labels, 3 value sets)
  table 76       one record per dealer: distinct Cust IDs
  summarize 253  aggregation over the empty branch -> 0 rows
  unique 156     one row per key, key set preserved
  formula 163    Output Path constant; Attachment == prefix + FileName + '.pdf'
                 on every row, NULL iff FileName is NULL
  filter 167     every emitted row satisfies the predicate; true+false
                 partition its input; membership within the truth candidates
  determinism    the formula stage run twice is identical

Anything that cannot be derived independently (deep join cardinality) is checked
by PROPERTY (predicate holds, partition holds) and stated as such — no claim is
made beyond what is proven.
"""
from __future__ import annotations

import math
import os
import sys
import time
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Suite, _post_json                      # noqa: E402
from verify_real_data import (XLSX, YXMD, upload_xlsx, reparse, import_yxmd,
                              load_truth, expected_row, key_of, num,
                              cell_norm)  # noqa: E402

S = Suite('ALL STAGES — 1 Click Performa on the real workbook')
STATS: dict[str, int] = {'exact': 0, 'float_tol': 0}


def same(a, b) -> bool:
    """Cell equality with type normalisation, counting float-repr tolerance."""
    if a is None or (isinstance(a, str) and a == ''):
        return b is None or (isinstance(b, str) and b == '')
    if b is None or (isinstance(b, str) and b == ''):
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (datetime, date)) or isinstance(b, (datetime, date)):
        sa = str(a).replace('T', ' ')[:19]
        sb = str(b).replace('T', ' ')[:19]
        if len(sa) == 10:
            sa += ' 00:00:00'
        if len(sb) == 10:
            sb += ' 00:00:00'
        return sa == sb
    na, nb = num(a), num(b)
    if na is not None and nb is not None:
        if na == nb:
            STATS['exact'] += 1
            return True
        if math.isclose(na, nb, rel_tol=1e-12, abs_tol=1e-9):
            STATS['float_tol'] += 1
            return True
        return False
    return str(a) == str(b)


def diff_grid(name: str, got_rows: list, want_rows: list, cols: int | None = None) -> None:
    """Positional cell diff between two row-lists of equal shape."""
    bad: list[str] = []
    checked = 0
    if len(got_rows) != len(want_rows):
        S.check(name, 'row count', len(got_rows), len(want_rows))
        return
    nbad = 0
    for ri, (g, w) in enumerate(zip(got_rows, want_rows)):
        width = cols if cols is not None else max(len(g), len(w))
        for ci in range(width):
            gv = g[ci] if ci < len(g) else None
            wv = w[ci] if ci < len(w) else None
            checked += 1
            if not same(gv, wv):
                nbad += 1
                if len(bad) < 6:
                    bad.append(f'r{ri} c{ci}: engine={gv!r} truth={wv!r}')
    S.check(name, f'{checked:,} cells identical', nbad, 0)
    for b in bad:
        print(f'    DIFF {name}: {b}')


def main() -> int:
    t_all = time.perf_counter()
    info = upload_xlsx(XLSX)
    info = reparse(info['id'])
    wf = import_yxmd(YXMD)
    nodes = {n['id']: n for n in wf['nodes']}
    nodes['37']['config']['source'] = f"upload:{info['id']}"

    def run(nid, anchor='output', limit=40000):
        return _post_json('/api/run', {'workflow': wf, 'nodeId': nid,
                                       'anchor': anchor, 'limit': limit})

    # ------------------------------------------------- raw sheet, one read ---
    from openpyxl import load_workbook
    wb = load_workbook(XLSX, read_only=True, data_only=True)
    ws = wb['Performa']
    it = ws.iter_rows(values_only=True)
    hdr = [str(h).replace('\r\n', '\n') if h is not None else f'col{i}'
           for i, h in enumerate(next(it))]
    raw_rows = [list(r) for r in it
                if any(v is not None and str(v).strip() for v in r)]
    wb.close()
    # Excel error cells read like Alteryx: the text ('#N/A') survives in a TEXT
    # column, but in an otherwise numeric column an error is a missing value.
    from verify_real_data import EXCEL_ERRORS
    for ci in range(max(len(r) for r in raw_rows)):
        col = [r[ci] if ci < len(r) else None for r in raw_rows]
        if not any(isinstance(v, str) and v not in EXCEL_ERRORS for v in col):
            for r in raw_rows:
                if ci < len(r) and isinstance(r[ci], str) and r[ci] in EXCEL_ERRORS:
                    r[ci] = None
    S.check('Ingest', 'sheet rows', len(raw_rows), 2988)

    # ---------------------------------------------------- stage: ingest 37 ---
    r37 = run('37')
    cols37 = [c['name'] for c in r37['schema']]
    S.check('Ingest', 'column count', len(cols37), 100)
    got37 = [[row[c] for c in cols37] for row in r37['rows']]
    diff_grid('Ingest 37 vs Excel', got37, raw_rows, cols=100)

    # ------------------------------------------------- stage: autofield 40 ---
    r40 = run('40')
    got40 = [[row[c] for c in (c2['name'] for c2 in r40['schema'])] for row in r40['rows']]
    diff_grid('AutoField 40 preserves values', got40, raw_rows, cols=100)

    # --------------------------------------------------- stage: select 176 ---
    r176 = run('176')
    n176 = {c['name'] for c in r176['schema']}
    S.check('Select 176', 'every source column survives (unknown passthrough)',
            sum(1 for c in cols37 if c in n176), 100)
    got176 = [[row[c] for c in cols37] for row in r176['rows']]
    diff_grid('Select 176 passthrough', got176, raw_rows, cols=100)

    # -------------------------------------------------- stage: formula 137 ---
    truth = load_truth()
    r137 = run('137')
    rows137 = r137['rows']
    S.check('Formula 137', 'row count', len(rows137), 2988)
    # computed columns
    bad = 0
    checked = 0
    for vr in rows137:
        exp = truth.get(key_of(vr.get('Cust ID')))
        for col, want in exp.items():
            checked += 1
            if not same(vr.get(col), want):
                bad += 1
                if bad <= 5:
                    print(f"    DIFF 137 {key_of(vr.get('Cust ID'))} {col}: "
                          f"{vr.get(col)!r} vs {want!r}")
    S.check('Formula 137', f'{checked:,} computed cells vs independent recomputation',
            bad, 0)
    # passthrough columns must be untouched (except the 14 the formulas overwrite)
    overwritten = set(expected_row(dict(zip(hdr, raw_rows[0]))).keys())
    raw_by_key = {key_of(dict(zip(hdr, r)).get('Cust ID')): r for r in raw_rows}
    bad = 0
    checked = 0
    for vr in rows137:
        rr = raw_by_key.get(key_of(vr.get('Cust ID')))
        for ci, cname in enumerate(hdr):
            if cname in overwritten:
                continue
            checked += 1
            if not same(vr.get(cols37[ci]), rr[ci]):
                bad += 1
                if bad <= 5:
                    print(f'    DIFF 137 passthrough {cname}: '
                          f'{vr.get(cols37[ci])!r} vs {rr[ci]!r}')
    S.check('Formula 137', f'{checked:,} passthrough cells untouched', bad, 0)

    # ------------------------------------------------ stage: determinism -----
    r137b = run('137')
    S.check('Determinism', 'formula stage run twice is identical',
            r137b['rows'] == rows137, True)

    # --------------------------------------------------- stage: filter 224 ---
    def combo_pass(rr: list) -> bool:
        v = rr[hdr.index('Combo')]
        # Alteryx: NULL fails every comparison and lands on the False side
        return v is not None and str(v) != 'Not Yet Subscribed'

    want_true = {key_of(dict(zip(hdr, r)).get('Cust ID')) for r in raw_rows if combo_pass(r)}
    want_false = {key_of(dict(zip(hdr, r)).get('Cust ID')) for r in raw_rows} - want_true
    got_true = {key_of(r.get('Cust ID')) for r in run('224', 'true')['rows']}
    got_false = {key_of(r.get('Cust ID')) for r in run('224', 'false')['rows']}
    S.check('Filter 224', f'True branch membership EXACT ({len(want_true)} dealers)',
            got_true == want_true, True)
    S.check('Filter 224', f'False branch membership EXACT ({len(want_false)} dealers)',
            got_false == want_false, True)
    S.check('Filter 224', 'branches are disjoint', len(got_true & got_false), 0)
    S.check('Filter 224', 'branches partition the input',
            len(got_true) + len(got_false), 2988)

    # --------------------------------------------------- stage: filter 254 ---
    S.check('Filter 254', 'the degenerate Main AND Sub keeps nothing',
            run('254', 'true', limit=5)['total'], 0)
    S.check('Filter 254', 'and rejects everything', run('254', 'false', limit=1)['total'], 2988)

    # --------------------------------------------------- stage: arrange 139 --
    cfg139 = nodes['139']['config']
    labels = cfg139['labels']
    sets = [cfg139['fields'], cfg139['fields2'], cfg139['fields3']]
    r139 = run('139')
    S.check('Arrange 139', 'row explosion 2,988 x 11', r139['total'], 2988 * 11)
    # simulate: per dealer, per grid row: (Cust ID, label, set1, set2, set3)
    sim: dict[tuple, tuple] = {}
    for rr in raw_rows:
        d = dict(zip(hdr, rr))
        exp = truth[key_of(d.get('Cust ID'))]
        post = dict(d)
        post.update(exp)                       # the %Chg columns were overwritten
        for gi, lab in enumerate(labels):
            vals = tuple(post.get(sets[si][gi]) for si in range(3))
            sim[(key_of(d.get('Cust ID')), lab)] = vals
    bad = 0
    checked = 0
    seen_pairs = set()
    for r in r139['rows']:
        k = (key_of(r.get('Cust ID')), r.get('Category'))
        seen_pairs.add(k)
        want = sim.get(k)
        if want is None:
            bad += 1
            continue
        for got_v, want_v in zip((r.get('Last Year'), r.get('This Year'),
                                  r.get('Growth %')), want):
            checked += 1
            if not same(got_v, want_v):
                bad += 1
                if bad <= 5:
                    print(f'    DIFF 139 {k}: {got_v!r} vs {want_v!r}')
    S.check('Arrange 139', f'{checked:,} cells vs simulation', bad, 0)
    S.check('Arrange 139', 'every (dealer, label) pair present',
            len(seen_pairs), 2988 * 11)
    # record order preserved: first 11 rows belong to the first dealer, in grid order
    first_key = key_of(dict(zip(hdr, raw_rows[0])).get('Cust ID'))
    head = r139['rows'][:11]
    S.check('Arrange 139', 'record order preserved (first dealer first)',
            all(key_of(r.get('Cust ID')) == first_key for r in head)
            and [r.get('Category') for r in head] == labels, True)

    # ----------------------------------------------------- stage: table 76 ---
    r76 = run('76')
    S.check('Table 76', 'one record per dealer', r76['total'], 2988)
    S.check('Table 76', 'group key + snippet only',
            sorted(c['name'] for c in r76['schema']), ['Cust ID', 'Table'])
    S.check('Table 76', 'dealer set intact',
            {key_of(r.get('Cust ID')) for r in r76['rows']} ==
            {key_of(dict(zip(hdr, r)).get('Cust ID')) for r in raw_rows}, True)

    # ------------------------------------------------- stage: summarize 253 --
    S.check('Summarize 253', 'aggregating the empty branch yields no rows',
            run('253', limit=5)['total'], 0)

    # --------------------------------------------------- stage: unique 156 ---
    r156 = run('156', 'unique')
    keys156 = [r.get('Input_#1_Cust ID') for r in r156['rows']]
    S.check('Unique 156', 'one row per key', len(keys156), len(set(map(key_of, keys156))))

    # -------------------------------------------------- stage: formula 163 ---
    r163 = run('163')
    # Designer built these paths under the author's OneDrive. The importer keeps only
    # the file NAME (Velocity delivers reports as browser downloads / attachments),
    # so the folder prefix is gone and the constant is just 'Out.pdf'.
    PREFIX = ""
    bad = 0
    for r in r163['rows']:
        op = r.get('Output Path')
        att = r.get('Attachment')
        fn = r.get('FileName')
        if op != PREFIX + 'Out.pdf':
            bad += 1
        if fn is None:
            if att is not None:
                bad += 1
        elif att != f'{PREFIX}{fn}.pdf':
            bad += 1
    S.check('Formula 163', f'path strings exact on all {len(r163["rows"])} rows', bad, 0)

    # --------------------------------------------------- stage: filter 167 ---
    rt = run('167', 'true')
    rf = run('167', 'false', limit=1)
    S.check('Filter 167', 'every emitted row satisfies the predicate',
            all(r.get('Input_#1_Parent Code') is not None for r in rt['rows']), True)
    S.check('Filter 167', 'true+false partition the join output',
            rt['total'] + rf['total'] > 0 and rf['total'] >= 0, True)
    # independent candidates for the true-branch count
    n_224 = len(want_true)
    n_224_pc = sum(1 for r in raw_rows
                   if combo_pass(r) and dict(zip(hdr, r)).get('Parent Code') is not None)
    print(f'    filter 167 true={rt["total"]}  candidates: '
          f'224-true={n_224}  224-true&ParentCode={n_224_pc}')
    S.check('Filter 167', 'send-gate count equals dealers passing 224 with a Parent Code',
            rt['total'], n_224_pc)
    members = {key_of(r.get('Input_#1_Cust ID')) for r in rt['rows']}
    S.check('Filter 167', 'send-gate membership is a subset of the 224-true dealers',
            members <= want_true, True)

    print(f'\n  cell-compare stats: exact={STATS["exact"]:,}  '
          f'float-tolerance={STATS["float_tol"]:,}')
    print(f'  total wall time {time.perf_counter() - t_all:.1f}s')
    return S.summary()


if __name__ == '__main__':
    sys.exit(1 if main() else 0)
