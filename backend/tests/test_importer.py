"""Parity suite #3 — the .yxmd importer.

The governing rule: **an import must degrade, never collapse.** One tool the
importer cannot translate, one corrupt configuration, one dangling connection
must cost the user that step and nothing else — every other node, edge and
branch survives and still runs.

Runs the converter in-process (no engine needed) for the structural cases, and
against the live engine for the execution cases.
"""
import sys, os, io, json, uuid, urllib.request, urllib.error
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import upload_csv, WF, rows_of, Suite, _post_json, API
from harness import auth_headers  # noqa: E402
from app import yxmd
from registry_anchors import tool_anchors

S = Suite('Velocity — .yxmd importer robustness')

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
SAMPLES = os.path.join(REPO, 'smple_workflow')


# --------------------------------------------------------------- builders ---
def doc(*nodes_xml, connections=''):
    return ('<?xml version="1.0"?><AlteryxDocument yxmdVer="2023.1">'
            f'<Nodes>{"".join(nodes_xml)}</Nodes>'
            f'<Connections>{connections}</Connections></AlteryxDocument>').encode()


def node(tid, plugin, cfg='', pos='<Position x="10" y="20" />'):
    gui = f'<GuiSettings Plugin="{plugin}">{pos}</GuiSettings>' if plugin else '<GuiSettings>%s</GuiSettings>' % pos
    return (f'<Node ToolID="{tid}">{gui}'
            f'<Properties><Configuration>{cfg}</Configuration></Properties></Node>')


def macro_node(tid, macro='Thing.yxmc'):
    return (f'<Node ToolID="{tid}"><GuiSettings><Position x="1" y="1"/></GuiSettings>'
            f'<EngineSettings Macro="{macro}"/>'
            f'<Properties><Configuration/></Properties></Node>')


def conn(s, t, sa='Output', ta='Input'):
    return (f'<Connection name=""><Origin ToolID="{s}" Connection="{sa}"/>'
            f'<Destination ToolID="{t}" Connection="{ta}"/></Connection>')


P = 'AlteryxBasePluginsGui'
FILTER_CFG = '<Mode>Simple</Mode><Simple><Operator>=</Operator><Field>C</Field><Operands><Operand>x</Operand></Operands></Simple>'
SELECT_CFG = ('<SelectFields><SelectField field="A" selected="True"/>'
              '<SelectField field="B" selected="False"/>'
              '<SelectField field="*Unknown" selected="False"/></SelectFields>')


def ids(r):
    return {n['id']: n['toolId'] for n in r['nodes']}


# ================================================= A. GRACEFUL DEGRADATION ==
T = 'Degradation'

unknown_wf = doc(
    node('1', f'{P}.DbFileInput.DbFileInput', '<File>c:\\a.csv</File>'),
    node('2', 'AlteryxSpatialPluginsGui.Trade Area.TradeArea', '<Whatever>1</Whatever>'),
    node('3', f'{P}.Filter.Filter', FILTER_CFG),
    connections=conn('1', '2') + conn('2', '3'))
r_unknown = yxmd.convert(unknown_wf)

S.run(T, 'an unknown plugin is KEPT, not dropped', lambda: len(r_unknown['nodes']), 3,
      'dropping it would orphan everything downstream')
S.run(T, 'unknown plugin becomes a placeholder', lambda:
      ids(r_unknown)['2'], 'velocity.placeholder')
S.run(T, 'placeholder records the original tool name', lambda:
      [n['config']['originalTool'] for n in r_unknown['nodes'] if n['id'] == '2'], ['TradeArea'])
S.run(T, 'BOTH edges through the placeholder survive', lambda: len(r_unknown['edges']), 2,
      'the chain 1->2->3 must stay connected')
S.run(T, 'the unsupported tool is reported in issues', lambda:
      any('TradeArea' in i for i in r_unknown['issues']), True)
S.run(T, 'it is listed in placeholders[] for the UI', lambda:
      r_unknown['placeholders'], [{'nodeId': '2', 'originalTool': 'TradeArea'}])
S.run(T, 'the SUPPORTED tools still convert normally', lambda:
      [ids(r_unknown)['1'], ids(r_unknown)['3']],
      ['velocity.input', 'velocity.filter'])

macro_wf = doc(node('1', f'{P}.DbFileInput.DbFileInput', '<File>a.csv</File>'),
               macro_node('2', 'SM_Excel_Fixer.yxmc'),
               node('3', f'{P}.Filter.Filter', FILTER_CFG),
               connections=conn('1', '2') + conn('2', '3'))
r_macro = yxmd.convert(macro_wf)
S.run(T, 'a MACRO is kept as a placeholder', lambda: ids(r_macro)['2'], 'velocity.placeholder')
S.run(T, 'macro edges survive', lambda: len(r_macro['edges']), 2)
S.run(T, 'the macro filename is named in the issue', lambda:
      any('SM_Excel_Fixer.yxmc' in i for i in r_macro['issues']), True)

# A configuration that blows up its converter must not take the document with it.
bad_cfg_wf = doc(
    node('1', f'{P}.DbFileInput.DbFileInput', '<File>a.csv</File>'),
    node('2', f'{P}.Arrange.Arrange',
         '<OutputFields><Columns><Column name="X"/></Columns>'
         '<Data><r><c>only-one-cell</c></r></Data></OutputFields>'),
    node('3', f'{P}.AlteryxSelect.AlteryxSelect', SELECT_CFG),
    connections=conn('1', '2') + conn('2', '3'))
