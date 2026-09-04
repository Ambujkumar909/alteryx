"""Render emits one letter PER RECORD; the group field only chooses the FILE.

Alteryx's Render tool writes its DataField snippet once per incoming record and
uses GroupField solely to split the output into files. A file holding six dealers
therefore holds six complete letters. Velocity used to compose the whole group as
ONE document, which produced a single merged letter: one header (the first
dealer only), every table stacked under its raw group key, one footer.

  import      DataField / Separator arrive as perRecord / recordSeparator
  key         the record key is the FINEST table group key on the stream, not
              whichever name happens to appear first (a parent code merged six
              dealers into one letter)
  structure   N records -> N letters, each with its own header, name and tables
  order       letters follow record-key order, as Designer's keyed joins do
  isolation   a letter carries only its own record's rows
  no leakage  the group key never appears as a table heading
  single      a one-record group is unchanged (the common case)
  off         a Render without a DataField still renders one document per group
"""
from __future__ import annotations

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import Suite, WF, _post_json                       # noqa: E402
from app import yxmd                                            # noqa: E402

S = Suite('Render — one letter per record (Alteryx DataField)')

# ------------------------------------------------------------------ import ---
T = 'import'
_x = yxmd.convert(
    b'<AlteryxDocument><Nodes><Node ToolID="9">'
    b'<GuiSettings Plugin="AlteryxBasePluginsGui.PortfolioComposerRender.PortfolioComposerRender"/>'
    b'<Properties><Configuration>'
    b'<OutputFile>C:\\out\\Out.pdf</OutputFile><GroupField>Input_#2_FileName</GroupField>'
    b'<DataField>Layout</DataField><Separator>Continuous</Separator>'
    b'</Configuration></Properties></Node></Nodes></AlteryxDocument>')['nodes'][0]['config']
S.check(T, 'DataField -> per-record rendering', _x.get('perRecord'), True)
S.check(T, 'DataField name kept', _x.get('dataField'), 'Layout')
S.check(T, 'Separator Continuous -> page break between letters', _x.get('recordSeparator'), 'page')
S.check(T, 'GroupField still chooses the file', _x.get('groupBy'), 'Input_#2_FileName')
_nodf = yxmd.convert(
    b'<AlteryxDocument><Nodes><Node ToolID="9">'
    b'<GuiSettings Plugin="AlteryxBasePluginsGui.PortfolioComposerRender.PortfolioComposerRender"/>'
    b'<Properties><Configuration><GroupField>G</GroupField></Configuration></Properties>'
    b'</Node></Nodes></AlteryxDocument>')['nodes'][0]['config']
S.check(T, 'no DataField -> one document per group (unchanged)', _nodf.get('perRecord'), None)

# ----------------------------------------------------------------- fixture ---
# Two files: one holds three dealers, the other holds one. Each dealer has its
# own category rows, so a merged letter is obvious in the output.
CSV = ['File,Cust,Dealer,Parent,Category,Amount']
DEALERS = [('F-A', '101350', 'Alpha Decor', 'P1'), ('F-A', '107166', 'Beta Furnishings', 'P1'),
           ('F-A', '124576', 'Gamma Interiors', 'P1'), ('F-B', '130016', 'Delta Drapes', 'P2')]
for f, cid, name, parent in DEALERS:
    for cat, amt in (('Fabric', int(cid) // 10), ('Wallpaper', int(cid) // 100)):
        CSV.append(f'{f},{cid},{name},{parent},{cat},{amt}')


def build(group_by='File', per_record=True, table_group='Cust'):
    """input -> Report Text (name) + Table (per Cust) -> Layout -> Render."""
    w = WF()
    src = w.src(_DSID)
    txt = w.node('velocity.textbox', {'outputField': 'H1', 'text': '[Dealer] letter'})
    w.edge(src, txt)
    tbl = w.node('velocity.table', {'outputField': 'Table', 'groupBy': table_group,
                                    'columns': [{'field': 'Category'}, {'field': 'Amount'}]})
    w.edge(src, tbl)
    lay = w.node('velocity.layout', {'outputField': 'Layout',
                                     'cells': [{'field': 'H1'}, {'field': 'Table'}]})
    w.edge(txt, lay)
    w.edge(tbl, lay)
    cfg = {'groupBy': group_by, 'title': 'T'}
    if per_record:
        cfg.update(dataField='Layout', perRecord=True, recordSeparator='page')
    rnd = w.node('velocity.render', cfg)
    w.edge(lay, rnd)
    return w.json(), rnd


def render(wf, nid, fmt='json'):
    return _post_json('/api/render', {'workflow': wf, 'nodeId': nid, 'title': 'T', 'format': fmt})


def letters(html):
    """The per-record sections of one document."""
    return [p for p in html.split('<div class="v-pagebreak"></div>') if p.strip()]


import io                                                        # noqa: E402
import json                                                      # noqa: E402
import urllib.request                                            # noqa: E402
import uuid                                                      # noqa: E402
from harness import API, auth_headers                            # noqa: E402


def _upload(name, text):
    b = '----v' + uuid.uuid4().hex
    body = io.BytesIO()
    body.write(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
               f'Content-Type: application/octet-stream\r\n\r\n'.encode())
    body.write(text.encode())
    body.write(f'\r\n--{b}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/datasets', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={b}',
                                          **auth_headers()})
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read())['id']


