"""Alteryx-parity rules the SM File Cleaning workflow exposed.

Every case here is a behaviour that made Velocity's SM output differ from the
Alteryx file (441,754 rows). They are pinned so the differences never return:

  * Find Replace "any part of field" was imported as "any" but the engine only
    knew "anypart" -> every substring lookup silently ran as an entire-field match.
  * Duplicate find values: Alteryx keeps the LAST R row (DE DOT ARCHITECTS).
  * Longest find value wins over a shorter substring.
  * Whole-word matching on AWB numbers ('100' must not hit '1003201075').
  * A Double 1003013.0 must find the text key '1003013' (mixed-typed months).
  * An Excel #N/A cell is the text '#N/A', not an empty cell.
  * Filter routes a NULL comparison to the False anchor.
  * Null() is a function, text comparison ignores case.
"""
import io
import sys

from harness import WF, Suite, rows_of, schema_of, upload_csv, upload_bytes

sys.path.insert(0, '..')

S = Suite('SM parity rules')


# ------------------------------------------------------------- importer ----
T = 'Importer · Find Replace modes'


def _yxmd(find_mode, whole_word='False', no_case='False'):
    return f'''<?xml version="1.0"?>
<AlteryxDocument yxmdVer="2023.1">
  <Nodes>
    <Node ToolID="1"><GuiSettings Plugin="AlteryxBasePluginsGui.TextInput.TextInput"><Position x="0" y="0"/></GuiSettings>
      <Properties><Configuration><NumRows value="1"/><Fields><Field name="A"/></Fields><Data><r><c>x</c></r></Data></Configuration></Properties></Node>
    <Node ToolID="2"><GuiSettings Plugin="AlteryxBasePluginsGui.TextInput.TextInput"><Position x="0" y="100"/></GuiSettings>
      <Properties><Configuration><NumRows value="1"/><Fields><Field name="K"/><Field name="V"/></Fields><Data><r><c>x</c><c>y</c></r></Data></Configuration></Properties></Node>
    <Node ToolID="3"><GuiSettings Plugin="AlteryxBasePluginsGui.FindReplace.FindReplace"><Position x="200" y="0"/></GuiSettings>
      <Properties><Configuration>
        <FieldFind>A</FieldFind><FieldSearch>K</FieldSearch><ReplaceFoundField>V</ReplaceFoundField>
        <FindMode>{find_mode}</FindMode><NoCase value="{no_case}"/><MatchWholeWord value="{whole_word}"/>
        <ReplaceMode>Append</ReplaceMode><ReplaceMultipleFound value="True"/>
        <ReplaceAppendFields><Field field="V"/></ReplaceAppendFields>
      </Configuration></Properties></Node>
  </Nodes>
  <Connections>
    <Connection><Origin ToolID="1" Connection="Output"/><Destination ToolID="3" Connection="F"/></Connection>
    <Connection><Origin ToolID="2" Connection="Output"/><Destination ToolID="3" Connection="R"/></Connection>
  </Connections>
  <Properties><MetaInfo><Name>t</Name></MetaInfo></Properties>
</AlteryxDocument>'''.encode()


def _imported(find_mode, **kw):
    from app import yxmd
    wf = yxmd.convert(_yxmd(find_mode, **kw))
    return next(n['config'] for n in wf['nodes'] if n['toolId'] == 'velocity.findreplace')


S.run(T, 'FindAny imports as the engine’s "anypart"', lambda: _imported('FindAny')['matchMode'], 'anypart')
S.run(T, 'FindWhole imports as "entire"', lambda: _imported('FindWhole')['matchMode'], 'entire')
S.run(T, 'FindBeg imports as "beginning"', lambda: _imported('FindBeg')['matchMode'], 'beginning')
S.run(T, 'MatchWholeWord is carried', lambda: _imported('FindAny', whole_word='True')['wholeWord'], True)
S.run(T, 'NoCase=False keeps the lookup case-sensitive', lambda: _imported('FindAny')['caseInsensitive'], False)
S.run(T, 'NoCase=True makes it case-insensitive', lambda: _imported('FindAny', no_case='True')['caseInsensitive'], True)

# ---------------------------------------------------- Find Replace engine ----
F_TXT = upload_csv('consignees.csv', 'Consignee\n'
                   'DE DOT ARCHITECTS [CALICUT]\n'
                   'TVL . HOMEY DECORS [CHENNAI]\n'
                   'homey decors [chennai]\n'
                   'ZZZ NOBODY\n'
                   'ONLY DECORS HERE\n')
R_TXT = upload_csv('consignee_map.csv', 'Key,Customer,Parent\n'
                   'DE DOT ARCHITECTS [CALICUT],BENTEN VESTA,100946\n'
                   'DECORS,SHORT MATCH,1\n'
                   'HOMEY DECORS [CHENNAI],HOMEY DECORS,108677\n'
                   'DE DOT ARCHITECTS [CALICUT],DE DOT ARCHITECTS & INTERIORS,144255\n')