r_bad = yxmd.convert(bad_cfg_wf)
S.run(T, 'a malformed config never aborts the import', lambda: len(r_bad['nodes']), 3)
S.run(T, 'the other tools are unaffected by it', lambda: ids(r_bad)['3'], 'velocity.select')

# Every tool unsupported -> still a valid, complete document.
all_bad = doc(*[node(str(i), f'X.Nope{i}.Nope{i}') for i in range(1, 6)],
              connections=''.join(conn(str(i), str(i + 1)) for i in range(1, 5)))
r_allbad = yxmd.convert(all_bad)
S.run(T, 'a workflow of ONLY unsupported tools still imports', lambda:
      (len(r_allbad['nodes']), len(r_allbad['edges'])), (5, 4))
S.run(T, 'and every one is flagged', lambda: len(r_allbad['placeholders']), 5)


# ================================================ B. MALFORMED / HOSTILE ====
T = 'Malformed input'

def expect_raise(payload):
    try:
        yxmd.convert(payload)
        return 'no error'
    except Exception as e:  # noqa: BLE001
        return type(e).__name__

S.run(T, 'empty file raises a parse error (not a crash later)', lambda:
      expect_raise(b''), 'ParseError')
S.run(T, 'non-XML raises a parse error', lambda:
      expect_raise(b'this is not xml at all'), 'ParseError')
S.run(T, 'truncated XML raises a parse error', lambda:
      expect_raise(b'<AlteryxDocument><Nodes><Node ToolID="1">'), 'ParseError')
S.run(T, 'valid XML that is not a workflow imports as empty', lambda:
      yxmd.convert(b'<html><body>hi</body></html>')['nodes'], [])
S.run(T, 'a document with no Nodes block is empty, not an error', lambda:
      yxmd.convert(b'<AlteryxDocument/>')['nodes'], [])

S.run(T, 'node with NO Properties block', lambda:
      len(yxmd.convert(doc('<Node ToolID="9"><GuiSettings Plugin="%s.Filter.Filter"/></Node>' % P))['nodes']), 1)
S.run(T, 'node with NO Configuration block', lambda:
      len(yxmd.convert(doc('<Node ToolID="9"><GuiSettings Plugin="%s.Sort.Sort"/><Properties/></Node>' % P))['nodes']), 1)
S.run(T, 'node with an EMPTY plugin string', lambda:
      ids(yxmd.convert(doc(node('9', ''))))['9'], 'velocity.placeholder')
S.run(T, 'Filter with no Simple block does not crash', lambda:
      yxmd.convert(doc(node('9', f'{P}.Filter.Filter', '<Mode>Simple</Mode>')))['nodes'][0]['config']['mode'],
      'expression')
S.run(T, 'Formula with no FormulaFields does not crash', lambda:
      len(yxmd.convert(doc(node('9', f'{P}.Formula.Formula')))['nodes'][0]['config']['formulas']), 1)
S.run(T, 'Summarize with no fields yields empty groupBy/aggs', lambda:
      yxmd.convert(doc(node('9', 'AlteryxSpatialPluginsGui.Summarize.Summarize')))['nodes'][0]['config'],
      {'groupBy': [], 'aggs': []})

# Dangling / malformed connections
dangle = doc(node('1', f'{P}.Filter.Filter', FILTER_CFG),
             connections=conn('1', '999') + conn('999', '1') + '<Connection><Origin ToolID="1"/></Connection>')
S.run(T, 'connections to a nonexistent node are dropped, not fatal', lambda:
      yxmd.convert(dangle)['edges'], [])
S.run(T, 'a connection missing its Destination is skipped', lambda:
      len(yxmd.convert(dangle)['nodes']), 1)

# Adversarial content
S.run(T, 'billion-laughs entity expansion is refused', lambda: expect_raise(
    b'<!DOCTYPE d [<!ENTITY a "xx"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">]><AlteryxDocument><Nodes>&c;</Nodes></AlteryxDocument>'
    ) != 'no error', True, 'an upload endpoint must not be a DoS vector')
S.run(T, 'external entity (XXE) is refused outright', lambda: expect_raise(
    b'<!DOCTYPE d [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
    b'<AlteryxDocument><Nodes/></AlteryxDocument>'), 'UnsafeDocument')
S.run(T, 'a normal workflow is NOT rejected by the DTD guard', lambda:
    len(yxmd.convert(doc(node('1', f'{P}.Sort.Sort')))['nodes']), 1)

S.run(T, 'unicode + quotes in field names survive', lambda:
      yxmd.convert(doc(node('9', f'{P}.AlteryxSelect.AlteryxSelect',
        '<SelectFields><SelectField field="Ünïcodé &quot;q&quot; \u20b9" selected="True"/></SelectFields>'
      )))['nodes'][0]['config']['grid']['order'], ['Ünïcodé "q" ₹'])
S.run(T, 'a duplicated ToolID does not lose a node', lambda:
      len(yxmd.convert(doc(node('1', f'{P}.Sort.Sort'), node('1', f'{P}.Sort.Sort')))['nodes']), 2)
S.run(T, 'a 500-node document imports', lambda:
      len(yxmd.convert(doc(*[node(str(i), f'{P}.Sort.Sort') for i in range(500)]))['nodes']), 500)


