"""Dynamic Input — read MANY files as one stream, and the macro that becomes one.

A .yxmd stores only a macro's NAME, so a macro the user cannot supply is
untranslatable. Velocity kept every such tool as a pass-through placeholder,
which is right for a macro that transforms records but wrong for the commonest
kind: a batch macro driven by a Directory listing whose job is to READ the files
that listing names. Passing the listing through starves the whole workflow — the
SM cleaning workflow's Select then hunts for 'Master AWB No' in a stream that
only has FullPath, and the run yields nothing.

  promote     a missing macro fed by a Directory listing becomes a Dynamic Input
  restraint   a missing macro fed by anything else stays a pass-through
  position    the first file's headings are canonical, so a file whose heading is
              spelled differently still lands in the right field (the real cause:
              one month names its 14th column 'kara', the rest 'Product')
  name        matching by name instead keeps them apart, and fills gaps with NULL
  ragged      a file with fewer columns contributes NULLs, not a broken union
  filename    the added column carries the real file name, not a dataset id
  errors      an empty Dynamic Input says what to add
  plumbing    every source is registered for the run and access-checked
"""
from __future__ import annotations

import io
import json
import os
import sys
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import API, Suite, auth_headers, _post_json          # noqa: E402
from app import yxmd                                              # noqa: E402

S = Suite('Dynamic Input — many files as one stream')


def upload(name: str, text: str) -> str:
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


def run(cfg: dict, limit: int = 50):
    wf = {'name': 'dyn', 'nodes': [{'id': 'd', 'toolId': 'velocity.dynamicinput',
                                    'x': 0, 'y': 0, 'config': cfg}], 'edges': []}
    return _post_json('/api/run', {'workflow': wf, 'nodeId': 'd', 'anchor': 'output', 'limit': limit})


def run_err(cfg: dict):
    wf = {'name': 'dyn', 'nodes': [{'id': 'd', 'toolId': 'velocity.dynamicinput',
                                    'x': 0, 'y': 0, 'config': cfg}], 'edges': []}
    try:
        _post_json('/api/run', {'workflow': wf, 'nodeId': 'd', 'anchor': 'output', 'limit': 5})
        return ''
    except Exception as e:  # noqa: BLE001
        return str(e)


# --------------------------------------------------------- import: promote ---
# A Directory feeding a Filter feeding the macro: the real SM wiring.
DIRECTORY_MACRO = (
    b'<AlteryxDocument><Nodes>'
    b'<Node ToolID="57"><GuiSettings Plugin="AlteryxBasePluginsGui.Directory.Directory"/>'
    b'<Properties><Configuration><Directory>C:\\in</Directory><FileSpec>*.*</FileSpec>'
    b'</Configuration></Properties></Node>'
    b'<Node ToolID="78"><GuiSettings Plugin="AlteryxBasePluginsGui.Filter.Filter"/>'
    b'<Properties><Configuration><Expression>1=1</Expression><Mode>Custom</Mode>'
    b'</Configuration></Properties></Node>'
    b'<Node ToolID="82"><GuiSettings/><EngineSettings Macro="SM_Excel_Fixer.yxmc"/>'
    b'<Properties><Configuration/></Properties></Node>'
    b'</Nodes><Connections>'
    b'<Connection><Origin ToolID="57" Connection="Output"/><Destination ToolID="78" Connection="Input"/></Connection>'
    b'<Connection><Origin ToolID="78" Connection="True"/><Destination ToolID="82" Connection="Control"/></Connection>'
    b'</Connections></AlteryxDocument>')

T = 'import · promote'
res = yxmd.convert(DIRECTORY_MACRO)
by = {n['id']: n for n in res['nodes']}
S.check(T, 'a macro fed by a Directory becomes a Dynamic Input', by['82']['toolId'], 'velocity.dynamicinput')
S.check(T, 'not a pass-through placeholder', res['placeholders'], [])
S.check(T, 'columns matched by position by default', by['82']['config'].get('unionBy'), 'position')
S.check(T, 'the file name is carried as a column', by['82']['config'].get('filenameField'), 'FileName')
S.check(T, 'it starts empty, awaiting the folder', by['82']['config'].get('sources'), [])
S.check(T, 'the tool explains what happened', bool(by['82']['config'].get('importNotes')), True)
S.check(T, 'and it is listed for binding', any(u['nodeId'] == '82' and u.get('kind') == 'files'
                                               for u in res['unresolvedInputs']), True)
S.check(T, 'the issue says it reads the listed files',
        any('reads the files' in m for m in res['issues']), True)
S.check(T, 'the Directory that only listed the folder is NOT asked for as well',
        [u['nodeId'] for u in res['unresolvedInputs'] if u['nodeId'] == '57'], [])
S.check(T, 'the Directory tool explains why it needs nothing',
        any('Dynamic Input' in m for m in by['57']['config'].get('importNotes', [])), True)
S.check(T, 'the Directory is switched off so a Run never fails on the empty folder',
        by['57']['config'].get('disabled'), True)
S.check(T, 'and so is the Filter between it and the Dynamic Input', by['78']['config'].get('disabled'), True)
S.check(T, 'the Dynamic Input itself stays enabled', by['82']['config'].get('disabled'), None)

