"""EVERY enabled tool of the Degrowth and email workflows, node by node.

Their real data files ('Dgrowth Data(Jun) 26.xlsx', 'email Sent.xlsx') are not
in the repository, so a SEED dataset exercising every branch (both filter
outcomes, NULL keys, the boundary Growth% = -0.1, blank/NULL emails, a
droppable 'Cust ID' column) drives the same chain-of-custody verification the
Performa suite runs on real data: every node's engine output is diffed against
an independent Python recomputation of its own inputs.

Formula 250's eleven expressions ARE verified exactly (TitleCase, DateTime*,
Tostring(Round…)) via the same reimplementations proven against the real
Performa workbook. Email addresses in the seed use the reserved .invalid TLD
and the Email tools are only ever COMPILED (/api/run) — the send endpoint is
never called.
"""
from __future__ import annotations

import math
import os
import re
import sys
import time
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Suite, _post_json, upload_csv               # noqa: E402
from verify_real_data import (REPO, import_yxmd, title_case, alt_round,
                              tostring, num, key_of)            # noqa: E402

S = Suite('EVERY TOOL — Degrowth + email workflows on seed data')

DEG = os.path.join(REPO, 'smple_workflow', 'Apr26- Degrowth Intimation.yxmd')
EML = os.path.join(REPO, 'smple_workflow', 'New Workflow1 email.yxmd')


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


def diff_rows(name, got, want, cols=None, gkey=None, wkey=None):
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
                    samples.append(f'{c!r}: engine={str(g.get(c))[:40]!r} want={str(w.get(c))[:40]!r}')
    S.check(name, f'{checked:,} cells vs independent recomputation', bad, 0)
    for s_ in samples:
        print(f'    DIFF {name}: {s_}')


def find_key(cols, prefer='Customer Id'):
    for c in cols:
        if c == prefer or c.endswith(prefer):
            return c
    return cols[0]