# ================================================== C. CONVERTER FIDELITY ===
T = 'Select'
sel = yxmd.convert(doc(node('1', f'{P}.AlteryxSelect.AlteryxSelect',
    '<SelectFields>'
    '<SelectField field="Keep" selected="True"/>'
    '<SelectField field="Drop" selected="False"/>'
    '<SelectField field="Old" selected="True" rename="New"/>'
    '<SelectField field="Num" selected="True" type="Double" size="8"/>'
    '<SelectField field="*Unknown" selected="True"/>'
    '</SelectFields>')))['nodes'][0]['config']
S.run(T, 'field order preserved', lambda: sel['grid']['order'], ['Keep', 'Drop', 'Old', 'Num'])
S.run(T, 'deselected field marked keep=False', lambda: sel['grid']['cols']['Drop']['keep'], False)
S.run(T, 'rename captured', lambda: sel['grid']['cols']['Old']['rename'], 'New')
S.run(T, 'Alteryx type name carried through', lambda: sel['grid']['cols']['Num']['type'], 'Double')
S.run(T, '*Unknown=True sets the passthrough flag', lambda: sel['unknown'], True)
S.run(T, '*Unknown itself is not a column', lambda: '*Unknown' in sel['grid']['order'], False)
S.run(T, '*Unknown=False clears the flag', lambda:
      yxmd.convert(doc(node('1', f'{P}.AlteryxSelect.AlteryxSelect', SELECT_CFG)))['nodes'][0]['config']['unknown'],
      False)

T = 'Filter'
for ax, vx in [('=', '=='), ('!=', '!='), ('&lt;', '<'), ('&gt;=', '>='),
               ('IsNotNull', 'not null'), ('IsNull', 'is null'), ('IsEmpty', 'is empty')]:
    S.run(T, f'operator {vx!r} maps through', (lambda a=ax: yxmd.convert(doc(node('1', f'{P}.Filter.Filter',
          f'<Mode>Simple</Mode><Simple><Operator>{a}</Operator><Field>F</Field>'
          f'<Operands><Operand>v</Operand></Operands></Simple>')))['nodes'][0]['config']['op']), vx)
S.run(T, 'Custom mode carries the raw expression', lambda:
      yxmd.convert(doc(node('1', f'{P}.Filter.Filter',
        '<Expression>RIGHT([P],5) = ".xlsx"</Expression><Mode>Custom</Mode>')))['nodes'][0]['config'],
      {'mode': 'expression', 'expression': 'RIGHT([P],5) = ".xlsx"'})
S.run(T, 'an unknown operator degrades to == with an issue', lambda:
      len(yxmd.convert(doc(node('1', f'{P}.Filter.Filter',
        '<Mode>Simple</Mode><Simple><Operator>Bogus</Operator><Field>F</Field>'
        '<Operands><Operand>v</Operand></Operands></Simple>')))['issues']), 1)

T = 'Formula'
frm = yxmd.convert(doc(node('1', f'{P}.Formula.Formula',
    '<FormulaFields>'
    '<FormulaField expression="1+1" field="A" type="Double" enabled="true"/>'
    '<FormulaField expression="IF x\\nTHEN y\\nENDIF" field="B" type="V_WString" enabled="true"/>'
    '<FormulaField expression="9" field="C" type="Double" enabled="false"/>'
    '</FormulaFields>')))['nodes'][0]['config']['formulas']
S.run(T, 'all three rows imported (disabled kept, flagged)', lambda: len(frm), 3)
S.run(T, 'enabled=false is marked, not silently kept', lambda: frm[2]['enabled'], False)
S.run(T, 'literal \\n in the XML becomes a real newline', lambda: '\n' in frm[1]['expression'], True)
S.run(T, 'target field name captured', lambda: [f['target'] for f in frm], ['A', 'B', 'C'])
S.run(T, 'Alteryx type carried through', lambda: frm[1]['type'], 'V_WString')

T = 'Find Replace'
for ax, vx in [('FindWhole', 'entire'), ('FindAny', 'anypart'), ('FindBeg', 'beginning')]:
    S.run(T, f'FindMode {ax} -> {vx}', (lambda a=ax: yxmd.convert(doc(node('1', f'{P}.FindReplace.FindReplace',
          f'<FieldFind>F</FieldFind><FieldSearch>S</FieldSearch><FindMode>{a}</FindMode>'
          )))['nodes'][0]['config']['matchMode']), vx)
fr = yxmd.convert(doc(node('1', f'{P}.FindReplace.FindReplace',
    '<FieldFind>F</FieldFind><FieldSearch>S</FieldSearch><FindMode>FindAny</FindMode>'
    '<NoCase value="False"/><MatchWholeWord value="True"/><ReplaceMode>Append</ReplaceMode>'
    '<ReplaceFoundField>R</ReplaceFoundField><ReplaceMultipleFound value="True"/>'
    '<ReplaceAppendFields><Field field="X"/><Field field="Y"/></ReplaceAppendFields>')))['nodes'][0]['config']
S.run(T, 'NoCase=False means case-SENSITIVE', lambda: fr['caseInsensitive'], False,
      'the Alteryx flag is inverted relative to Velocity naming')
S.run(T, 'MatchWholeWord captured', lambda: fr['wholeWord'], True)
S.run(T, 'multiple append fields joined', lambda: fr['appendFields'], 'X,Y')
S.run(T, 'append vs replace mode', lambda: fr['mode'], 'append')

