"""EVERY enabled tool of '1 Click Performa' verified on the real workbook.

verify_all_stages.py proves the backbone. This one goes tool-by-tool: every
ENABLED node (comments/containers aside) is run through the engine and each
output is diffed against an INDEPENDENT Python recomputation applied to that
node's own (already verified) input grids — a chain of custody from the raw
Excel bytes to the Render node's doorstep:

  input/autofield  vs openpyxl raw values
  select           grid config applied in Python (keep/rename/unknown)
  formula          the 45 Formula-137 expressions + the two 163 concats
  filter           predicate recomputed per row, BOTH branches, partition law
  textbox/layout   passthrough cell-exact, declared snippet field appended NULL
  headerfooter     pure page furniture: appends nothing, identity passthrough
  arrange          full row expansion; grid blanks are POSITIONAL -> NULL cells
  table (grouped)  one record per distinct group tuple
  join/joinmulti   inner / full-outer-by-per-input-keys simulated in Python,
                   engine output column names DISCOVERED (bare / Input_#N_ /
                   suffixed), every input cell accounted for per key
  unique           one row per key tuple (any representative)
  sort/summarize   empty-branch laws
  blockuntildone   output 'one' is the identity
  browse/render    identity with their input
  disabled tools   the engine must REFUSE to compile them

Join output row ORDER is pinned at the join itself (Alteryx sorts joins by the
join fields; the engine now emits ORDER BY key). SQL does not carry a subquery's
order through later operators, so join-DESCENDED nodes are compared per key.
"""
from __future__ import annotations

import math
import os
import re
import sys
import time
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Suite, _post_json                       # noqa: E402
from verify_real_data import (XLSX, YXMD, upload_xlsx, reparse, import_yxmd,
                              load_truth, expected_row, key_of, num,
                              cell_norm)                    # noqa: E402

S = Suite('EVERY TOOL — 1 Click Performa on the real workbook')


def same(a, b) -> bool:
    if a is None or (isinstance(a, str) and a == ''):
        return b is None or (isinstance(b, str) and b == '')
    if b is None or (isinstance(b, str) and b == ''):
        return False
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    if isinstance(a, (datetime, date)) or isinstance(b, (datetime, date)):
        sa, sb = str(a).replace('T', ' ')[:19], str(b).replace('T', ' ')[:19]
        if len(sa) == 10:
            sa += ' 00:00:00'
        if len(sb) == 10:
            sb += ' 00:00:00'
        return sa == sb
    na, nb = num(a), num(b)
    if na is not None and nb is not None:
        return na == nb or math.isclose(na, nb, rel_tol=1e-12, abs_tol=1e-9)
    return str(a) == str(b)


def find_key(cols):
    """The dealer key column of a grid, by naming convention."""
    for c in cols:
        if c == 'Cust ID' or c.endswith('Cust ID'):
            return c
    return cols[0]


def diff_rows(name, got, want, cols=None, gkey=None, wkey=None):
    """got/want: row-dict lists. gkey/wkey: sort keys (join-descended grids)."""
    if len(got) != len(want):
        S.check(name, 'row count', len(got), len(want))
        return
    if gkey:
        got = sorted(got, key=lambda r: key_of(r.get(gkey)) or '')
        want = sorted(want, key=lambda r: key_of(r.get(wkey or gkey)) or '')
    use = cols if cols is not None else (list(want[0].keys()) if want else [])
    bad = checked = 0
    samples = []
    for g, w in zip(got, want):
        for c in use:
            checked += 1
            if not same(g.get(c), w.get(c)):
                bad += 1
                if len(samples) < 4:
                    samples.append(f'{c}: engine={str(g.get(c))[:40]!r} want={str(w.get(c))[:40]!r}')
    S.check(name, f'{checked:,} cells vs independent recomputation', bad, 0)
    for s_ in samples:
        print(f'    DIFF {name}: {s_}')


# --------------------------------------------------------------------- setup
T0 = time.perf_counter()
info = reparse(upload_xlsx(XLSX)['id'])
wf = import_yxmd(YXMD)
NODES = {n['id']: n for n in wf['nodes']}
NODES['37']['config']['source'] = f"upload:{info['id']}"
CFG = {i: n['config'] for i, n in NODES.items()}

_cache: dict[tuple, tuple] = {}


def fetch(nid, anchor='output'):
    if (nid, anchor) not in _cache:
        r = _post_json('/api/run', {'workflow': wf, 'nodeId': nid,
                                    'anchor': anchor, 'limit': 40000})
        _cache[(nid, anchor)] = ([c['name'] for c in r['schema']], r['rows'])
    return _cache[(nid, anchor)]