_DSID = _upload('per_record.csv', '\n'.join(CSV))

# --------------------------------------------------------------- structure ---
T = 'structure'
wf, rid = build()
res = render(wf, rid)
docs = {d['group']: d['html'] for d in res['documents']}
S.check(T, 'one FILE per group value', sorted(docs), ['F-A', 'F-B'])
S.check(T, 'group count reported', res['groupCount'], 2)
la = letters(docs['F-A'])
S.check(T, 'a three-dealer file holds THREE letters', len(la), 3)
S.check(T, 'a one-dealer file holds ONE letter', len(letters(docs['F-B'])), 1)

T = 'per letter'
names = [re.findall(r'([A-Z]\w+ \w+) letter', p) for p in la]
S.check(T, 'each letter names its OWN dealer', [n[0] for n in names if n],
        ['Alpha Decor', 'Beta Furnishings', 'Gamma Interiors'])
S.check(T, 'each letter has exactly one table', [p.count('<table class="v-tbl"') for p in la], [1, 1, 1])
S.check(T, 'no letter shows another dealer',
        [any(o in p for o in ('Beta Furnishings', 'Gamma Interiors')) for p in la[:1]], [False])

T = 'isolation'
# Alpha's rows are 10135 / 1013; Beta's 10716 / 1071 — never mixed.
S.check(T, "first letter carries only its own figures",
        ('10135' in la[0] and '10716' not in la[0] and '12457' not in la[0]), True)
S.check(T, "second letter carries only its own figures",
        ('10716' in la[1] and '10135' not in la[1]), True)

T = 'no key leakage'
S.check(T, 'the raw group key is not printed as a table heading',
        any('<h4 class="v-grp">' in p for p in la), False)
S.check(T, 'nor does a customer id leak into the text',
        any(re.search(r'>\s*1\d{5}(\.0)?\s*<', p) for p in la), False)

T = 'order'
S.check(T, 'letters follow record-key order',
        [n[0] for n in names if n], ['Alpha Decor', 'Beta Furnishings', 'Gamma Interiors'])

# ------------------------------------------------------------ record key ----
T = 'record key'
# Parent is coarser (one value for all three dealers): choosing it would merge
# them back into a single letter. The finest key must win.
wf2, rid2 = build(table_group='Cust')
wf2['nodes'].append({'id': 'tp', 'toolId': 'velocity.table', 'x': 0, 'y': 0,
                     'config': {'outputField': 'ParentTable', 'groupBy': 'Parent',
                                'columns': [{'field': 'Amount'}]}})
wf2['edges'].append({'id': 'ep', 'source': wf2['nodes'][0]['id'], 'target': 'tp',
                     'sourceAnchor': 'output', 'targetAnchor': 'input'})
res2 = render(wf2, rid2)
d2 = {d['group']: d['html'] for d in res2['documents']}
S.check(T, 'a coarser parent key does not merge the letters', len(letters(d2['F-A'])), 3)

# ------------------------------------------------------------------- off ----
T = 'per-record off'
wf3, rid3 = build(per_record=False)
res3 = render(wf3, rid3)
d3 = {d['group']: d['html'] for d in res3['documents']}
S.check(T, 'without a DataField a group is still ONE document', len(letters(d3['F-A'])), 1)
S.check(T, 'and that document still carries every dealer table',
        d3['F-A'].count('<table class="v-tbl"'), 3)

# ----------------------------------------------------------------- preview ---
T = 'preview'
resp = _post_json('/api/render', {'workflow': wf, 'nodeId': rid, 'title': 'T',
                                  'format': 'json', 'limitDocs': 1})
S.check(T, 'preview builds ONE file', len(resp['documents']), 1)
S.check(T, 'but reports the true file count', resp['groupCount'], 2)
S.check(T, 'and that file still holds all its letters', len(letters(resp['documents'][0]['html'])), 3)

S.summary()