T = 'Summarize'
smz = yxmd.convert(doc(node('1', 'AlteryxSpatialPluginsGui.Summarize.Summarize',
    '<SummarizeFields>'
    '<SummarizeField field="G" action="GroupBy" rename="G"/>'
    '<SummarizeField field="W" action="Sum" rename="Sum_W"/>'
    '<SummarizeField field="M" action="Min" rename="Min_M"/>'
    '<SummarizeField field="C" action="Concat" rename="Cc"><Separator>;</Separator></SummarizeField>'
    '<SummarizeField field="Z" action="SpatialObject" rename="Z"/>'
    '</SummarizeFields>')))
scfg = smz['nodes'][0]['config']
S.run(T, 'GroupBy rows become groupBy', lambda: scfg['groupBy'], ['G'])
S.run(T, 'aggregate rows become aggs with their rename', lambda:
      [(a['column'], a['fn'], a['as']) for a in scfg['aggs']][:3],
      [('W', 'sum', 'Sum_W'), ('M', 'min', 'Min_M'), ('C', 'concat', 'Cc')])
S.run(T, 'Concat separator captured', lambda: scfg['aggs'][2]['sep'], ';')
S.run(T, 'an unsupported action is reported, others still convert', lambda:
      (len(scfg['aggs']), any('SpatialObject' in i for i in smz['issues'])), (3, True))

T = 'Input'
inp = yxmd.convert(doc(node('1', f'{P}.DbFileInput.DbFileInput',
    '<File RecordLimit="500">C:\\book.xlsx|||`Sheet1$`</File>'
    '<FormatSpecificOptions><FirstRowData>False</FirstRowData><ImportLine>3</ImportLine>'
    '</FormatSpecificOptions>')))
icfg = inp['nodes'][0]['config']
S.run(T, 'sheet split out of the |||-suffixed path', lambda: (icfg['sourcePath'], icfg['sheet']),
      ('C:\\book.xlsx', 'Sheet1'))
S.run(T, 'FirstRowData=False means row 1 IS the header', lambda: icfg['firstRowHeader'], True,
      'the Alteryx flag is inverted')
S.run(T, 'ImportLine captured', lambda: icfg['startLine'], 3)
S.run(T, 'RecordLimit captured', lambda: icfg['limit'], 500)
S.run(T, 'the file is listed as an unresolved input', lambda:
      inp['unresolvedInputs'], [{'nodeId': '1', 'path': 'C:\\book.xlsx', 'sheet': 'Sheet1'}])

T = 'Sort / Unique / Join'
S.run(T, 'Sort direction mapped', lambda:
      yxmd.convert(doc(node('1', f'{P}.Sort.Sort',
        '<SortInfo><Field field="A" order="Descending"/><Field field="B" order="Ascending"/></SortInfo>'
      )))['nodes'][0]['config']['keys'],
      [{'column': 'A', 'dir': 'desc'}, {'column': 'B', 'dir': 'asc'}])
S.run(T, 'Unique key fields', lambda:
      yxmd.convert(doc(node('1', f'{P}.Unique.Unique',
        '<UniqueFields><Field field="K1"/><Field field="K2"/></UniqueFields>'
      )))['nodes'][0]['config']['keys'], ['K1', 'K2'])
S.run(T, 'Join left/right keys', lambda:
      yxmd.convert(doc(node('1', f'{P}.Join.Join',
        '<JoinInfo connection="Left"><Field field="L"/></JoinInfo>'
        '<JoinInfo connection="Right"><Field field="R"/></JoinInfo>'
      )))['nodes'][0]['config'], {'mode': 'fields', 'leftKey': 'L', 'rightKey': 'R'})
S.run(T, 'Join Multiple keys + innerOnly', lambda:
      yxmd.convert(doc(node('1', f'{P}.JoinMultiple.JoinMultiple',
        '<JoinByRecPos value="False"/><JoinFields>'
        '<JoinInfo connection="#1"><Field field="K"/></JoinInfo>'
        '<JoinInfo connection="#2"><Field field="K"/></JoinInfo></JoinFields>'
        '<OutputJoinOnly value="True"/>'
      )))['nodes'][0]['config'],
      {'mode': 'fields', 'keysByInput': [['K'], ['K']], 'keys': ['K'], 'innerOnly': True},
      'each input joins by its own field list, matched positionally')

T = 'RTF'
S.run(T, 'plain RTF flattens to text', lambda:
      yxmd.rtf_to_text(r'{\rtf1\ansi\deff0{\fonttbl{\f0 Barlow;}}\f0\fs28 Degrowth Intimation\par}'),
      'Degrowth Intimation')
S.run(T, '[Field] placeholders survive flattening', lambda:
      yxmd.rtf_to_text(r'{\rtf1\ansi{\fonttbl{\f0 X;}}\f0 Dear [Placeholder:A], [City_Proper:A]\par}'),
      'Dear [Placeholder:A], [City_Proper:A]')
S.run(T, r'\par becomes a newline', lambda:
      yxmd.rtf_to_text(r'{\rtf1\ansi a\par b\par}'), 'a\nb')
S.run(T, 'escaped braces are literal', lambda:
      yxmd.rtf_to_text(r'{\rtf1\ansi a\{b\}c}'), 'a{b}c')
S.run(T, r"\'hh byte escapes decode", lambda:
      yxmd.rtf_to_text(r"{\rtf1\ansi D\'92Decor}"), 'D\u2019Decor')