# ------------------------------------------------------- import: restraint ---
# The same missing macro WITHOUT a Directory behind it transforms records; guessing
# it reads files would be wrong, so it must stay a pass-through.
PLAIN_MACRO = (
    b'<AlteryxDocument><Nodes>'
    b'<Node ToolID="1"><GuiSettings Plugin="AlteryxBasePluginsGui.DbFileInput.DbFileInput"/>'
    b'<Properties><Configuration><File>C:\\a.xlsx</File></Configuration></Properties></Node>'
    b'<Node ToolID="9"><GuiSettings/><EngineSettings Macro="Scoring.yxmc"/>'
    b'<Properties><Configuration/></Properties></Node>'
    b'</Nodes><Connections>'
    b'<Connection><Origin ToolID="1" Connection="Output"/><Destination ToolID="9" Connection="Input"/></Connection>'
    b'</Connections></AlteryxDocument>')
T = 'import · restraint'
res2 = yxmd.convert(PLAIN_MACRO)
by2 = {n['id']: n for n in res2['nodes']}
S.check(T, 'a macro with no Directory behind it stays a placeholder',
        by2['9']['toolId'], 'velocity.placeholder')
S.check(T, 'and is still reported as one', [p['nodeId'] for p in res2['placeholders']], ['9'])

# ------------------------------------------------------------- union modes ---
# Three "months": the middle one spells its third heading differently, the last is
# short a column — exactly the inconsistencies a file-fixer macro exists to absorb.
A = upload('JAN.csv', 'AWB,Shipper,Product,Weight\n1,Alpha,Fabric,10\n2,Beta,Rug,20')
B = upload('MAY.csv', 'AWB,Shipper,kara,Weight\n3,Gamma,Blind,30')
C = upload('SEP.csv', 'AWB,Shipper,Product\n4,Delta,Wallpaper')

T = 'union · position'
r = run({'sources': [A, B, C], 'unionBy': 'position', 'filenameField': 'FileName'})
cols = [c['name'] for c in r['schema']]
S.check(T, 'every row of every file arrives (2+1+1)', r['total'], 4)
S.check(T, "the first file's headings are canonical", cols[:4], ['AWB', 'Shipper', 'Product', 'Weight'])
S.check(T, "a differently spelled heading does NOT leak", 'kara' in cols, False)
rows = {str(x['AWB']): x for x in r['rows']}
S.check(T, "the odd file's values land in the right field", rows['3']['Product'], 'Blind')
S.check(T, 'a file short a column contributes NULL there', rows['4']['Weight'], None)
S.check(T, 'and keeps the columns it has', rows['4']['Product'], 'Wallpaper')

T = 'union · name'
r2 = run({'sources': [A, B, C], 'unionBy': 'name'})
c2 = [c['name'] for c in r2['schema']]
S.check(T, 'every row still arrives', r2['total'], 4)
S.check(T, 'matching by name keeps the odd heading separate', 'kara' in c2, True)
n3 = {str(x['AWB']): x for x in r2['rows']}
S.check(T, 'so its value is NOT in Product', n3['3']['Product'], None)
S.check(T, 'it is under its own name', n3['3']['kara'], 'Blind')

T = 'file name column'
S.check(T, 'the real file name is written, not a dataset id',
        sorted({str(x['FileName']) for x in r['rows']}), ['JAN.csv', 'MAY.csv', 'SEP.csv'])
S.check(T, 'each row carries its own file',
        rows['3']['FileName'], 'MAY.csv')
r4 = run({'sources': [A], 'filenameField': ''})
S.check(T, 'no column when the field is left blank',
        'FileName' in [c['name'] for c in r4['schema']], False)

T = 'single file'
S.check(T, 'one source behaves like a plain input', run({'sources': [A]})['total'], 2)

T = 'errors'
S.check(T, 'an empty Dynamic Input says what to add',
        'no files' in run_err({'sources': []}).lower(), True)

# ---------------------------------------------------------------- plumbing ---
# Every source has to be registered for the query, not just the first: a source
# that goes unregistered fails as 'Table ds_… does not exist'.
T = 'plumbing'
S.check(T, 'a source other than the first is readable',
        sorted({str(x['FileName']) for x in run({'sources': [A, C], 'filenameField': 'FileName'})['rows']}),
        ['JAN.csv', 'SEP.csv'])
S.check(T, 'the upload: prefix resolves like a bare id',
        run({'sources': [f'upload:{A}', f'upload:{B}']})['total'], 3)
two = {'name': 'two', 'nodes': [
    {'id': 'd1', 'toolId': 'velocity.dynamicinput', 'x': 0, 'y': 0, 'config': {'sources': [A]}},
    {'id': 'd2', 'toolId': 'velocity.dynamicinput', 'x': 0, 'y': 0, 'config': {'sources': [B, C]}},
    {'id': 'u', 'toolId': 'velocity.union', 'x': 0, 'y': 0, 'config': {'mode': 'name'}}], 'edges': [
    {'id': 'e1', 'source': 'd1', 'target': 'u', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
    {'id': 'e2', 'source': 'd2', 'target': 'u', 'sourceAnchor': 'output', 'targetAnchor': 'input'}]}
S.check(T, 'sources of EVERY Dynamic Input in a workflow are registered',
        _post_json('/api/run', {'workflow': two, 'nodeId': 'u', 'anchor': 'output', 'limit': 10})['total'], 4)

S.summary()