# ------------------------------------------------------------ raw excel truth
from openpyxl import load_workbook                          # noqa: E402
wb = load_workbook(XLSX, read_only=True, data_only=True)
ws = wb['Performa']
it = ws.iter_rows(values_only=True)
HDR = [str(h).replace('\r\n', '\n') if h is not None else f'col{i}'
       for i, h in enumerate(next(it))]
RAW = [{HDR[i]: v for i, v in enumerate(r)} for r in it
       if any(v is not None and str(v).strip() for v in r)]
wb.close()
# Excel error cells read like Alteryx: the text ('#N/A') survives in a TEXT column,
# but in an otherwise numeric column an error is a missing value.
from verify_real_data import EXCEL_ERRORS  # noqa: E402
for _h in HDR:
    _col = [r.get(_h) for r in RAW]
    if not any(isinstance(v, str) and v not in EXCEL_ERRORS for v in _col):
        for r in RAW:
            if isinstance(r.get(_h), str) and r[_h] in EXCEL_ERRORS:
                r[_h] = None

# ------------------------------------------------- generic per-tool checkers


def check_identity(name, nid, upstream, anchor='output', keyed=False):
    ucols, urows = upstream
    cols, rows = fetch(nid, anchor)
    S.check(name, 'schema unchanged', set(cols) == set(ucols), True)
    diff_rows(name, rows, urows, cols=ucols,
              gkey=find_key(cols) if keyed else None,
              wkey=find_key(ucols) if keyed else None)


def check_snippet(name, nid, upstream, keyed=False, allow_none=False):
    """Report tool in the data plane: passthrough intact + its snippet field.

    The snippet field comes from the node config (outputField / attachField /
    'Layout'). It may ALREADY exist upstream — a join carries an earlier
    Layout through, and an attach-mode textbox targets an existing field — so
    the contract is presence + NULL content, not "one brand-new column".
    """
    ucols, urows = upstream
    cols, rows = fetch(nid)
    cfg = CFG[nid]
    field = (cfg.get('outputField') or cfg.get('attachField') or
             ('Layout' if NODES[nid]['toolId'].endswith('layout') else None))
    new = [c for c in cols if c not in ucols]
    dropped = [c for c in ucols if c not in cols]
    if allow_none:
        S.check(name, 'page furniture only (no record field)', new, [])
    else:
        S.check(name, f'snippet field {field!r} present', field in cols, True)
        nn = sum(1 for r in rows if r.get(field) is not None)
        S.check(name, 'snippet NULL in the data plane (renders at report time)', nn, 0)
    kept = [c for c in ucols if c in cols and c != field]
    diff_rows(f'{name} passthrough', rows, urows, cols=kept,
              gkey=find_key(cols) if keyed else None,
              wkey=find_key(ucols) if keyed else None)
    if dropped:
        print(f'    note {name}: drops {len(dropped)} field(s) (preserveFields off)')
    return (cols, rows)


def sim_arrange(cfg, upstream):
    ucols, urows = upstream
    keys = cfg.get('keys') or []
    desc = cfg.get('descHeader') or 'Description'
    sets = []
    for n in range(1, 21):
        f = cfg.get('fields' if n == 1 else f'fields{n}')
        h = cfg.get('header' if n == 1 else f'header{n}')
        if f is None:
            if n == 1:
                continue
            break
        if not any(f):
            continue
        sets.append((h, list(f)))          # blanks stay: positional NULL cells
    labels = cfg.get('labels') or []
    nrows = max(len(f) for _, f in sets)
    out = []
    for r in urows:
        for i in range(nrows):
            row = {k: r.get(k) for k in keys}
            row[desc] = (labels[i] if i < len(labels) else
                         next((f[i] for _, f in sets if i < len(f) and f[i]), ''))
            for h, f in sets:
                row[h] = r.get(f[i]) if i < len(f) and f[i] else None
            out.append(row)
    return [*keys, desc, *[h for h, _ in sets]], out