S.run(T, 'non-RTF text passes through untouched', lambda:
      yxmd.rtf_to_text('just plain text'), 'just plain text')
S.run(T, 'empty input is safe', lambda: yxmd.rtf_to_text(''), '')

T = 'Anchors'
anc = yxmd.convert(doc(
    node('1', f'{P}.Filter.Filter', FILTER_CFG),
    node('2', f'{P}.Sort.Sort'), node('3', f'{P}.Sort.Sort'),
    connections=conn('1', '2', 'True') + conn('1', '3', 'False')))['edges']
S.run(T, 'Filter True/False map to true/false', lambda:
      sorted(e['sourceAnchor'] for e in anc), ['false', 'true'])
jn = yxmd.convert(doc(
    node('1', f'{P}.Join.Join'), node('2', f'{P}.Sort.Sort'),
    node('3', f'{P}.Sort.Sort'), node('4', f'{P}.Sort.Sort'),
    connections=conn('1', '2', 'Left') + conn('1', '3', 'Join') + conn('1', '4', 'Right')))['edges']
S.run(T, 'Join L/J/R anchors map', lambda:
      sorted(e['sourceAnchor'] for e in jn), ['join', 'left', 'right'])
S.run(T, 'Join INPUT anchors map', lambda:
      sorted(e['targetAnchor'] for e in yxmd.convert(doc(
        node('1', f'{P}.Sort.Sort'), node('2', f'{P}.Sort.Sort'), node('3', f'{P}.Join.Join'),
        connections=conn('1', '3', 'Output', 'Left') + conn('2', '3', 'Output', 'Right')))['edges']),
      ['left', 'right'])
S.run(T, 'Unique U/D anchors map', lambda:
      sorted(e['sourceAnchor'] for e in yxmd.convert(doc(
        node('1', f'{P}.Unique.Unique'), node('2', f'{P}.Sort.Sort'), node('3', f'{P}.Sort.Sort'),
        connections=conn('1', '2', 'Unique') + conn('1', '3', 'Duplicate')))['edges']),
      ['dupe', 'unique'])
S.run(T, 'Find Replace Source->lookup, Targets->input', lambda:
      sorted(e['targetAnchor'] for e in yxmd.convert(doc(
        node('1', f'{P}.Sort.Sort'), node('2', f'{P}.Sort.Sort'),
        node('3', f'{P}.FindReplace.FindReplace'),
        connections=conn('1', '3', 'Output', 'Source') + conn('2', '3', 'Output', 'Targets')))['edges']),
      ['input', 'lookup'],
      'Alteryx wires the LOOKUP table into Source and the records into Targets')


# ================================================ D. THE REAL WORKFLOWS =====
T = 'Real workflows'
real = {}
for fn in sorted(os.listdir(SAMPLES)) if os.path.isdir(SAMPLES) else []:
    if fn.endswith('.yxmd'):
        real[fn] = yxmd.convert(open(os.path.join(SAMPLES, fn), 'rb').read())

S.run(T, 'all four sample workflows import', lambda: len(real), 4)
for fn, r in real.items():
    short = fn.split('.yxmd')[0][:26]
    S.run(T, f'{short}: no node lost', (lambda r=r, fn=fn: len(r['nodes']) > 0), True)
    S.run(T, f'{short}: every edge lands on a real node',
          (lambda r=r: all(e['source'] in {n['id'] for n in r['nodes']}
                           and e['target'] in {n['id'] for n in r['nodes']} for e in r['edges'])), True)
    S.run(T, f'{short}: no node has a null toolId',
          (lambda r=r: all(n.get('toolId') for n in r['nodes'])), True)
    S.run(T, f'{short}: result is JSON-serialisable',
          (lambda r=r: isinstance(json.dumps(r), str)), True)


# ============================================ E. EXECUTION AFTER IMPORT =====
# The point of degrading rather than collapsing: the surviving graph still RUNS.
T = 'Runs after import'
DS = upload_csv('imp.csv', 'C,W\nx,1\ny,2\nx,3\n')


def _http_import(payload: bytes, name='t.yxmd'):
    b = '----v' + uuid.uuid4().hex
    body = (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
            f'Content-Type: application/xml\r\n\r\n').encode() + payload + f'\r\n--{b}--\r\n'.encode()
    req = urllib.request.Request(API + '/api/import/yxmd', data=body,
                                 headers={'Content-Type': f'multipart/form-data; boundary={b}', **auth_headers()})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


status, wf = _http_import(unknown_wf)
S.run(T, 'HTTP import of a workflow with an unknown tool returns 200', lambda: status, 200)

# bind the input, then run THROUGH the placeholder
for n in wf['nodes']:
    if n['toolId'] == 'velocity.input':
        n['config']['source'] = f'upload:{DS}'


def run(nid, anchor='output'):
    return rows_of(_post_json('/api/run', {'workflow': wf, 'nodeId': nid,
                                           'anchor': anchor, 'limit': 100}))

S.run(T, 'the node BEFORE the placeholder runs', lambda: len(run('1')), 3)
S.run(T, 'the PLACEHOLDER itself passes data through', lambda: len(run('2')), 3,
      'an untranslatable step must not become a wall')
S.run(T, 'the node AFTER the placeholder still runs', lambda: len(run('3', 'true')), 2,
      'Filter C == x matches 2 of 3 rows')
S.run(T, 'placeholder preserves the schema exactly', lambda: sorted(run('2')[0].keys()), ['C', 'W'])

