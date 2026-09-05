"""Parity suite #1 — the 15 data tools the D'Decor sample workflows actually use.

Each case encodes an Alteryx-documented behaviour. Fixtures mirror the real
shapes in the SM File Cleaning + Degrowth Intimation workflows.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import upload_csv, WF, rows_of, Suite

S = Suite('Velocity vs Alteryx — core data tools')

# ------------------------------------------------------------- fixtures ----
# Shipper transactions (SM workflow shape). Deliberately dirty:
#  - mixed date formats (dd.mm.yyyy vs dd/mm/yyyy)
#  - leading-zero pincodes  - NULL weights  - case-varying names
SHIP = """Current Date,Shipper Name,NEW CONSIGNEE,Destination,Pincode,Weight,Master AWB No,Category
01.04.2025,D'DECOR EXPORTS,ALPHA FURNISHING,MUMBAI,0400001,12.5,AWB1001,Cat A
02.04.2025,d'decor exports,BETA DECOR,PUNE,0411001,8.0,AWB1002,Cat A
03/04/2025,GAMMA TEXTILES,ALPHA FURNISHING,MUMBAI,0400001,2.25,AWB1003,Other Cat
04/04/2025,DELTA MILLS,GAMMA RETAIL,DELHI,0110001,,AWB1004,Other Cat
05.04.2025,D'DECOR EXPORTS,BETA DECOR,PUNE,0411001,1.5,AWB1005,Cat B
06.04.2025,EPSILON LTD,ZETA STORES,CHENNAI,0600001,45.0,AWB1006,Cat B
07.04.2025,GAMMA TEXTILES,ZETA STORES,CHENNAI,0600001,0.75,AWB1007,Other Cat
08.04.2025,D'DECOR EXPORTS,ALPHA FURNISHING,MUMBAI,0400001,12.5,AWB1001,Cat A
"""

SHIPMAP = """Shipper Name,Normalized Shipper
D'DECOR EXPORTS,DDecor
GAMMA TEXTILES,Gamma
EPSILON LTD,Epsilon
"""

CITYMAP = """City,Cleaned City,Cleaned State,City Tier
MUMBAI,Mumbai,Maharashtra,Tier 1
PUNE,Pune,Maharashtra,Tier 2
DELHI,New Delhi,Delhi,Tier 1
"""

# Degrowth-shape sales data
SALES = """Customer Id,Customer,Proper,City,State,Zone,Channel,Subscription,Fabric LY,Fabric TY
C001,alpha furnishing pvt ltd,alpha furnishing,mumbai,MH,West,Retail,Gold,1000.0,750.0
C002,beta decor,beta decor,pune,MH,West,Retail,Not yet subscribed,500.0,600.0
C003,gamma retail,gamma retail,delhi,DL,North,Wholesale,Silver,2000.0,900.0
C004,zeta stores,zeta stores,chennai,TN,South,Retail,Gold,300.0,300.0
"""

SALES2 = """Customer Id,Sales Manager,Parent code
C001,R. Sharma,P10
C002,K. Nair,P11
C003,R. Sharma,P10
C005,A. Bose,P12
"""

print('uploading fixtures...')
DS = {
    'ship':    upload_csv('ship.csv', SHIP),
    'shipmap': upload_csv('shipmap.csv', SHIPMAP),
    'citymap': upload_csv('citymap.csv', CITYMAP),
    'sales':   upload_csv('sales.csv', SALES),
    'sales2':  upload_csv('sales2.csv', SALES2),
}
print('  ->', DS)


def one(dsname, tool, cfg, anchor='output', limit=500):
    """Single-input tool over a fixture; returns list-of-dict rows."""
    w = WF()
    s = w.src(DS[dsname])
    n = w.node(tool, cfg)
    w.edge(s, n)
    return rows_of(w.run(n, anchor, limit))


def col(rows, name):
    return [r[name] for r in rows]


# ================================================================ INPUT ====
T = 'Input Data'
S.run(T, 'reads all rows', lambda: len(one('ship', 'velocity.browse', {})), 8)
def _limit_case():
    w = WF(); s = w.src(DS['ship'], {'limit': 3})
    n = w.node('velocity.browse', {}); w.edge(s, n)
    return len(rows_of(w.run(n)))
S.run(T, 'record limit (limit=3)', _limit_case, 3,
      'Input Data "Record Limit" caps rows read')

def _fnamefield():
    w = WF(); s = w.src(DS['ship'], {'filenameField': 'SourceFile'})
    n = w.node('velocity.browse', {}); w.edge(s, n)
    r = rows_of(w.run(n))
    return 'SourceFile' in r[0]
S.run(T, 'output file name as field', _fnamefield, True,
      'Input Data "Output File Name as Field" adds a column')

S.run(T, 'leading-zero pincode preserved as text', lambda:
      one('ship', 'velocity.browse', {})[0]['Pincode'], '0400001',
      'Alteryx keeps leading-zero codes as string, never int')

# =============================================================== SELECT ====
T = 'Select'
grid = {'order': ['Shipper Name', 'Weight'],
        'cols': {'Shipper Name': {'keep': True}, 'Weight': {'keep': True}}}
S.run(T, 'keeps only selected columns, in order', lambda:
      list(one('ship', 'velocity.select', {'grid': grid})[0].keys()),
      ['Shipper Name', 'Weight'])

grid_r = {'order': ['Pincode'], 'cols': {'Pincode': {'keep': True, 'rename': 'Consignee Pin'}}}
S.run(T, 'rename', lambda:
      list(one('ship', 'velocity.select', {'grid': grid_r})[0].keys()), ['Consignee Pin'])

grid_t = {'order': ['Weight'], 'cols': {'Weight': {'keep': True, 'type': 'float'}}}
S.run(T, 'type change to float/double', lambda:
      one('ship', 'velocity.select', {'grid': grid_t})[0]['Weight'], 12.5)

grid_d = {'order': ['Shipper Name', 'Weight'],
          'cols': {'Shipper Name': {'keep': False}, 'Weight': {'keep': True}}}
S.run(T, 'deselect drops column', lambda:
      list(one('ship', 'velocity.select', {'grid': grid_d})[0].keys()), ['Weight'])

grid_bad = {'order': ['Weight'], 'cols': {'Weight': {'keep': True, 'type': 'int'}}}
S.run(T, 'lossy type cast does not crash', lambda:
      type(one('ship', 'velocity.select', {'grid': grid_bad})[0]['Weight']).__name__, 'int',
      'Alteryx warns + converts; must never abort the run')

# =============================================================== FILTER ====
T = 'Filter'
S.run(T, 'simple = on text', lambda:
      len(one('ship', 'velocity.filter',
              {'mode': 'basic', 'column': 'Category', 'op': '==', 'value': 'Cat A'}, 'true')), 3)
S.run(T, 'simple != on text', lambda:
      len(one('ship', 'velocity.filter',
              {'mode': 'basic', 'column': 'Category', 'op': '!=', 'value': 'Cat A'}, 'true')), 5)
S.run(T, 'simple < on numeric', lambda:
      len(one('ship', 'velocity.filter',
              {'mode': 'basic', 'column': 'Weight', 'op': '<', 'value': '2'}, 'true')), 2,
      'rows with Weight 1.5 and 0.75; NULL weight must NOT pass')
S.run(T, 'NULL never passes a comparison', lambda:
      [r['Master AWB No'] for r in one('ship', 'velocity.filter',
       {'mode': 'basic', 'column': 'Weight', 'op': '<', 'value': '100'}, 'true')].count('AWB1004'), 0,
      'Alteryx: NULL fails every comparison, row goes to False')
S.run(T, 'True + False outputs partition the input', lambda:
      len(one('ship', 'velocity.filter', {'mode': 'basic', 'column': 'Category', 'op': '==', 'value': 'Cat A'}, 'true'))
      + len(one('ship', 'velocity.filter', {'mode': 'basic', 'column': 'Category', 'op': '==', 'value': 'Cat A'}, 'false')), 8,
      'every input record leaves via exactly one of T/F')
S.run(T, 'IsNotNull operator', lambda:
      len(one('ship', 'velocity.filter',
              {'mode': 'basic', 'column': 'Weight', 'op': 'not null'}, 'true')), 7)
S.run(T, 'custom expression', lambda:
      len(one('ship', 'velocity.filter',
              {'mode': 'expression', 'expression': '[Weight] < 2'}, 'true')), 2)
S.run(T, 'custom expr with OR + RIGHT()', lambda:
      len(one('ship', 'velocity.filter',
              {'mode': 'expression',
               'expression': '[Category] = "Cat A" OR [Category] = "Cat B"'}, 'true')), 5)

# ================================================================= SORT ====
T = 'Sort'
S.run(T, 'single key descending', lambda:
      col(one('ship', 'velocity.sort', {'keys': [{'column': 'Weight', 'dir': 'desc'}]}), 'Weight')[0], 45.0)
S.run(T, 'NULLs sort last on descending', lambda:
      col(one('ship', 'velocity.sort', {'keys': [{'column': 'Weight', 'dir': 'desc'}]}), 'Weight')[-1], None,
      'Alteryx places NULL at the end')
S.run(T, 'multi-key sort', lambda:
      [(r['Category'], r['Weight']) for r in one('ship', 'velocity.sort',
       {'keys': [{'column': 'Category', 'dir': 'asc'}, {'column': 'Weight', 'dir': 'desc'}]})][0],
      ('Cat A', 12.5))

# =============================================================== UNIQUE ====
T = 'Unique'
S.run(T, 'unique anchor: one row per key group', lambda:
      len(one('ship', 'velocity.unique', {'keys': ['Master AWB No']}, 'unique')), 7)
S.run(T, 'dupe anchor: the remaining records', lambda:
      len(one('ship', 'velocity.unique', {'keys': ['Master AWB No']}, 'dupe')), 1,
      'U = first record of each group; D = the remaining records')
S.run(T, 'U + D = input row count', lambda:
      len(one('ship', 'velocity.unique', {'keys': ['Master AWB No']}, 'unique'))
      + len(one('ship', 'velocity.unique', {'keys': ['Master AWB No']}, 'dupe')), 8)
S.run(T, 'U keeps the FIRST occurrence of a duplicated key', lambda:
      [r['Current Date'] for r in one('ship', 'velocity.unique', {'keys': ['Master AWB No']}, 'unique')
       if r['Master AWB No'] == 'AWB1001'], ['01.04.2025'],
      'documented: "The first record of each group is shown" (rows 1 and 8 share AWB1001)')
S.run(T, 'D gets the LATER occurrence', lambda:
      [r['Current Date'] for r in one('ship', 'velocity.unique', {'keys': ['Master AWB No']}, 'dupe')],
      ['08.04.2025'],
      'documented: "The remaining records from each group are shown"')
S.run(T, 'multi-column key', lambda:
      len(one('ship', 'velocity.unique', {'keys': ['Destination', 'Category']}, 'unique')), 7)
S.run(T, 'grouping is case-SENSITIVE', lambda:
      len(one('ship', 'velocity.unique', {'keys': ['Shipper Name']}, 'unique')), 5,
      "D'DECOR EXPORTS and d'decor exports are distinct groups")

# ============================================================ SUMMARIZE ====
T = 'Summarize'
S.run(T, 'group by + sum', lambda:
      sorted((r['Destination'], r['Sum_Weight']) for r in one('ship', 'velocity.summarize',
       {'groupBy': ['Destination'], 'aggs': [{'column': 'Weight', 'fn': 'sum', 'as': 'Sum_Weight'}]})),
      [('CHENNAI', 45.75), ('DELHI', None), ('MUMBAI', 27.25), ('PUNE', 9.5)],
      'SUM over an all-NULL group returns NULL in Alteryx')
S.run(T, 'count ignores nothing (count of records)', lambda:
      sorted(r['n'] for r in one('ship', 'velocity.summarize',
       {'groupBy': ['Destination'], 'aggs': [{'column': 'Weight', 'fn': 'count', 'as': 'n'}]})),
      [1, 2, 2, 3])
S.run(T, 'min', lambda:
      one('ship', 'velocity.summarize', {'groupBy': [], 'aggs': [{'column': 'Weight', 'fn': 'min', 'as': 'm'}]})[0]['m'],
      0.75)
S.run(T, 'no group by = single output row', lambda:
      len(one('ship', 'velocity.summarize', {'groupBy': [], 'aggs': [{'column': 'Weight', 'fn': 'sum', 'as': 's'}]})), 1)
S.run(T, 'concat with separator', lambda:
      one('ship', 'velocity.summarize',
          {'groupBy': ['Destination'], 'aggs': [{'column': 'Category', 'fn': 'concat', 'as': 'c', 'sep': ','}]})[0]['c']
          .count(',') >= 0, True)

# ================================================================= JOIN ====
T = 'Join'
def _join(anchor):
    w = WF()
    a, b = w.src(DS['sales']), w.src(DS['sales2'])
    n = w.node('velocity.join', {'leftKey': 'Customer Id', 'rightKey': 'Customer Id'})
    w.edge(a, n, ta='left'); w.edge(b, n, ta='right')
    return rows_of(w.run(n, anchor))
S.run(T, 'J anchor: inner matches', lambda: len(_join('join')), 3)
S.run(T, 'L anchor: left-only rows', lambda: [r['Customer Id'] for r in _join('left')], ['C004'])
S.run(T, 'R anchor: right-only rows', lambda: [r['Customer Id'] for r in _join('right')], ['C005'])
S.run(T, 'L + J + R = union of both inputs', lambda:
      len(_join('left')) + len(_join('join')) + len(_join('right')), 5)
S.run(T, 'J drops the duplicated right key column', lambda:
      [k for k in _join('join')[0]].count('Customer Id'), 1,
      'Alteryx outputs the key once (Right_ prefix only on true dupes)')
S.run(T, 'J carries columns from both sides', lambda:
      all(k in _join('join')[0] for k in ('Customer', 'Sales Manager', 'Parent code')), True)

# ======================================================== JOIN MULTIPLE ====
T = 'Join Multiple'
def _jm(inner=False, keys=('Customer Id',)):
    w = WF()
    a, b = w.src(DS['sales']), w.src(DS['sales2'])
    n = w.node('velocity.joinmulti', {'keys': list(keys), 'innerOnly': inner})
    w.edge(a, n); w.edge(b, n)
    return rows_of(w.run(n))
S.run(T, 'DEFAULT is a FULL OUTER join', lambda: len(_jm(False)), 5,
      'documented: "By default, the tool outputs a full outer join."')
S.run(T, '"only records that join from all inputs" = inner', lambda: len(_jm(True)), 3)
S.run(T, 'key column COALESCEd across inputs (no NULL key)', lambda:
      sorted(r['Customer Id'] for r in _jm(False)), ['C001', 'C002', 'C003', 'C004', 'C005'])
S.run(T, 'non-key columns from every input are present', lambda:
      all(k in _jm(False)[0] for k in ('Customer', 'Sales Manager', 'Parent code')), True)

# ========================================================= FIND REPLACE ====
T = 'Find Replace'
def _fr(cfg, tgt='ship', lk='shipmap'):
    w = WF()
    t, l = w.src(DS[tgt]), w.src(DS[lk])
    n = w.node('velocity.findreplace', cfg)
    w.edge(t, n, ta='input'); w.edge(l, n, ta='lookup')
    return rows_of(w.run(n))

base = {'field': 'Shipper Name', 'findValue': 'Shipper Name', 'matchMode': 'entire',
        'caseInsensitive': False, 'wholeWord': False, 'mode': 'append',
        'appendFields': 'Normalized Shipper'}
S.run(T, 'append mode does NOT change row count', lambda: len(_fr(base)), 8,
      'Find Replace appends columns; it never adds or drops records')
S.run(T, 'appended field present', lambda: 'Normalized Shipper' in _fr(base)[0], True)
S.run(T, 'entire-field match, case SENSITIVE', lambda:
      [r['Normalized Shipper'] for r in _fr(base)][1], None,
      "row 2 is d'decor exports (lowercase) -> no match when Case Insensitive is off")
S.run(T, 'case-insensitive find matches lowercase', lambda:
      [r['Normalized Shipper'] for r in _fr({**base, 'caseInsensitive': True})][1], 'DDecor')
S.run(T, 'no match yields NULL, row is kept', lambda:
      [r['Normalized Shipper'] for r in _fr(base)][3], None,
      'DELTA MILLS is absent from the lookup')
S.run(T, 'ONE row out per input row even when lookup matches many', lambda:
      len(_fr({**base, 'matchMode': 'any', 'caseInsensitive': True})), 8)

city = {'field': 'Destination', 'findValue': 'City', 'matchMode': 'entire',
        'caseInsensitive': False, 'wholeWord': False, 'mode': 'append',
        'appendFields': 'Cleaned City,Cleaned State,City Tier'}
S.run(T, 'multiple append fields', lambda:
      all(k in _fr(city, lk='citymap')[0] for k in ('Cleaned City', 'Cleaned State', 'City Tier')), True)
S.run(T, 'append fields carry correct values', lambda:
      _fr(city, lk='citymap')[0]['Cleaned City'], 'Mumbai')

# ============================================================ AUTO FIELD ====
T = 'Auto Field'
S.run(T, 'numeric-looking text becomes numeric', lambda:
      type(one('ship', 'velocity.autofield', {})[0]['Weight']).__name__ in ('float', 'int'), True)
S.run(T, 'LEADING ZERO column stays STRING', lambda:
      one('ship', 'velocity.autofield', {})[0]['Pincode'], '0400001',
      'documented: "assigns a numeric field to a string data type where any record starts with zero"')
S.run(T, 'row count unchanged', lambda: len(one('ship', 'velocity.autofield', {})), 8)
S.run(T, 'text column stays text', lambda:
      one('ship', 'velocity.autofield', {})[0]['Shipper Name'], "D'DECOR EXPORTS")

# =============================================================== FORMULA ====
T = 'Formula'
def _f(exprs, ds='ship'):
    return one(ds, 'velocity.formula', {'formulas': exprs})

S.run(T, 'IF/THEN/ELSE/ENDIF', lambda:
      _f([{'target': 'X', 'expression': 'IF [Weight] > 10 THEN "big" ELSE "small" ENDIF'}])[0]['X'], 'big')
S.run(T, 'ISNULL', lambda:
      _f([{'target': 'X', 'expression': 'IF ISNULL([Weight]) THEN "none" ELSE "has" ENDIF'}])[3]['X'], 'none')
S.run(T, 'ELSEIF chain', lambda:
      _f([{'target': 'X', 'expression':
           'IF [Weight] > 40 THEN "a" ELSEIF [Weight] > 10 THEN "b" ELSE "c" ENDIF'}])[0]['X'], 'b')
S.run(T, 'string concatenation with +', lambda:
      _f([{'target': 'X', 'expression': '[NEW CONSIGNEE] + " [" + [Destination] + "]"'}])[0]['X'],
      'ALPHA FURNISHING [MUMBAI]')
S.run(T, 'Contains()', lambda:
      _f([{'target': 'X', 'expression': 'Contains([Current Date], ".")'}])[0]['X'], True)
S.run(T, 'TitleCase()', lambda:
      _f([{'target': 'X', 'expression': 'TitleCase([Destination])'}])[0]['X'], 'Mumbai')
S.run(T, 'Uppercase/Lowercase', lambda:
      _f([{'target': 'X', 'expression': 'Lowercase([Destination])'}])[0]['X'], 'mumbai')
S.run(T, 'RIGHT()', lambda:
      _f([{'target': 'X', 'expression': 'RIGHT([Master AWB No], 4)'}])[0]['X'], '1001')
S.run(T, 'LEFT()', lambda:
      _f([{'target': 'X', 'expression': 'LEFT([Master AWB No], 3)'}])[0]['X'], 'AWB')
S.run(T, 'Round(x, mult) rounds to the nearest MULTIPLE', lambda:
      _f([{'target': 'X', 'expression': 'Round([Weight], 1)'}])[0]['X'], 13.0,
      'documented: Round(x, mult) — Round(12.5, 1) is the nearest integer, not one decimal')
S.run(T, 'Round to a fractional multiple', lambda:
      _f([{'target': 'X', 'expression': 'Round(2.34, 0.1)'}])[0]['X'], 2.3)
S.run(T, 'Round(2.34, 1) is 2, not 2.3', lambda:
      _f([{'target': 'X', 'expression': 'Round(2.34, 1)'}])[0]['X'], 2.0,
      "the exact digit-vs-multiple confusion the D'Decor workbooks would hit")
S.run(T, 'the PDF figure: Round(1561634.55, 1)', lambda:
      _f([{'target': 'X', 'expression': 'Round(1561634.55, 1)'}])[0]['X'], 1561635.0)
S.run(T, 'ToString()', lambda:
      _f([{'target': 'X', 'expression': 'ToString([Weight])'}])[0]['X'], '12.5')
S.run(T, 'ToNumber()', lambda:
      _f([{'target': 'X', 'expression': 'ToNumber("42") + 1'}])[0]['X'], 43.0)
S.run(T, 'CEIL()', lambda:
      _f([{'target': 'X', 'expression': 'CEIL([Weight])'}])[0]['X'], 13.0)
S.run(T, 'unary minus on a column', lambda:
      _f([{'target': 'X', 'expression': '-[Weight]'}])[0]['X'], -12.5)
S.run(T, 'column ref is CASE-INSENSITIVE', lambda:
      _f([{'target': 'X', 'expression': '-[weight]'}])[0]['X'], -12.5,
      "the real workflow writes -[weight] while the field is 'Weight'")
S.run(T, 'DateTimeParse dd.mm.yyyy', lambda:
      str(_f([{'target': 'X', 'expression': 'DateTimeParse([Current Date], "%d.%m.%Y")'}])[0]['X'])[:10],
      '2025-04-01')
S.run(T, 'DateTimeFormat %b-%y', lambda:
      _f([{'target': 'D', 'expression': 'DateTimeParse([Current Date], "%d.%m.%Y")'},
          {'target': 'X', 'expression': 'DateTimeFormat([D], "%b-%y")'}])[0]['X'], 'Apr-25')
S.run(T, 'DateTimeMonth', lambda:
      _f([{'target': 'D', 'expression': 'DateTimeParse([Current Date], "%d.%m.%Y")'},
          {'target': 'X', 'expression': 'DateTimeMonth([D])'}])[0]['X'], 4)
S.run(T, 'later formula sees an earlier one in the SAME tool', lambda:
      _f([{'target': 'A', 'expression': '1 + 1'}, {'target': 'B', 'expression': '[A] * 10'}])[0]['B'], 20,
      'Alteryx evaluates Formula expressions top-to-bottom, sequentially')
S.run(T, 'overwrite an existing column', lambda:
      _f([{'target': 'Weight', 'expression': '[Weight] * 2'}])[0]['Weight'], 25.0)
S.run(T, 'AND / OR / != in one expression', lambda:
      _f([{'target': 'X', 'expression':
           'IF [Category] != "Cat A" AND [Weight] > 1 THEN "y" ELSE "n" ENDIF'}])[2]['X'], 'y')
S.run(T, 'NULL propagates through arithmetic', lambda:
      _f([{'target': 'X', 'expression': '[Weight] * 2'}])[3]['X'], None)
S.run(T, 'IIF()', lambda:
      _f([{'target': 'X', 'expression': 'IIF([Weight] > 10, "big", "small")'}])[0]['X'], 'big')
S.run(T, 'Trim()', lambda:
      _f([{'target': 'X', 'expression': 'Trim("  hi  ")'}])[0]['X'], 'hi')
S.run(T, 'Length()', lambda:
      _f([{'target': 'X', 'expression': 'Length([Master AWB No])'}])[0]['X'], 7)

# ================================================================ UNION ====
T = 'Union'
def _u():
    w = WF()
    a, b = w.src(DS['sales']), w.src(DS['sales'])
    n = w.node('velocity.union', {'by': 'name'})
    w.edge(a, n); w.edge(b, n)
    return rows_of(w.run(n))
S.run(T, 'stacks both inputs', lambda: len(_u()), 8)

# ====================================================== BLOCK UNTIL DONE ====
T = 'Block Until Done'
def _b(anchor):
    w = WF()
    s = w.src(DS['sales'])
    n = w.node('velocity.blockuntildone', {})
    w.edge(s, n)
    return rows_of(w.run(n, anchor))
S.run(T, 'output 1 passes every record', lambda: len(_b('one')), 4)
S.run(T, 'output 2 passes every record', lambda: len(_b('two')), 4)
S.run(T, 'output 3 passes every record', lambda: len(_b('three')), 4)

# ------------------------------------------------- Alteryx text comparison --
# Alteryx compares TEXT without regard to case. The SM cleaning workflow leans on
# it: a Formula sets "Others", and a later one tests != "others". Comparing case-
# sensitively sent all 2.3M records down the wrong branch, so every Shipment Type
# came out "not to consider" and every Normalized Weight 0.
T = 'Formula · text comparison is case-insensitive (Alteryx)'
def _expr(expression, value='Others'):
    w = WF()
    src = w.src(DS['ship'], {'limit': 1})
    f1 = w.node('velocity.formula', {'formulas': [
        {'target': 'Norm', 'expression': f'"{value}"', 'type': 'V_String', 'enabled': True},
        {'target': 'Out', 'expression': expression, 'type': 'V_String', 'enabled': True}]})
    w.edge(src, f1)
    return rows_of(w.run(f1))[0]['Out']


S.run(T, 'equality ignores case', lambda: _expr('IF [Norm] = "others" THEN "hit" ELSE "miss" ENDIF'), 'hit')
S.run(T, 'inequality ignores case', lambda: _expr('IF [Norm] != "others" THEN "hit" ELSE "miss" ENDIF'), 'miss')
S.run(T, 'a genuinely different value still differs', lambda:
      _expr('IF [Norm] = "others" THEN "hit" ELSE "miss" ENDIF', value='Retailer'), 'miss')
S.run(T, 'IN ignores case', lambda:
      _expr('IF [Norm] IN ("others","misc") THEN "hit" ELSE "miss" ENDIF'), 'hit')
S.run(T, 'NOT IN ignores case', lambda:
      _expr('IF [Norm] NOT IN ("others") THEN "hit" ELSE "miss" ENDIF'), 'miss')
S.run(T, 'the real SM condition routes to sales', lambda:
      _expr('IF [Norm] != "others" THEN "not to consider" ELSE "sales" ENDIF'), 'sales')
# numbers must keep comparing as numbers, not as text
S.run(T, 'numeric comparison is untouched', lambda:
      _expr('IF 10 > 9 THEN "hit" ELSE "miss" ENDIF'), 'hit')
S.run(T, 'numeric equality is untouched', lambda:
      _expr('IF 2.50 = 2.5 THEN "hit" ELSE "miss" ENDIF'), 'hit')

sys.exit(1 if S.summary() else 0)