def check_joinmulti(name, nid, inputs):
    """Full outer join by per-input keys; engine column names DISCOVERED."""
    cfg = CFG[nid]
    kbi = cfg.get('keysByInput') or [cfg.get('keys')] * len(inputs)
    while len(kbi) < len(inputs):
        kbi.append(kbi[0])
    cols, rows = fetch(nid)
    keycol = kbi[0][0]
    maps = []
    for idx, (icols, irows) in enumerate(inputs):
        keys = kbi[idx]
        m = {}
        for r in irows:
            m.setdefault(tuple(key_of(r.get(k)) for k in keys), r)
        maps.append((icols, m, set(keys)))
    all_keys = set()
    for _, m, _k in maps:
        all_keys |= set(m)
    S.check(name, 'row count == union of per-input key sets', len(rows), len(all_keys))
    gm = {(key_of(r.get(keycol)),): r for r in rows}
    S.check(name, 'coalesced key set exact', set(gm) == all_keys, True)
    if set(gm) != all_keys:
        return (cols, rows)
    # resolve where each input column landed in the output schema
    # Bind each input column to its FRIENDLY output name by replaying the
    # engine's naming pass (first-come keeps the bare name, clashes get an
    # input-number suffix; any column named like a join key is folded away).
    # Naming is replayed; the JOIN VALUES are what is verified independently.
    global_keys = {k.lower() for ks in kbi[:len(inputs)] for k in ks}
    # SelectFields base-name renames (Input_#1_Layout -> SALES1), applied once per
    # base when the base maps to a single rename -- mirrors _joinmulti_select.
    _bases: dict = {}
    for _k, _v in (cfg.get('renames') or {}).items():
        _bases.setdefault(re.sub(r'^Input_#\d+_', '', _k), []).append(_v)
    base_ren = {b: vs[0] for b, vs in _bases.items() if len(vs) == 1}
    seen = set(global_keys)
    friendly = {}
    for i0, (icols, _m, _ks) in enumerate(maps):
        for c in icols:
            if c.lower() in global_keys:
                continue
            name = base_ren.pop(c, c)
            if name.lower() in seen:
                base, k2 = f'{c}_{i0 + 1}', 2
                name = base
                while name.lower() in seen:
                    name = f'{base}_{k2}'
                    k2 += 1
            seen.add(name.lower())
            friendly[(i0, c)] = name
    colset = set(cols)
    bad = checked = unresolved = 0
    samples = []
    for idx, (icols, m, keyset) in enumerate(maps, start=1):
        remap = {}
        for c in icols:
            if c.lower() in global_keys:
                continue                    # folded into the COALESCE'd key
            cand = friendly.get((idx - 1, c))
            if cand in colset:
                remap[c] = cand
            else:
                unresolved += 1
        for k, src in m.items():
            g = gm.get((k[0],)) or gm.get(k)
            for c, gc in remap.items():
                checked += 1
                if not same(g.get(gc), src.get(c)):
                    bad += 1
                    if len(samples) < 4:
                        samples.append(f'{gc}: engine={str(g.get(gc))[:40]!r} want={str(src.get(c))[:40]!r}')
        # keys absent from THIS input must leave its columns NULL
        for k in all_keys - set(m):
            g = gm.get((k[0],)) or gm.get(k)
            for gc in remap.values():
                checked += 1
                if g.get(gc) is not None:
                    bad += 1
    S.check(name, 'every input column located in the output schema', unresolved, 0)
    S.check(name, f'{checked:,} joined cells (matched values + outer NULLs)', bad, 0)
    for s_ in samples:
        print(f'    DIFF {name}: {s_}')
    return (cols, rows)


def check_unique(name, nid, upstream):
    ucols, urows = upstream
    cfg_keys = [k for k in (CFG[nid].get('keys') or []) if k in ucols]
    cols, rows = fetch(nid)
    wanted = {}
    for r in urows:
        wanted.setdefault(tuple(key_of(r.get(k)) for k in cfg_keys), r)
    S.check(name, 'one row per key tuple', len(rows), len(wanted))
    got_keys = {tuple(key_of(r.get(k)) for k in cfg_keys) for r in rows}
    S.check(name, 'exact key set', got_keys == set(wanted), True)
    return (cols, rows)


# ============================================================ the actual walk
c37 = fetch('37')
S.check('37 input', 'rows', len(c37[1]), len(RAW))
S.check('37 input', 'columns', len(c37[0]), 100)
diff_rows('37 input', [{HDR[i]: r[c] for i, c in enumerate(c37[0])} for r in c37[1]],
          RAW, cols=HDR)

check_identity('40 autofield', '40', c37)
check_identity('176 select (identity here)', '176', c37)
c137 = fetch('137')

truth = load_truth()
bad = chk = 0
for vr in c137[1]:
    exp = truth.get(key_of(vr.get('Cust ID')))
    for col, want in exp.items():
        chk += 1
        if not same(vr.get(col), want):
            bad += 1