# A dead source placeholder must fail ONLY its own branch.
branch_wf = doc(
    node('1', f'{P}.DbFileInput.DbFileInput', '<File>a.csv</File>'),
    node('2', f'{P}.Filter.Filter', FILTER_CFG),          # good branch off node 1
    node('7', 'X.Weird.Weird'),                            # dead source placeholder
    node('8', f'{P}.Sort.Sort', '<SortInfo><Field field="C" order="Ascending"/></SortInfo>'),
    connections=conn('1', '2') + conn('7', '8'))
_, bwf = _http_import(branch_wf)
for n in bwf['nodes']:
    if n['toolId'] == 'velocity.input':
        n['config']['source'] = f'upload:{DS}'


def try_run(nid, anchor='output'):
    try:
        _post_json('/api/run', {'workflow': bwf, 'nodeId': nid, 'anchor': anchor, 'limit': 50})
        return 'ok'
    except RuntimeError as e:
        return 'error'

S.run(T, 'the healthy branch runs', lambda: try_run('2', 'true'), 'ok')
S.run(T, 'the branch below a dead source errors (only that branch)', lambda: try_run('8'), 'error')
def _explain():
    """The dead-source error must name the tool and reassure about the rest."""
    try:
        _post_json('/api/run', {'workflow': bwf, 'nodeId': '8', 'anchor': 'output', 'limit': 5})
        return 'no error'
    except RuntimeError as e:
        msg = str(e)
        return ('Weird' in msg and 'no Velocity equivalent' in msg
                and 'rest of the workflow is unaffected' in msg)

S.run(T, 'the dead source explains itself instead of a raw SQL error', _explain, True)

# Every input of a freshly imported workflow is unbound. That first error must be
# actionable, not a raw catalog error.
T = 'Unbound inputs'
_, fresh = _http_import(unknown_wf)
def _unbound():
    try:
        _post_json('/api/run', {'workflow': fresh, 'nodeId': '1', 'anchor': 'output', 'limit': 5})
        return 'no error'
    except RuntimeError as e:
        return str(e)
S.run(T, 'an unbound Input says so in plain language', lambda:
      'has no data source' in _unbound(), True)
S.run(T, 'it names the original Alteryx path', lambda:
      'a.csv' in _unbound(), True)
S.run(T, 'it does NOT leak a raw catalog error', lambda:
      'ds_' in _unbound(), False)


# ============================================ CANVAS CONTRACT (SHAPE) =======
# The importer's output is consumed directly by the canvas. Velocity's
# WorkflowNode carries FLAT x/y and every WorkflowEdge carries an id — emitting a
# nested {position:{x,y}} instead put all 75 nodes of the Degrowth workflow at
# NaN, and id-less edges made React Flow key them by index and warn on duplicates.
T = 'Canvas contract'
shape = yxmd.convert(doc(
    node('1', f'{P}.DbFileInput.DbFileInput', '<File>a.csv</File>'),
    node('2', f'{P}.Sort.Sort'),
    connections=conn('1', '2') + conn('1', '2', 'Output', 'Input')))
S.run(T, 'every node has numeric x and y', lambda:
      all(isinstance(n.get('x'), (int, float)) and isinstance(n.get('y'), (int, float))
          for n in shape['nodes']), True,
      'the canvas reads n.x / n.y; a nested position object renders at NaN')
S.run(T, 'positions come from the .yxmd Position element, scaled (3.0, 1.5)', lambda:
      (shape['nodes'][0]['x'], shape['nodes'][0]['y']),
      (10.0 * yxmd.LAYOUT_SX, 20.0 * yxmd.LAYOUT_SY),
      'Velocity cards are 176x69 while Alteryx icons are ~30px; unscaled '
      'coordinates overlap the cards')
S.run(T, 'no node uses a nested position object', lambda:
      any('position' in n for n in shape['nodes']), False)
S.run(T, 'every edge has an id', lambda:
      all(e.get('id') for e in shape['edges']), True)
S.run(T, 'parallel edges between the same pair get DISTINCT ids', lambda:
      len({e['id'] for e in shape['edges']}), len(shape['edges']),
      'duplicate keys make React Flow drop or mis-render an edge')

for _f in sorted(os.listdir(SAMPLES)):
    if not _f.endswith('.yxmd'):
        continue
    _r = yxmd.convert(open(os.path.join(SAMPLES, _f), 'rb').read())
    _s = _f.split('.yxmd')[0][:24]
    S.run(T, f'{_s}: all nodes placed', (lambda r=_r: all(
        isinstance(n.get('x'), (int, float)) and isinstance(n.get('y'), (int, float))
        for n in r['nodes'])), True)
    S.run(T, f'{_s}: all edge ids unique', (lambda r=_r: len({e['id'] for e in r['edges']})),
          len(_r['edges']))
    # No two tool CARDS (176x69) may overlap or touch after import — background
    # frames (containers, comments) excluded. This is the user-visible layout law.
    def _overlaps(r=_r):
        cards = [(n['x'], n['y']) for n in r['nodes']
                 if n['toolId'] not in ('velocity.container', 'velocity.comment')]
        return sum(1 for i, (x1, y1) in enumerate(cards)
                   for (x2, y2) in cards[i + 1:]
                   if abs(x1 - x2) < 176 + 16 and abs(y1 - y2) < 69 + 16)
    S.run(T, f'{_s}: no two tool cards overlap or touch', _overlaps, 0)