def _fr(cfg, fsrc=F_TXT, rsrc=R_TXT):
    w = WF()
    f = w.src(fsrc)
    r = w.src(rsrc)
    n = w.node('velocity.findreplace', cfg)
    w.edge(f, n)
    w.edge(r, n, ta='lookup')
    return rows_of(w.run(n))


def _cust(rows):
    return [r.get('Customer') for r in rows]


ANY = {'field': 'Consignee', 'findValue': 'Key', 'matchMode': 'anypart', 'caseInsensitive': False,
       'wholeWord': False, 'mode': 'append', 'appendFields': 'Customer,Parent'}

T = 'Find Replace · any part of field'
S.run(T, 'a substring key is found inside the field (the SM consignee lookup)',
      lambda: _cust(_fr(ANY))[1], 'HOMEY DECORS')
S.run(T, 'the LONGEST key wins over a shorter substring', lambda: _cust(_fr(ANY))[1] != 'SHORT MATCH', True)
S.run(T, 'a shorter key still matches when it is the only one', lambda: _cust(_fr(ANY))[4], 'SHORT MATCH')
S.run(T, 'duplicate keys: the LAST lookup row wins (Alteryx, DE DOT ARCHITECTS)',
      lambda: _cust(_fr(ANY))[0], 'DE DOT ARCHITECTS & INTERIORS')
S.run(T, 'no key inside the field -> appended columns are NULL', lambda: _cust(_fr(ANY))[3], None)
S.run(T, 'case-sensitive by default from Alteryx (NoCase=False)', lambda: _cust(_fr(ANY))[2], None)
S.run(T, 'caseInsensitive finds it regardless of case',
      lambda: _cust(_fr({**ANY, 'caseInsensitive': True}))[2], 'HOMEY DECORS')
S.run(T, 'F row order is preserved', lambda: [r['Consignee'][:6] for r in _fr(ANY)],
      ['DE DOT', 'TVL . ', 'homey ', 'ZZZ NO', 'ONLY D'])
S.run(T, 'row count never changes (one match per F row even with duplicate keys)', lambda: len(_fr(ANY)), 5)
S.run(T, 'legacy "any" config is still honoured', lambda: _cust(_fr({**ANY, 'matchMode': 'any'}))[1], 'HOMEY DECORS')

T = 'Find Replace · entire field'
ENT = {**ANY, 'matchMode': 'entire'}
S.run(T, 'substring is NOT enough for an entire-field match', lambda: _cust(_fr(ENT))[1], None)
S.run(T, 'exact value matches, last duplicate wins', lambda: _cust(_fr(ENT))[0], 'DE DOT ARCHITECTS & INTERIORS')

# whole word on AWB numbers — the real AWB lookup (node 38) is FindAny + MatchWholeWord
F_AWB = upload_csv('awbs.csv', 'Master AWB No,Weight\n'
                   '1003201075,5\n'      # contains the digits 100 -> must NOT match key 100
                   '100,3\n'             # the real Oct AWB '100'
                   'AWB 100 X,1\n'       # 100 as a word inside text
                   'X-100,1\n'           # hyphen is a word boundary
                   'X1005,1\n'           # 100 glued to other digits -> not a word
                   '999,2\n')            # not in the mapping
R_AWB = upload_csv('awb_map.csv', 'AWB No.,DD Category,Note\n'
                   '100,Other Cat,x\n'
                   '1003201075,Fabric,x\n'
                   'ABC,Blinds,x\n')

WW = {'field': 'Master AWB No', 'findValue': 'AWB No.', 'matchMode': 'anypart', 'caseInsensitive': False,
      'wholeWord': True, 'mode': 'append', 'appendFields': 'DD Category'}


def _cat(cfg):
    return [r.get('DD Category') for r in _fr(cfg, F_AWB, R_AWB)]


T = 'Find Replace · whole word (AWB lookup)'
S.run(T, "'100' does not hit AWB 1003201075", lambda: _cat(WW)[0], 'Fabric')
S.run(T, "the real AWB '100' finds its own row", lambda: _cat(WW)[1], 'Other Cat')
S.run(T, "'100' as a word inside text matches", lambda: _cat(WW)[2], 'Other Cat')
S.run(T, 'a hyphen is a word boundary', lambda: _cat(WW)[3], 'Other Cat')
S.run(T, "'100' glued to more digits is not a word", lambda: _cat(WW)[4], None)
S.run(T, 'an AWB missing from the mapping stays NULL', lambda: _cat(WW)[5], None)
S.run(T, 'without whole-word the substring 100 DOES hit 1003201075? no: longest key wins',
      lambda: _cat({**WW, 'wholeWord': False})[0], 'Fabric')