S.check('137 formula', f'{chk:,} computed cells (45 expressions x 2,988 dealers)', bad, 0)
check_identity('77 select (identity here)', '77', c137)

# 224 filter ------------------------------------------------------------------
def p224(r):
    v = r.get('Combo')
    return v is not None and str(v) != 'Not Yet Subscribed'
wtrue = [r for r in c137[1] if p224(r)]
wfalse = [r for r in c137[1] if not p224(r)]
t224 = fetch('224', 'true')
f224 = fetch('224', 'false')
diff_rows('224 filter TRUE', t224[1], wtrue)
diff_rows('224 filter FALSE', f224[1], wfalse)
S.check('224 filter', 'partition law', len(t224[1]) + len(f224[1]), len(c137[1]))

# header snippet chain ----------------------------------------------------------
g = t224
for nid, nm in [('136', 'H1'), ('109', 'H2'), ('138', 'H3'), ('140', 'SALES HEADER')]:
    g = check_snippet(f'{nid} textbox [{nm}]', nid, g)
c110 = check_snippet('110 layout', '110', g)

# arrange + grouped tables ------------------------------------------------------
acols, arows = sim_arrange(CFG['139'], c137)
c139 = fetch('139')
diff_rows('139 arrange', c139[1], arows, cols=acols)
c76 = fetch('76')
k139 = {key_of(r.get('Cust ID')) for r in c139[1]}
S.check('76 table (grouped)', 'one record per dealer', len(c76[1]), len(k139))
S.check('76 table (grouped)', 'exact group key set',
        {key_of(r.get('Cust ID')) for r in c76[1]} == k139, True)
S.check('76 table (grouped)', 'snippet NULL in data plane',
        sum(1 for r in c76[1] if r.get('Table') is not None), 0)

a2cols, a2rows = sim_arrange(CFG['142'], c137)
c142 = fetch('142')
diff_rows('142 arrange (positional blanks -> NULL)', c142[1], a2rows, cols=a2cols)
c143 = fetch('143')
k142 = {key_of(r.get('Cust ID')) for r in c142[1]}
S.check('143 table (grouped)', 'one record per dealer', len(c143[1]), len(k142))
S.check('143 table (grouped)', 'exact group key set',
        {key_of(r.get('Cust ID')) for r in c143[1]} == k142, True)

c141 = check_snippet('141 textbox', '141', c137)

# join chains --------------------------------------------------------------------
c155 = check_joinmulti('155 joinmulti', '155', [c76, c110])
c156 = check_unique('156 unique', '156', c155)
c98 = check_snippet('98 layout', '98', c156, keyed=True)

c158 = check_joinmulti('158 joinmulti', '158', [c143, c141])
c157 = check_unique('157 unique', '157', c158)
c160 = check_snippet('160 layout', '160', c157, keyed=True)

c161 = check_joinmulti('161 joinmulti', '161', [c98, c160])
c162 = check_unique('162 unique', '162', c161)

c163 = fetch('163')
# The importer strips the author's OneDrive folder from path literals (reports are
# browser downloads / attachments, delivered by file name), so the prefix is empty.
PRE = ""
fn_col = next(c for c in c162[0] if c.endswith('FileName'))
kc163 = find_key(c163[0])
w163 = {key_of(r.get(find_key(c162[0]))): r for r in c162[1]}
bad = 0
for gr in c163[1]:
    wr = w163.get(key_of(gr.get(kc163)))
    fn = wr.get(fn_col) if wr else None
    want_at = (PRE + str(fn) + '.pdf') if fn is not None else None
    if not same(gr.get('Output Path'), PRE + 'Out.pdf') or \
       not same(gr.get('Attachment'), want_at):
        bad += 1
S.check('163 formula', 'Output Path constant + Attachment concat on every row', bad, 0)
c164 = check_snippet('164 layout', '164', c163, keyed=True)
c104 = check_snippet('104 headerfooter', '104', c164, keyed=True, allow_none=True)
c169 = check_snippet('169 layout', '169', c104, keyed=True)

# 183 select renames the report body ---------------------------------------------
c183 = fetch('183')
S.check('183 select', 'renames Layout -> Top',
        'Top' in c183[0] and 'Layout' not in c183[0], True)