# ================================================== TOOL CONTAINERS ========
# An Alteryx Tool Container is a sized FRAME that groups tools, and a disabled one
# switches every tool inside it off. Importing those as live would make Velocity
# run steps the original workflow deliberately skips.
T = 'Tool container'
CONT = ('<Node ToolID="90"><GuiSettings Plugin="AlteryxGuiToolkit.ToolContainer.ToolContainer">'
        '<Position x="100" y="200" width="565" height="360"/></GuiSettings>'
        '<Properties><Configuration><Caption>Save the report</Caption>'
        '<Style TextColor="#314c4a" FillColor="#ffffff" BorderColor="#112233"/>'
        '<Disabled value="{dis}"/><Folded value="False"/></Configuration></Properties>'
        '<ChildNodes>{kids}</ChildNodes></Node>')
KID = node('91', f'{P}.Sort.Sort') + node('92', f'{P}.Filter.Filter', FILTER_CFG)

live = yxmd.convert(doc(CONT.format(dis='False', kids=KID)))
lc = next(n for n in live['nodes'] if n['id'] == '90')
S.run(T, 'a container imports as a container, not a placeholder', lambda:
      lc['toolId'], 'velocity.container',
      'it used to raise inside its converter and be swallowed as a placeholder')
S.run(T, 'width and height are carried (scaled with the layout)', lambda:
      (lc['config']['width'], lc['config']['height']),
      (565.0 * yxmd.LAYOUT_SX, 360.0 * yxmd.LAYOUT_SY),
      'a frame with no size draws as a small box on top of the group it should surround')
S.run(T, 'the caption becomes the label', lambda: lc['config']['label'], 'Save the report')
S.run(T, 'style colours are carried', lambda:
      (lc['config']['fill'], lc['config']['border']), ('#ffffff', '#112233'))
S.run(T, 'the container keeps its canvas position (scaled)', lambda:
      (lc['x'], lc['y']), (100.0 * yxmd.LAYOUT_SX, 200.0 * yxmd.LAYOUT_SY))
S.run(T, 'an ENABLED container leaves its tools live', lambda:
      [n['config'].get('disabled') for n in live['nodes'] if n['id'] in ('91', '92')],
      [None, None])
S.run(T, 'child tools are imported alongside it', lambda:
      sorted(n['id'] for n in live['nodes']), ['90', '91', '92'])

off = yxmd.convert(doc(CONT.format(dis='True', kids=KID)))
oc = next(n for n in off['nodes'] if n['id'] == '90')
S.run(T, 'a DISABLED container is flagged', lambda: oc['config']['disabled'], True)
S.run(T, 'every tool inside it is switched off', lambda:
      [n['config'].get('disabled') for n in off['nodes'] if n['id'] in ('91', '92')],
      [True, True],
      'Alteryx does not run them, so neither may Velocity')
S.run(T, 'the disabled container is reported, with its tool count', lambda:
      any('DISABLED' in m and '2 tools' in m for m in off['issues']), True)
S.run(T, 'a tool OUTSIDE the container is untouched', lambda:
      yxmd.convert(doc(CONT.format(dis='True', kids=KID),
                       node('93', f'{P}.Sort.Sort')))['nodes'][-1]['config'].get('disabled'),
      None)
S.run(T, 'a container with no ChildNodes does not crash', lambda:
      len(yxmd.convert(doc(CONT.format(dis='True', kids='')))['nodes']), 1)
S.run(T, 'a container with no size still imports', lambda:
      yxmd.convert(doc('<Node ToolID="90"><GuiSettings '
                       'Plugin="AlteryxGuiToolkit.ToolContainer.ToolContainer">'
                       '<Position x="1" y="2"/></GuiSettings><Properties><Configuration/>'
                       '</Properties></Node>'))['nodes'][0]['toolId'], 'velocity.container')

T = 'Disabled tools · engine'


def _run_disabled(disabled):
    ds = upload_csv('dis.csv', 'A\n1\n')
    wf = {'nodes': [{'id': 's', 'toolId': 'velocity.input',
                     'config': {'source': f'upload:{ds}'}},
                    {'id': 'f', 'toolId': 'velocity.sort',
                     'config': {'keys': [{'column': 'A', 'dir': 'asc'}],
                                **({'disabled': True} if disabled else {})}}],
          'edges': [{'id': 'e1', 'source': 's', 'target': 'f',
                     'sourceAnchor': 'output', 'targetAnchor': 'input'}]}
    try:
        _post_json('/api/run', {'workflow': wf, 'nodeId': 'f', 'anchor': 'output', 'limit': 10})
        return 'ran'
    except RuntimeError as e:
        return 'switched off' if 'switched off' in str(e) else str(e)[:70]


S.run(T, 'an enabled tool runs', lambda: _run_disabled(False), 'ran')
S.run(T, 'a disabled tool refuses to run, and says why', lambda:
      _run_disabled(True), 'switched off',
      'silently returning rows the original workflow never produced would be worse')


# ============================================ ANCHOR VALIDITY (DEEP) =======
# Every anchor the importer emits has to be a port the tool actually renders. An
# unknown anchor raises nothing — React Flow simply never draws the connection,
# which is exactly how a Block Until Done link went missing.
T = 'Anchor validity'
ANCH = tool_anchors()
S.run(T, 'the tool registry parses', lambda: len(ANCH) > 100, True)