S.run(T, 'without whole-word X1005 matches the substring 100',
      lambda: _cat({**WW, 'wholeWord': False})[4], 'Other Cat')

# numeric vs text keys — months store AWBs as numbers, others as text
F_NUM = upload_csv('awb_double.csv', 'Master AWB No,Weight\n1003013.0,5\n2000000.5,1\n')
R_KEY = upload_csv('awb_keys.csv', 'AWB No.,DD Category\n1003013,Fabric\nABC,Blinds\n')

T = 'Find Replace · numeric field vs text key'
def _types(dsid):
    w = WF()
    return {c['name']: c.get('type') for c in w.run(w.src(dsid))['schema']}


S.run(T, 'the F column really is a double', lambda: _types(F_NUM).get('Master AWB No'), 'float')
S.run(T, 'a Double 1003013.0 finds the text key 1003013 (Alteryx renders no .0)',
      lambda: [r.get('DD Category') for r in _fr(WW, F_NUM, R_KEY)][0], 'Fabric')
S.run(T, 'a fractional value does not match', lambda: [r.get('DD Category') for r in _fr(WW, F_NUM, R_KEY)][1], None)
S.run(T, 'entire-field mode gets the same numeric rendering',
      lambda: [r.get('DD Category') for r in _fr({**WW, 'matchMode': 'entire'}, F_NUM, R_KEY)][0], 'Fabric')

# ------------------------------------------------------ Filter NULL routing --
T = 'Filter · NULL comparison goes to False (Alteryx)'
NUL = upload_csv('cats.csv', 'k,cat\na,Other Cat\nb,Fabric\nc,\n')


def _flt(anchor):
    w = WF()
    s = w.src(NUL)
    f = w.node('velocity.filter', {'mode': 'basic', 'column': 'cat', 'op': '==', 'value': 'Other Cat'})
    w.edge(s, f)
    return [r['k'] for r in rows_of(w.run(f, anchor))]


S.run(T, 'True anchor holds only the real match', lambda: _flt('true'), ['a'])
S.run(T, 'False anchor holds the non-match AND the NULL row', lambda: _flt('false'), ['b', 'c'])
S.run(T, 'no record is lost between the anchors', lambda: len(_flt('true')) + len(_flt('false')), 3)


def _flt_expr(expr, anchor):
    w = WF()
    s = w.src(NUL)
    f = w.node('velocity.filter', {'mode': 'expression', 'expression': expr})
    w.edge(s, f)
    return [r['k'] for r in rows_of(w.run(f, anchor))]


S.run(T, 'expression != "Other Cat" on NULL is False too', lambda: _flt_expr('[cat] != "Other Cat"', 'true'), ['b'])
S.run(T, 'IsNull([cat]) picks the NULL row', lambda: _flt_expr('IsNull([cat])', 'true'), ['c'])

# ------------------------------------------------------------ expressions ---
T = 'Formula · Null() and case-insensitive text'


def _formula(expr):
    w = WF()
    s = w.src(NUL)
    f = w.node('velocity.formula', {'formulas': [{'target': 'out', 'expression': expr, 'type': 'V_String', 'enabled': True}]})
    w.edge(s, f)
    return [r['out'] for r in rows_of(w.run(f))]


S.run(T, 'Null() is accepted as a function', lambda: _formula('IF [k] = "a" THEN Null() ELSE [k] ENDIF'), [None, 'b', 'c'])
S.run(T, 'NULL keyword still works', lambda: _formula('IF [k] = "a" THEN NULL ELSE [k] ENDIF'), [None, 'b', 'c'])
S.run(T, '"Others" != "others" is FALSE in Alteryx', lambda:
      _formula('IF "Others" != "others" THEN "differ" ELSE "same" ENDIF')[0], 'same')
S.run(T, 'the SM Shipment Type formula routes to sales', lambda:
      _formula('IF "Others" != "others" AND "SAROM" != "others" THEN "not to consider" '
               'ELSEIF "Others" = "others" AND "SAROM" != "others" THEN "returns" ELSE "sales" ENDIF')[0], 'returns')

# ---------------------------------------------------------- Excel #N/A ----
T = 'Excel ingest · error cells keep their text'


def _book(with_error):
    from openpyxl import Workbook
    wb = Workbook()
    ws = wb.active
    ws.title = 'Sheet1'
    # ParentCode mixes codes and text ('101490M') like the real mapping -> a TEXT
    # column, where Alteryx keeps '#N/A'. Amount is numeric apart from the error
    # -> the error is a missing value and the column stays numeric.
    ws.append(['Consignee', 'ParentCode', 'Weight', 'Amount'])
    ws.append(['A', 108677, 1.5, 10])
    ws.append(['B', '#N/A' if with_error else 2, 2.5, '#N/A' if with_error else 20])
    ws.append(['C', None, 3.5, 30])
    ws.append(['D', '#DIV/0!' if with_error else 4, 4.5, 40])
    ws.append(['E', '101490M', 5.5, 50])
    if with_error:
        assert ws['B3'].data_type == 'e' and ws['B5'].data_type == 'e', 'openpyxl must write t="e" cells'
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