class Wf:
    def __init__(self, path, input_node, dsid):
        self.wf = import_yxmd(path)
        self.nodes = {n['id']: n for n in self.wf['nodes']}
        self.nodes[input_node]['config']['source'] = dsid
        self.cfg = {i: n['config'] for i, n in self.nodes.items()}
        self._cache = {}

    def fetch(self, nid, anchor='output'):
        if (nid, anchor) not in self._cache:
            r = _post_json('/api/run', {'workflow': self.wf, 'nodeId': nid,
                                        'anchor': anchor, 'limit': 40000})
            self._cache[(nid, anchor)] = ([c['name'] for c in r['schema']], r['rows'])
        return self._cache[(nid, anchor)]

    def check_identity(self, name, nid, upstream, anchor='output', keyed=False):
        ucols, urows = upstream
        cols, rows = self.fetch(nid, anchor)
        S.check(name, 'schema unchanged', set(cols) == set(ucols), True)
        diff_rows(name, rows, urows, cols=ucols,
                  gkey=find_key(cols) if keyed else None,
                  wkey=find_key(ucols) if keyed else None)

    def check_snippet(self, name, nid, upstream, keyed=False, allow_none=False):
        ucols, urows = upstream
        cols, rows = self.fetch(nid)
        cfg = self.cfg[nid]
        field = (cfg.get('outputField') or cfg.get('attachField') or
                 ('Layout' if self.nodes[nid]['toolId'].endswith('layout') else None))
        if allow_none:
            S.check(name, 'page furniture only (no record field)',
                    [c for c in cols if c not in ucols], [])
        else:
            S.check(name, f'snippet field {field!r} present', field in cols, True)
            S.check(name, 'snippet NULL in the data plane',
                    sum(1 for r in rows if r.get(field) is not None), 0)
        kept = [c for c in ucols if c in cols and c != field]
        diff_rows(f'{name} passthrough', rows, urows, cols=kept,
                  gkey=find_key(cols) if keyed else None,
                  wkey=find_key(ucols) if keyed else None)
        return (cols, rows)

    def check_joinmulti(self, name, nid, inputs):
        cfg = self.cfg[nid]
        kbi = list(cfg.get('keysByInput') or [cfg.get('keys')])
        while len(kbi) < len(inputs):
            kbi.append(kbi[0])
        cols, rows = self.fetch(nid)
        keycol = kbi[0][0]
        maps = []
        for idx, (icols, irows) in enumerate(inputs):
            m = {}
            for r in irows:
                m.setdefault(tuple(key_of(r.get(k)) for k in kbi[idx]), r)
            maps.append((icols, m))
        all_keys = set()
        for _, m in maps:
            all_keys |= set(m)
        S.check(name, 'row count == union of per-input key sets', len(rows), len(all_keys))
        gm = {(key_of(r.get(keycol)),): r for r in rows}
        S.check(name, 'coalesced key set exact',
                {k[:1] for k in gm} == {k[:1] for k in all_keys}, True)
        # replay the engine's friendly-name pass to bind columns, then verify VALUES
        global_keys = {k.lower() for ks in kbi[:len(inputs)] for k in ks}
        # SelectFields base-name renames (Input_#1_Layout -> SALES1), applied once
        # per base when the base maps to a single rename -- mirrors _joinmulti_select.
        _bases: dict = {}
        for _k, _v in (cfg.get('renames') or {}).items():
            _bases.setdefault(re.sub(r'^Input_#\d+_', '', _k), []).append(_v)
        base_ren = {b: vs[0] for b, vs in _bases.items() if len(vs) == 1}
        seen = set(global_keys)
        friendly = {}
        for i0, (icols, _m) in enumerate(maps):
            for c in icols:
                if c.lower() in global_keys:
                    continue
                nm = base_ren.pop(c, c)
                if nm.lower() in seen:
                    base, k2 = f'{c}_{i0 + 1}', 2
                    nm = base
                    while nm.lower() in seen:
                        nm = f'{base}_{k2}'
                        k2 += 1
                seen.add(nm.lower())
                friendly[(i0, c)] = nm
        colset = set(cols)
        bad = checked = unresolved = 0
        samples = []
        for idx, (icols, m) in enumerate(maps, start=1):
            remap = {}
            for c in icols:
                if c.lower() in global_keys:
                    continue
                cand = friendly.get((idx - 1, c))
                if cand in colset:
                    remap[c] = cand
                else:
                    unresolved += 1
            for k, src in m.items():
                g = gm.get(k[:1])
                for c, gc in remap.items():
                    checked += 1
                    if not same(g.get(gc), src.get(c)):
                        bad += 1
                        if len(samples) < 4:
                            samples.append(f'{gc!r}: engine={str(g.get(gc))[:40]!r} want={str(src.get(c))[:40]!r}')
            for k in all_keys - set(m):
                g = gm.get(k[:1])
                for gc in remap.values():
                    checked += 1
                    if g.get(gc) is not None:
                        bad += 1
        S.check(name, 'every input column located in the output schema', unresolved, 0)
        S.check(name, f'{checked:,} joined cells (matched values + outer NULLs)', bad, 0)
        for s_ in samples:
            print(f'    DIFF {name}: {s_}')
        return (cols, rows)

    def check_unique(self, name, nid, upstream):
        ucols, urows = upstream
        keys = [k for k in (self.cfg[nid].get('keys') or []) if k in ucols]
        cols, rows = self.fetch(nid)
        wanted = {}
        for r in urows:
            wanted.setdefault(tuple(key_of(r.get(k)) for k in keys), r)
        S.check(name, 'one row per key tuple', len(rows), len(wanted))
        S.check(name, 'exact key set',
                {tuple(key_of(r.get(k)) for k in keys) for r in rows} == set(wanted), True)
        return (cols, rows)