def _bad_anchors(result):
    tools = {n['id']: n['toolId'] for n in result['nodes']}
    bad = []
    # Every toolId the importer emits must EXIST in the frontend registry: an
    # unregistered id renders nothing (0x0, no handles) and React Flow silently
    # drops every edge touching it — how the SM macro placeholder lost both its
    # links while every registered tool's anchors checked out.
    for nid, tid in tools.items():
        if tid not in ANCH:
            bad.append(f'node {nid}: toolId {tid} not in the frontend registry')
    for e in result['edges']:
        st, tt = tools.get(e['source']), tools.get(e['target'])
        souts = ANCH.get(st, {}).get('out', [])
        tins = ANCH.get(tt, {}).get('in', [])
        if souts and e['sourceAnchor'] not in souts:
            bad.append(f"{st}.{e['sourceAnchor']} not in {souts}")
        if tins and e['targetAnchor'] not in tins:
            bad.append(f"{tt}.{e['targetAnchor']} not in {tins}")
    return bad


for _f in sorted(os.listdir(SAMPLES)):
    if _f.endswith('.yxmd'):
        _r = yxmd.convert(open(os.path.join(SAMPLES, _f), 'rb').read())
        S.run(T, f'{_f.split(".yxmd")[0][:26]}: every anchor is a real port',
              (lambda r=_r: _bad_anchors(r)), [],
              'an unknown anchor is dropped silently at render time')

# the exact regression: Alteryx writes a bare "Output" for Block Until Done
bud = yxmd.convert(doc(
    node('1', f'{P}.BlockUntilDone.BlockUntilDone'),
    node('2', f'{P}.Sort.Sort'), node('3', f'{P}.Sort.Sort'),
    connections=conn('1', '2', 'Output') + conn('1', '3', 'Output3')))
S.run(T, 'Block Until Done: bare "Output" maps to its FIRST port', lambda:
      sorted(e['sourceAnchor'] for e in bud['edges']), ['one', 'three'],
      "the tool has no 'output' port, so 'output' would be dropped")
S.run(T, 'and that edge is anchor-valid', lambda: _bad_anchors(bud), [])
S.run(T, 'Filter with an unmapped anchor falls back to a real port', lambda:
      yxmd.convert(doc(node('1', f'{P}.Filter.Filter', FILTER_CFG), node('2', f'{P}.Sort.Sort'),
                       connections=conn('1', '2', 'Weird')))['edges'][0]['sourceAnchor'], 'true')
S.run(T, 'Join with an unmapped input anchor falls back to left', lambda:
      yxmd.convert(doc(node('1', f'{P}.Sort.Sort'), node('2', f'{P}.Join.Join'),
                       connections=conn('1', '2', 'Output', 'Weird')))['edges'][0]['targetAnchor'],
      'left')
S.run(T, 'Unique with an unmapped anchor falls back to unique', lambda:
      yxmd.convert(doc(node('1', f'{P}.Unique.Unique'), node('2', f'{P}.Sort.Sort'),
                       connections=conn('1', '2', 'Weird')))['edges'][0]['sourceAnchor'], 'unique')


# ================================== REAL WORKFLOWS: STRUCTURAL PARITY ======
# The strictest check: the imported graph matches the source document node for
# node and connection for connection.
T = 'Lossless import'
import xml.etree.ElementTree as _ETree

for _f in sorted(os.listdir(SAMPLES)):
    if not _f.endswith('.yxmd'):
        continue
    _path = os.path.join(SAMPLES, _f)
    _root = _ETree.parse(_path).getroot()
    _raw_nodes = [n.get('ToolID') for n in _root.iter('Node')]
    _raw_conns = [c for c in _root.iter('Connection')
                  if c.find('Origin') is not None and c.find('Destination') is not None]
    _r = yxmd.convert(open(_path, 'rb').read())
    _s = _f.split('.yxmd')[0][:24]
    S.run(T, f'{_s}: every node survives',
          (lambda r=_r, raw=_raw_nodes: sorted({n['id'] for n in r['nodes']}) == sorted(set(raw))),
          True)
    S.run(T, f'{_s}: every connection survives',
          (lambda r=_r: len(r['edges'])), len(_raw_conns))
    S.run(T, f'{_s}: no connection endpoint is dangling',
          (lambda r=_r: all(e['source'] in {n['id'] for n in r['nodes']}
                            and e['target'] in {n['id'] for n in r['nodes']}
                            for e in r['edges'])), True)

# --- Designer's own sample: a wireless connection and a Text Input survive import ---
_ayx = os.environ.get('ALTERYX_HOME', os.path.expandvars(r'%LOCALAPPDATA%\Alteryx'))
_filt = os.path.join(_ayx, 'Samples', 'en', '02 Learn_one_tool_at_a_time', '02 Preparation', 'Filter.yxmd')
if os.path.exists(_filt):
    _rw = yxmd.convert(open(_filt, 'rb').read())
    _wire = sum(1 for c in _ETree.parse(_filt).getroot().iter('Connection') if c.get('Wireless') == 'True')
    S.run('Designer sample', 'Filter.yxmd: wireless connections stay wireless',
          lambda: sum(1 for e in _rw['edges'] if e.get('wireless')), _wire)
    S.run('Designer sample', 'Filter.yxmd: Text Input imports as Text Input',
          lambda: any(n['toolId'] == 'velocity.textinput' and n['config'].get('csv') for n in _rw['nodes']), True)

sys.exit(1 if S.summary() else 0)