ERR = upload_bytes('na_book.xlsx', _book(True),
                   'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')['id']
CLEAN = upload_bytes('clean_book.xlsx', _book(False),
                     'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')['id']


def _col(dsid, col):
    w = WF()
    return [r[col] for r in rows_of(w.run(w.src(dsid)))]


S.run(T, '#N/A arrives as the text #N/A (Alteryx)', lambda: _col(ERR, 'ParentCode')[1], '#N/A')
S.run(T, '#DIV/0! arrives as its text too', lambda: _col(ERR, 'ParentCode')[3], '#DIV/0!')
S.run(T, 'a real blank cell is still NULL', lambda: _col(ERR, 'ParentCode')[2], None)
S.run(T, 'numbers in that column render without .0 (Alteryx shows 108677)', lambda: _col(ERR, 'ParentCode')[0], '108677')
S.run(T, 'other columns are untouched', lambda: _col(ERR, 'Weight'), [1.5, 2.5, 3.5, 4.5, 5.5])
S.run(T, 'the text code survives beside the error', lambda: _col(ERR, 'ParentCode')[4], '101490M')
S.run(T, 'an error in an otherwise NUMERIC column is a missing value', lambda: _col(ERR, 'Amount')[1], None)
S.run(T, 'and that column stays numeric', lambda: _types(ERR).get('Amount') in ('int', 'float'), True)
S.run(T, 'its other values are intact', lambda: [_col(ERR, 'Amount')[i] for i in (0, 2, 3, 4)], [10, 30, 40, 50])
S.run(T, 'a book without error cells keeps its numeric column', lambda:
      _types(CLEAN).get('Amount') in ('int', 'float'), True)
S.run(T, 'a book without error cells keeps its values', lambda: _col(CLEAN, 'ParentCode'), ['108677', '2', None, '4', '101490M'])

# ---------------------------------------------------- Alteryx Float (4-byte) --
# Select 3 of the SM workflow retypes Weight to Alteryx's Float. Designer rounds
# every value to single precision before the Summarize sums them, so 3.2+4.7+2.1
# is 9.99999976 (< 10: the group is dropped) and totals print like 6739.4399.
# Velocity's own 'float' stays DOUBLE; only Alteryx's spelling / 'float32' is REAL.
T = 'Select · Alteryx Float is 4-byte (float32)'
W = upload_csv('weights.csv', 'k,Weight\na,3.2\na,4.7\na,2.1\nb,6739.44\n')


def _sum(typ):
    w = WF()
    s = w.src(W)
    sel = w.node('velocity.select', {'grid': {'order': ['k', 'Weight'],
                                              'cols': {'k': {'keep': True}, 'Weight': {'keep': True, 'type': typ}}}})
    agg = w.node('velocity.summarize', {'groupBy': ['k'], 'aggs': [{'column': 'Weight', 'fn': 'sum', 'as': 'Weight'}]})
    w.edge(s, sel)
    w.edge(sel, agg)
    return {r['k']: r['Weight'] for r in rows_of(w.run(agg))}


def _imported_type():
    from app import yxmd
    doc = (b'<AlteryxDocument><Nodes><Node ToolID="1">'
           b'<GuiSettings Plugin="AlteryxBasePluginsGui.AlteryxSelect.AlteryxSelect"/>'
           b'<Properties><Configuration><SelectFields>'
           b'<SelectField field="Weight" selected="True" type="Float" size="4"/>'
           b'<SelectField field="Amt" selected="True" type="Double" size="8"/>'
           b'</SelectFields></Configuration></Properties></Node></Nodes><Connections/></AlteryxDocument>')
    cols = yxmd.convert(doc)['nodes'][0]['config']['grid']['cols']
    return cols['Weight'].get('type'), cols['Amt'].get('type')


S.run(T, 'importer: Alteryx Float becomes float32, Double stays Double', _imported_type, ('float32', 'Double'))
S.run(T, 'float32 sum of 3.2+4.7+2.1 lands just under 10, like Designer', lambda: _sum('float32')['a'] < 10, True)
S.run(T, "Velocity's own float (DOUBLE) sums to exactly 10", lambda: _sum('float')['a'], 10.0)
S.run(T, 'a float32 6739.44 prints as Designer prints it', lambda: round(_sum('float32')['b'], 4), 6739.4399)
S.run(T, 'the Alteryx spelling "Float" is honoured too', lambda: _sum('Float')['a'] < 10, True)

sys.exit(1 if S.summary() else 0)