# =========================================================== DEGROWTH ========
CUST = list(range(101, 113))
SUBS = ['Subscribed', 'Not yet subscribed'] * 6
CHAN = ['MBO', 'MBO', 'EBO'] * 4
TYPE = ['Main', 'Sub'] * 6
GROW = [-0.35, -0.22, -0.5, -0.1, -0.05, 0.2, -0.9, -0.11, 0.0, -0.3, -0.15, -0.101]
TO = [f'dealer{i}@example.invalid' if i % 4 else '' for i in range(12)]
PROPER = ['ram FURNISHINGS', 'shree decor', 'ALPHA fabrics', 'beta Home', 'gamma d\u00e9cor',
          'delta traders', 'epsilon LLP', 'zeta mart', 'eta house', 'theta & co',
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
DSID = upload_csv('degrowth_seed.csv', '\n'.join(rows_csv))
W = Wf(DEG, '37', DSID)
T0 = time.perf_counter()

c37 = W.fetch('37')
S.check('37 input', 'rows', len(c37[1]), 12)
W.check_identity('40 autofield', '40', c37)

c176 = W.fetch('176')
S.check('176 select', "drops the deselected 'Cust ID'", 'Cust ID' in c176[0], False)
S.check('176 select', 'keeps everything else',
        [c for c in c37[0] if c != 'Cust ID' and c not in c176[0]], [])
diff_rows('176 select', c176[1], c37[1], cols=[c for c in c37[0] if c != 'Cust ID'])

# 250 formula: exact recomputation of all 11 expressions -------------------------
c250 = W.fetch('250')
bad = 0
for gr, sr in zip(c250[1], c176[1]):
    till = str(sr.get('Till Date'))[:10]
    d = datetime.strptime(till, '%Y-%m-%d')
    want = {
        'Placeholder': title_case(sr.get('Proper')),
        'City_Proper': title_case(sr.get('City')),
        'Start Month': 'April',
        'Last Month': f'{d.day:02d}, {d.strftime("%B")}, {d.year}',
        'Growth%': tostring(alt_round(num(sr.get('Growth %')) * 100, 1), 0, 1) + '%',
        'Fabric LY': tostring(alt_round(num(sr.get('2025-26(fabric)')), 1), 0, 1),
        'Fabric TY': tostring(alt_round(num(sr.get('2025-26(fabric)')), 1), 0, 1),
        'FabriCare LY': tostring(alt_round(num(sr.get('2025-26(fabricare)')), 1), 0, 1),
        'FabriCare TY': tostring(alt_round(num(sr.get('2025-26(fabricare)')), 1), 0, 1),
        'Combined LY': tostring(alt_round(num(sr.get('2025+26(Fabric+ Fabricare)2')), 1), 0, 1),
        'Combined TY': tostring(alt_round(num(sr.get('2026+27(Fabric+ Fabricare)')), 1), 0, 1),
    }
    for col, w in want.items():
        if not same(gr.get(col), w):
            bad += 1
            if bad <= 4:
                print(f'    DIFF 250 {col!r}: engine={gr.get(col)!r} want={w!r}')
S.check('250 formula', '11 expressions x 12 rows recomputed exactly', bad, 0)
# passthrough columns untouched
diff_rows('250 formula passthrough', c250[1], c176[1],
          cols=[c for c in c176[0] if c not in
                ('Placeholder', 'City_Proper', 'Start Month', 'Last Month', 'Growth%',
                 'Fabric LY', 'Fabric TY', 'FabriCare LY', 'FabriCare TY',
                 'Combined LY', 'Combined TY')])

# 263 / 270 expression filters ----------------------------------------------------
def pdeg(r):
    return (str(r.get('Subscription')) != 'Not yet subscribed'
            and str(r.get('ChannelNew')) == 'MBO'
            and num(r.get('Growth %')) is not None and num(r.get('Growth %')) < -0.1
            and str(r.get('Type')) == 'Main')
wt = [r for r in c250[1] if pdeg(r)]
wf_ = [r for r in c250[1] if not pdeg(r)]
S.check('263 filter', 'seed exercises both branches', len(wt) > 0 and len(wf_) > 0, True)
for fid in ('263', '270'):
    tt = W.fetch(fid, 'true')
    ff = W.fetch(fid, 'false')
    diff_rows(f'{fid} filter TRUE', tt[1], wt)
    diff_rows(f'{fid} filter FALSE', ff[1], wf_)
    S.check(f'{fid} filter', 'partition law', len(tt[1]) + len(ff[1]), len(c250[1]))
t263 = W.fetch('263', 'true')
t270 = W.fetch('270', 'true')

# report body chain ----------------------------------------------------------------
c136 = W.check_snippet('136 textbox [H1]', '136', t270)
c109 = W.check_snippet('109 textbox [H2]', '109', c136)
c138 = W.check_snippet('138 textbox [H3]', '138', c109)
c110 = W.check_snippet('110 layout', '110', c138)

c141 = W.check_snippet('141 textbox', '141', t263)
c267 = W.check_snippet('267 textbox', '267', t263)

# 252 arrange + 265 table ------------------------------------------------------------
cfg252 = W.cfg['252']
c252 = W.fetch('252')
S.check('252 arrange', 'rows = input x 3 labels', len(c252[1]), len(t263[1]) * 3)
want252 = []
for r in t263[1]:
    for i, lab in enumerate(cfg252['labels']):
        want252.append({'Customer Id': r.get('Customer Id'),
                        cfg252['descHeader']: lab,
                        cfg252['header']: r.get(cfg252['fields'][i])})
diff_rows('252 arrange', c252[1], want252,
          cols=['Customer Id', cfg252['descHeader'], cfg252['header']])
c265 = W.fetch('265')
gf = W.cfg['265'].get('groupFields') or ['Customer Id']
k252 = {key_of(r.get('Customer Id')) for r in c252[1]}
S.check('265 table (grouped)', 'one record per customer', len(c265[1]), len(k252))

# join web ---------------------------------------------------------------------------
c155 = W.check_joinmulti('155 joinmulti (single input = identity, key-sorted)',
                         '155', [c110])
c156 = W.check_unique('156 unique', '156', c155)
c98 = W.check_snippet('98 layout', '98', c156, keyed=True)
c158 = W.check_joinmulti('158 joinmulti (3 inputs)', '158', [c141, c265, c267])
c157 = W.check_unique('157 unique', '157', c158)
c160 = W.check_snippet('160 layout', '160', c157, keyed=True)
c161 = W.check_joinmulti('161 joinmulti', '161', [c98, c160])
c162 = W.check_unique('162 unique', '162', c161)

# 163 formula ------------------------------------------------------------------------
c163 = W.fetch('163')
PRE = ("C:\\Users\\chandrakant.kamble\\OneDrive - D'DECOR HOME FABRICS PVT LTD"
       "\\HI Salesroom\\zInitiatives\\Engagement\\Workflows\\2025-2026"
       "\\30th June.26-Dgrowth Intimation\\Output\\")
kc = find_key(c163[0])
w162 = {key_of(r.get(find_key(c162[0]))): r for r in c162[1]}
pcol = next(c for c in c162[0] if c.endswith('Proper') and 'City' not in c)
bad = 0
for gr in c163[1]:
    wr = w162.get(key_of(gr.get(kc)))
    prop = wr.get(pcol) if wr else None
    if not same(gr.get('Output Path'), PRE + 'Out.pdf') or \
       not same(gr.get('Attachment'),
                (PRE + str(prop) + '.pdf') if prop is not None else None):
        bad += 1
S.check('163 formula', 'Output Path constant + Attachment = prefix+[Proper]+.pdf', bad, 0)

c164 = W.check_snippet('164 layout', '164', c163, keyed=True)
c104 = W.check_snippet('104 headerfooter', '104', c164, keyed=True, allow_none=True)
c169 = W.check_snippet('169 layout', '169', c104, keyed=True)

c183 = W.fetch('183')
S.check('183 select', 'renames Layout -> Top',
        'Top' in c183[0] and 'Layout' not in c183[0], True)
c182 = W.check_snippet('182 textbox (attach)', '182', c183, keyed=True)

c190 = W.check_snippet('190 textbox', '190', c162, keyed=True)
c268 = W.check_snippet('268 textbox', '268', c162, keyed=True)
lmap = {key_of(r.get(find_key(c268[0]))): r for r in c268[1]}
rmap = {key_of(r.get(find_key(c190[0]))): r for r in c190[1]}
inner = set(lmap) & set(rmap)
c184 = W.fetch('184', 'join')
S.check('184 join (inner)', 'row count == matching keys', len(c184[1]), len(inner))
c191 = W.check_unique('191 unique', '191', c184)
c185 = W.check_snippet('185 layout', '185', c191, keyed=True)
c187 = W.check_joinmulti('187 joinmulti', '187', [c182, c185])
c188 = W.check_unique('188 unique', '188', c187)
c189 = W.check_snippet('189 layout', '189', c188, keyed=True)

c165 = W.fetch('165', 'one')
W.check_identity('165 blockuntildone [one]', '165', c189, anchor='one', keyed=True)
c165c = W.fetch('165', 'three')

tocol = W.cfg['166']['column']
w166t = [r for r in c165c[1] if r.get(tocol) not in (None, '')]
t166 = W.fetch('166', 'true')
S.check('166 filter (email gate)', 'TRUE = rows with a To address',
        len(t166[1]), len(w166t))
ccol = W.cfg['167']['column']
w167t = [r for r in c165[1] if r.get(ccol) not in (None, '')]
t167 = W.fetch('167', 'true')
S.check('167 filter', 'TRUE = rows with a Customer Id', len(t167[1]), len(w167t))
W.check_identity('168 render (data plane)', '168', t167, keyed=True)
W.check_identity('271 emailsend (data plane passthrough — compile only, never sent)',
                 '271', t166, keyed=True)

for bid, up in [('145', c98), ('225', c110), ('227', c160), ('235', c164),
                ('236', c169), ('237', c182)]:
    W.check_identity(f'{bid} browse', bid, up, keyed=True)

# ============================================================== EMAIL ========
erows = ['To,Subject,File Path']
for i in range(8):
    to = f'partner{i}@example.invalid' if i % 3 else ''
    erows.append(f'{to},Update {i},letter_{i}.pdf')
EDS = upload_csv('email_seed.csv', '\n'.join(erows))
E = Wf(EML, '1', EDS)

e1 = E.fetch('1')
S.check('email 1 input', 'rows', len(e1[1]), 8)
e2 = E.fetch('2')
EPRE = ("C:\\Users\\chandrakant.kamble\\OneDrive - D'DECOR HOME FABRICS PVT LTD"
        "\\Chanrkant\\Growth Scheme 2026\\29th Mar.26 Scheme Update"
        "\\Final Letters Till 29 Mar\\\\")
bad = 0
for gr, sr in zip(e2[1], e1[1]):
    fp = sr.get('File Path')
    if not same(gr.get('Output Path'), (EPRE + str(fp)) if fp is not None else None):
        bad += 1
S.check('email 2 formula', 'Output Path = prefix + [File Path] on every row', bad, 0)
diff_rows('email 2 passthrough', e2[1], e1[1], cols=e1[0])
e9 = E.check_snippet('email 9 textbox [Text]', '9', e2)
w7t = [r for r in e9[1] if r.get('To') not in (None, '')]
w7f = [r for r in e9[1] if r.get('To') in (None, '')]
t7 = E.fetch('7', 'true')
f7 = E.fetch('7', 'false')
diff_rows('email 7 filter TRUE', t7[1], w7t, cols=e9[0])
diff_rows('email 7 filter FALSE', f7[1], w7f, cols=e9[0])
S.check('email 7 filter', 'partition law', len(t7[1]) + len(f7[1]), len(e9[1]))
E.check_identity('email 5 emailsend (data plane passthrough — compile only, never sent)',
                 '5', t7)

print(f'\n  total wall time: {time.perf_counter() - T0:.1f}s')
sys.exit(1 if S.summary() else 0)