ren = [c for c in c169[0] if c != 'Layout']
w183 = [{**{c: r.get(c) for c in ren}, 'Top': r.get('Layout')} for r in c169[1]]
diff_rows('183 select', c183[1], w183, cols=[*ren, 'Top'],
          gkey=find_key(c183[0]), wkey=find_key(c169[0]))
c182 = check_snippet('182 textbox', '182', c183, keyed=True)

# 190/267 textboxes + 184 inner join + 191 unique + 185 layout --------------------
c190 = check_snippet('190 textbox', '190', c137)
c267 = check_snippet('267 textbox', '267', c137)
lmap = {key_of(r.get('Cust ID')): r for r in c267[1]}
rmap = {key_of(r.get('Cust ID')): r for r in c190[1]}
inner = set(lmap) & set(rmap)
c184 = fetch('184', 'join')
S.check('184 join (inner)', 'row count == matching keys', len(c184[1]), len(inner))
gm184 = {key_of(r.get('Cust ID')): r for r in c184[1]}
right_ren = {}
for c in c190[0]:
    for cand in ([c] if c not in c267[0] else []) + [f'Right_{c}', f'{c}_2', c]:
        if cand in c184[0]:
            right_ren[c] = cand
            break
bad = chk = 0
for k in inner:
    gr = gm184.get(k)
    if gr is None:
        bad += 1
        continue
    for c in c267[0]:
        chk += 1
        if not same(gr.get(c), lmap[k].get(c)):
            bad += 1
    for c, gc in right_ren.items():
        chk += 1
        if not same(gr.get(gc), rmap[k].get(c)):
            bad += 1
S.check('184 join (inner)', f'{chk:,} joined cells left+right', bad, 0)
c191 = check_unique('191 unique', '191', c184)
c185 = check_snippet('185 layout', '185', c191, keyed=True)

c187 = check_joinmulti('187 joinmulti', '187', [c182, c185])
c188 = check_unique('188 unique', '188', c187)
c189 = check_snippet('189 layout', '189', c188, keyed=True)

# gate + render -------------------------------------------------------------------
c165 = fetch('165', 'one')
check_identity('165 blockuntildone [one]', '165', c189, anchor='one', keyed=True)
pcol = CFG['167']['column']
w167t = [r for r in c165[1] if r.get(pcol) is not None and r.get(pcol) != '']
w167f = [r for r in c165[1] if not (r.get(pcol) is not None and r.get(pcol) != '')]
t167 = fetch('167', 'true')
f167 = fetch('167', 'false')
diff_rows('167 filter TRUE (send gate)', t167[1], w167t, cols=c165[0],
          gkey=find_key(t167[0]), wkey=find_key(c165[0]))
diff_rows('167 filter FALSE', f167[1], w167f, cols=c165[0],
          gkey=find_key(f167[0]), wkey=find_key(c165[0]))
S.check('167 filter', 'partition law', len(t167[1]) + len(f167[1]), len(c165[1]))
check_identity('168 render (data plane)', '168', t167, keyed=True)

# empty branch ---------------------------------------------------------------------
t254 = fetch('254', 'true')
S.check('254 filter', "[Type]='Main' AND [Type]='Sub' -> 0 rows", len(t254[1]), 0)
f254 = fetch('254', 'false')
diff_rows('254 filter FALSE (everything)', f254[1], c137[1])
for nid, nm in [('252', 'select'), ('253', 'summarize'), ('251', 'arrange'),
                ('250', 'sort'), ('249', 'table')]:
    S.check(f'{nid} {nm}', 'empty branch stays empty', len(fetch(nid)[1]), 0)

# browses: identity with their input -------------------------------------------------
for bid, up, keyed in [('145', c98, True), ('225', c110, False), ('227', c160, True),
                       ('235', c164, True), ('236', c169, True), ('237', c182, True),
                       ('260', c189, True), ('261', c187, True), ('262', c188, True)]:
    check_identity(f'{bid} browse', bid, up, keyed=keyed)

# disabled tools ---------------------------------------------------------------------
for did in ['166', '268', '206', '210', '216']:
    try:
        _post_json('/api/run', {'workflow': wf, 'nodeId': did,
                                'anchor': 'output', 'limit': 5})
        S.check(f'{did} disabled', 'engine refuses to compile', 'ran', 'refused')
    except Exception as e:
        S.check(f'{did} disabled', 'engine refuses to compile',
                'switched off' in str(e) or 'disabled' in str(e), True)

print(f'\n  total wall time: {time.perf_counter() - T0:.1f}s  '
      f'({len(_cache)} node/anchor runs)')
sys.exit(1 if S.summary() else 0)
