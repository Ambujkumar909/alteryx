"""Parity suite #4 — Report Table styling, Render page setup, Directory, Output.

The Table cases reproduce the SALES table from the real Alteryx PDF
(`Amar_Rest of Mah_Alankar Mangal Decor Furnishings P..pdf`): a cyan highlight
row, red negative growth, a bold grey Total row, right-aligned thousands.

Style precedence follows the documented Alteryx order, lowest to highest:
  1 default table settings   2 per-column configuration
  3 row rule (basic)         4 column rule (basic)
  5 row rule (basic + override)
  6 row rule (formula)       7 column rule (formula)
  8 row rule (formula + override)
"""
import sys, os, json, re, urllib.request
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import upload_csv, WF, rows_of, Suite, _post_json, API
from harness import auth_headers  # noqa: E402
from app import yxmd

S = Suite('Velocity — Report Table styling, Render page setup, Directory, Output')

SALES = ("Category,Last Year,This Year,Growth %\n"
         "Fabric (Regular),359778,344297,-4\nFabriCare,50710,0,-100\n"
         "Roll Module,0,0,0\nBed & Bath,58534,0,-100\nTotal,469022,399048,-15\n")
DS = upload_csv('sales_tbl.csv', SALES)

RED = {'name': 'Growth % Rule 1', 'field': 'Growth %', 'test': 'when', 'var': 'Growth %',
       'op': '<', 'const': '0', 'scope': 'data', 'style': {'css': 'color: red;'}}
CYAN = {'name': 'Fabric (Regular)', 'row': True, 'test': 'when', 'var': 'Category',
        'op': '==', 'const': 'Fabric (Regular)', 'scope': 'data',
        'style': {'backColor': '#80ffff', 'textColor': '#000000',
                  'font': '--Barlow SemiBold', 'size': '14'}}
TOTAL = {'name': 'Total', 'row': True, 'test': 'when', 'var': 'Category', 'op': '==',
         'const': 'Total', 'scope': 'data',
         'style': {'backColor': '#e8e9e8', 'textColor': '#000000', 'font': '--Barlow SemiBold'}}
COLS = [{'field': 'Category'}, {'field': 'Last Year', 'decimals': 0},
        {'field': 'This Year', 'decimals': 0}, {'field': 'Growth %', 'suffix': '%'}]


def html(tblcfg, render=None):
    w = WF(); s = w.src(DS)
    tb = w.node('velocity.table', tblcfg); w.edge(s, tb)
    r = w.node('velocity.render', render or {}); w.edge(tb, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)


def row_of(doc, label):
    """The <tr> containing a given first-cell label."""
    for m in re.finditer(r'<tr>(.*?)</tr>', doc, re.S):
        if f'>{label}<' in m.group(1):
            return m.group(1)
    return ''


# ======================================================= COLUMN SELECTION ===
T = 'Table · columns'
full = html({})
S.run(T, 'no column config = every field, as before', lambda:
      all(c in full for c in ('Category', 'Last Year', 'This Year', 'Growth %')), True)

sel = html({'columns': [{'field': 'Category'}, {'field': 'Growth %'}]})
S.run(T, 'per-column config RESTRICTS the table to those fields', lambda:
      ('Last Year' in sel, 'This Year' in sel), (False, False),
      'the Alteryx letter prints only its authored columns, not the whole stream')
S.run(T, 'selected fields are present', lambda:
      ('Category' in sel and 'Growth %' in sel), True)
S.run(T, 'column ORDER follows the config, not the stream', lambda:
      html({'columns': [{'field': 'Growth %'}, {'field': 'Category'}]}).index('Growth %')
      < html({'columns': [{'field': 'Growth %'}, {'field': 'Category'}]}).index('Category'), True)
S.run(T, 'rename changes the heading only', lambda:
      ('Change %' in html({'columns': [{'field': 'Growth %', 'rename': 'Change %'}]})), True)
S.run(T, 'a configured field missing from the data is skipped, not fatal', lambda:
      'Category' in html({'columns': [{'field': 'Category'}, {'field': 'Nope'}]}), True)

# =========================================================== FORMATTING ====
T = 'Table · formatting'
fmt = html({'columns': COLS})
S.run(T, 'decimals adds thousands separators', lambda: '359,778' in fmt, True)
S.run(T, 'suffix is appended', lambda: '-4%' in fmt, True)
S.run(T, 'prefix is prepended', lambda:
      '$469022' in html({'columns': [{'field': 'Last Year', 'prefix': '$'}]}), True)
S.run(T, 'numeric columns default to RIGHT alignment', lambda:
      'text-align:right' in fmt, True, 'Alteryx right-aligns numerics by default')
S.run(T, 'text columns default to LEFT alignment', lambda:
      'text-align:left' in fmt, True)
S.run(T, 'explicit alignment overrides the default', lambda:
      'text-align:center' in html({'columns': [{'field': 'Category', 'align': 'center'}]}), True)
S.run(T, 'width is emitted', lambda:
      'width:25%' in html({'columns': [{'field': 'Category', 'width': '25%'}]}), True)
S.run(T, 'showHeader=False drops the heading row', lambda:
      '<thead>' in html({'showHeader': False}), False)
S.run(T, 'showHeader defaults to True', lambda: '<thead>' in full, True)

# ================================================================ RULES ====
T = 'Table · style rules'
styled = html({'columns': COLS, 'rules': [RED, CYAN, TOTAL]})
S.run(T, 'column rule fires only where the condition holds', lambda:
      ('color: red' in row_of(styled, 'FabriCare'),
       'color: red' in row_of(styled, 'Roll Module')), (True, False),
      'Growth % < 0 -> red; 0% must stay black')
S.run(T, 'row rule paints the WHOLE row', lambda:
      row_of(styled, 'Fabric (Regular)').count('#80ffff'), 4,
      'all four cells of the highlight row')
S.run(T, 'row rule sets weight from the Alteryx face name', lambda:
      'font-weight:700' in row_of(styled, 'Fabric (Regular)'), True,
      "'--Barlow SemiBold' implies bold")
S.run(T, 'row rule font size applied', lambda:
      'font-size:14px' in row_of(styled, 'Fabric (Regular)'), True)
S.run(T, 'the Total row gets its own grey rule', lambda:
      '#e8e9e8' in row_of(styled, 'Total'), True)
S.run(T, 'a non-matching row gets no rule styling', lambda:
      ('#80ffff' in row_of(styled, 'Roll Module'), '#e8e9e8' in row_of(styled, 'Roll Module')),
      (False, False))
S.run(T, 'row rule and column rule combine on the same cell', lambda:
      ('#80ffff' in row_of(styled, 'Fabric (Regular)')
       and 'color: red' in row_of(styled, 'Fabric (Regular)')), True,
      'the cyan row still shows its -4% in red')

# precedence: a column rule beats a row rule for basic styles (levels 4 > 3)
row_blue = {'row': True, 'test': 'always', 'scope': 'data', 'style': {'textColor': '#0000ff'}}
col_green = {'field': 'Category', 'test': 'always', 'scope': 'data', 'style': {'textColor': '#00ff00'}}
prec = html({'rules': [row_blue, col_green]})
S.run(T, 'COLUMN rule (basic) outranks ROW rule (basic)', lambda:
      row_of(prec, 'FabriCare').split('</td>')[0].rindex('#00ff00')
      > row_of(prec, 'FabriCare').split('</td>')[0].rindex('#0000ff'), True,
      'documented precedence: 4 column-basic > 3 row-basic (later CSS wins)')
row_over = {**row_blue, 'override': True}
prec2 = html({'rules': [row_over, col_green]})
S.run(T, 'ROW rule with override outranks a column rule', lambda:
      row_of(prec2, 'FabriCare').split('</td>')[0].rindex('#0000ff')
      > row_of(prec2, 'FabriCare').split('</td>')[0].rindex('#00ff00'), True,
      'documented precedence: 5 row-basic+override > 4 column-basic')
S.run(T, 'a FORMULA style outranks every basic style', lambda:
      row_of(html({'rules': [col_green, RED]}), 'FabriCare').rindex('color: red')
      > row_of(html({'rules': [col_green, RED]}), 'FabriCare').rindex('#00ff00'), True,
      'documented precedence: 7 column-formula > 4 column-basic')

S.run(T, 'Always rules apply to every data row', lambda:
      html({'rules': [row_blue]}).count('#0000ff') >= 5 * 4, True)
S.run(T, 'a header-scoped rule styles the heading, not the data', lambda:
      ('#00ff00' in html({'rules': [{'field': 'Category', 'test': 'always',
                                     'scope': 'header', 'style': {'textColor': '#00ff00'}}]}).split('</thead>')[0]), True)
S.run(T, 'a data-scoped rule does NOT style the heading', lambda:
      '#00ff00' in html({'rules': [col_green]}).split('</thead>')[0], False)
S.run(T, 'string equality rule', lambda:
      '#e8e9e8' in row_of(html({'rules': [TOTAL]}), 'Total'), True)
S.run(T, 'a rule on a missing variable never fires', lambda:
      '#0000ff' in html({'rules': [{'row': True, 'test': 'when', 'var': 'Nope', 'op': '==',
                                    'const': 'x', 'scope': 'data',
                                    'style': {'textColor': '#0000ff'}}]}), False)
S.run(T, 'malformed rules do not break the render', lambda:
      '<table' in html({'rules': [{}, {'test': 'when'}, {'style': None}]}), True)

# ========================================================= PIVOT / BARS ====
T = 'Table · pivot mode'
piv = html({'mode': 'pivot', 'columns': COLS})
S.run(T, 'renders a pivot table', lambda: 'class="v-tbl v-pivot"' in piv, True)
S.run(T, 'field names run DOWN the left as row headers', lambda:
      piv.count('<th style="text-align:left">'), 4, 'one per selected column')
S.run(T, 'every record becomes a COLUMN', lambda:
      row_of(piv, 'Category').count('<td'), 5, '5 data rows -> 5 cells across')
S.run(T, 'values still appear', lambda: '359,778' in piv, True)
S.run(T, 'style rules still fire in pivot mode', lambda:
      'color: red' in html({'mode': 'pivot', 'columns': COLS, 'rules': [RED]}), True)
S.run(T, 'basic mode is unaffected', lambda:
      'class="v-tbl v-pivot"' in html({'columns': COLS}), False,
      'the class exists in the stylesheet; what matters is that no table uses it')

T = 'Table · bar graph'
bar = html({'columns': COLS, 'barGraph': True})
S.run(T, 'numeric cells get an in-cell bar', lambda: '<div class="v-bar">' in bar, True)
S.run(T, 'the largest value fills the bar', lambda: 'width:100.0%' in bar, True)
S.run(T, 'the value text is still shown', lambda: '359,778' in bar, True)
S.run(T, 'text columns get no bar', lambda:
      '<div class="v-bar">' in row_of(bar, 'Roll Module').split('</td>')[0], False)
S.run(T, 'barColumns limits the bars to named fields', lambda:
      html({'columns': COLS, 'barColumns': ['Last Year']}).count('<div class="v-bar">'), 5)
S.run(T, 'no bar config = no bars', lambda: '<div class="v-bar">' in html({'columns': COLS}), False)

T = 'Importer · pivot / bars'
_piv, _ = yxmd._cfg_table(__import__('xml.etree.ElementTree', fromlist=['X']).fromstring(
    '<Configuration><TableMode>Pivot</TableMode><ShowBarGraph value="True"/>'
    '<TableFields><Field field="A" selected="True" BarGraph="true"/>'
    '<Field field="B" selected="True"/></TableFields></Configuration>'))
S.run(T, 'TableMode=Pivot decoded', lambda: _piv['mode'], 'pivot')
S.run(T, 'ShowBarGraph decoded', lambda: _piv['barGraph'], True)
S.run(T, 'per-field BarGraph flags decoded', lambda: _piv['barColumns'], ['A'])
S.run(T, 'the table names its output field', lambda: _piv['outputField'], 'Table')

# ===================================================== RENDER PAGE SETUP ===
T = 'Render · page setup'
def pdf_rect(render_cfg):
    w = WF(); s = w.src(DS)
    tb = w.node('velocity.table', {}); w.edge(s, tb)
    r = w.node('velocity.render', render_cfg); w.edge(tb, r)
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    req = urllib.request.Request(API + '/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        blob = resp.read()
    import fitz
    d = fitz.open(stream=blob, filetype='pdf')
    return (round(d[0].rect.width), round(d[0].rect.height))

S.run(T, 'US Letter (612x792pt) from the Alteryx PaperType', lambda:
      pdf_rect({'paperWidth': '612', 'paperHeight': '792'}), (612, 792),
      'both sample PDFs are 612x792')
S.run(T, 'landscape swaps the axes', lambda:
      pdf_rect({'paperWidth': '612', 'paperHeight': '792', 'orientation': 'landscape'}), (792, 612))
S.run(T, 'A4 still available', lambda:
      pdf_rect({'paperWidth': '595', 'paperHeight': '842'}), (595, 842))
S.run(T, 'default page is US Letter, matching Designer', lambda: pdf_rect({}), (612, 792))

# importer side
rnd = yxmd.convert(
    b'<AlteryxDocument><Nodes><Node ToolID="1">'
    b'<GuiSettings Plugin="PortfolioPluginsGui.ComposerRender.PortfolioComposerRender"/>'
    b'<Properties><Configuration>'
    b'<PaperType Width="612" Height="792" Top="36" Right="36" Bottom="36" Left="36"/>'
    b'<PortraitMode value="True"/><GroupField>Proper</GroupField>'
    b'<FilenameModifier>ReplaceFile</FilenameModifier>'
    b'</Configuration></Properties></Node></Nodes></AlteryxDocument>')['nodes'][0]['config']
S.run(T, 'importer reads PaperType', lambda:
      (rnd['paperWidth'], rnd['paperHeight']), ('612', '792'))
S.run(T, 'importer reads margins', lambda: rnd['marginTop'], '36')
S.run(T, 'importer reads PortraitMode', lambda: rnd['orientation'], 'portrait')
S.run(T, 'importer reads GroupField', lambda: rnd['groupBy'], 'Proper')

# ============================================== IMPORTER: TABLE CONFIG =====
T = 'Importer · table'
timp, tiss = yxmd._cfg_table(__import__('xml.etree.ElementTree', fromlist=['X']).fromstring(
    '<Configuration><TableMode>Basic</TableMode><Width>100%</Width>'
    '<ShowHeader value="True"/><ShowBarGraph value="False"/>'
    '<TableFields orderChanged="False">'
    '<Field field="Category" selected="True" Alignment="L"/>'
    '<Field field="Growth %" selected="True" Alignment="R" Width="20%"/>'
    '<Field field="Hidden" selected="False"/></TableFields>'
    '<StyleRules>'
    '<Rule Name="g"><PrettyName>Growth Rule</PrettyName><Test>Simple</Test>'
    '<SimpleVar>Growth %</SimpleVar><SimpleOp>&lt;</SimpleOp><SimpleConst>0</SimpleConst>'
    '<Field>Growth %</Field><ApplyTo>Data</ApplyTo><RowRule value="False"/>'
    '<HighPrecedence value="False"/><Style Formula="&quot;color: red;&quot;"/></Rule>'
    '<Rule Name="t"><PrettyName>Total</PrettyName><Test>Simple</Test>'
    '<SimpleVar>Category</SimpleVar><SimpleOp>==</SimpleOp><SimpleConst>Total</SimpleConst>'
    '<ApplyTo>Data</ApplyTo><RowRule value="True"/><HighPrecedence value="True"/>'
    '<Style BackColor="#e8e9e8" Font="--Barlow SemiBold" Size="14"/></Rule>'
    '</StyleRules></Configuration>'))
S.run(T, 'only SELECTED fields become columns', lambda:
      [c['field'] for c in timp['columns']], ['Category', 'Growth %'])
S.run(T, 'alignment L/R decoded', lambda:
      [c.get('align') for c in timp['columns']], ['left', 'right'])
S.run(T, 'column width carried', lambda: timp['columns'][1]['width'], '20%')
S.run(T, 'Test=Simple maps to the When mode', lambda: timp['rules'][0]['test'], 'when')
S.run(T, 'a quoted formula style is used verbatim', lambda:
      timp['rules'][0]['style']['css'], 'color: red;')
S.run(T, 'RowRule + HighPrecedence decoded', lambda:
      (timp['rules'][1]['row'], timp['rules'][1]['override']), (True, True))
S.run(T, 'basic style attributes decoded', lambda:
      timp['rules'][1]['style'], {'backColor': '#e8e9e8', 'font': '--Barlow SemiBold', 'size': '14'})
S.run(T, 'ShowHeader decoded', lambda: timp['showHeader'], True)
S.run(T, 'no spurious issues for a well-formed table', lambda: tiss, [])

# ============================================================ DIRECTORY ====
T = 'Directory'
# The engine scans paths as the ENGINE sees them. Under Docker that is the
# container filesystem, so this fixture lives in the mounted /data volume — and
# the host-path limitation is pinned as its own case below.
DIR = os.environ.get('VELOCITY_TESTDIR', '/data/veldir')


def dir_rows(pattern='*.*', recursive=False):
    r = _post_json('/api/import/directory',
                   {'path': DIR, 'pattern': pattern, 'recursive': recursive})
    prev = _post_json('/api/run', {
        'workflow': {'nodes': [{'id': 'd', 'toolId': 'velocity.directory',
                                'config': {'source': f"upload:{r['id']}"}}], 'edges': []},
        'nodeId': 'd', 'anchor': 'output', 'limit': 100})
    return rows_of(prev)

S.run(T, 'lists files in the folder', lambda: len(dir_rows()), 3,
      'IncludeSubDirs=False must not descend')
S.run(T, 'recursive picks up subfolders', lambda: len(dir_rows('*.*', True)), 4)
S.run(T, 'FileSpec filters by pattern', lambda:
      sorted(r['FileName'] for r in dir_rows('*.xlsx')), ['a.xlsx'])
S.run(T, 'recursive + pattern combine', lambda:
      sorted(r['FileName'] for r in dir_rows('*.xlsx', True)), ['a.xlsx', 'd.xlsx'])
S.run(T, 'emits the Alteryx field set', lambda:
      all(k in dir_rows()[0] for k in ('FullPath', 'Directory', 'FileName', 'Size', 'LastWriteTime')),
      True)
S.run(T, 'Size is the real byte count', lambda:
      {r['FileName']: r['Size'] for r in dir_rows()}['b.xls'], 20)
S.run(T, 'FullPath is what a downstream Filter uses', lambda:
      all(r['FullPath'].endswith(r['FileName']) for r in dir_rows()), True)
S.run(T, 'feeds a Filter on RIGHT(FullPath,5) like the SM workflow', lambda: len(rows_of(
    (lambda r: _post_json('/api/run', {
        'workflow': {'nodes': [
            {'id': 'd', 'toolId': 'velocity.directory', 'config': {'source': f"upload:{r['id']}"}},
            {'id': 'f', 'toolId': 'velocity.filter',
             'config': {'mode': 'expression',
                        'expression': 'RIGHT([FullPath],5) = ".xlsx" OR RIGHT([FullPath],4) = ".xls"'}}],
         'edges': [{'source': 'd', 'target': 'f', 'sourceAnchor': 'output', 'targetAnchor': 'input'}]},
        'nodeId': 'f', 'anchor': 'true', 'limit': 100}))(
        _post_json('/api/import/directory', {'path': DIR, 'pattern': '*.*', 'recursive': False})))), 2,
    'a.xlsx and b.xls pass; c.txt does not')


def _bad_dir():
    try:
        _post_json('/api/import/directory',
                   {'path': '/no/such/place/at/all', 'pattern': '*.*', 'recursive': False})
        return 'no error'
    except RuntimeError as e:
        return 'not accessible' in str(e)
S.run(T, 'an inaccessible path gives a clean, explanatory error', _bad_dir, True)


def _host_path():
    # KNOWN LIMITATION, pinned deliberately: the engine runs in Docker, so a
    # Windows host path out of a .yxmd is not visible to it. Imported Directory
    # nodes must be repointed at a path mounted into the container.
    try:
        _post_json('/api/import/directory',
                   {'path': r'C:\Users\chandrakant.kamble\OneDrive\Jan24',
                    'pattern': '*.*', 'recursive': False})
        return 'reachable'
    except RuntimeError as e:
        return 'not accessible' in str(e)
S.run(T, 'a Windows host path is NOT reachable from the Docker engine', _host_path, True,
      'documents the limitation: imported Directory paths need repointing at a mount')

# =============================================================== OUTPUT ====
T = 'Output Data'
def out_rows(cfg=None, limit=100):
    w = WF(); s = w.src(DS)
    n = w.node('velocity.output', cfg or {}); w.edge(s, n)
    return rows_of(w.run(n, 'output', limit))

S.run(T, 'passes every record through unchanged', lambda: len(out_rows()), 5)
S.run(T, 'preserves the schema exactly', lambda:
      list(out_rows()[0].keys()), ['Category', 'Last Year', 'This Year', 'Growth %'])
S.run(T, 'preserves values exactly', lambda: out_rows()[0]['Last Year'], 359778)
S.run(T, 'maxRecords caps the written rows', lambda: len(out_rows({}, 2)), 2)
# Designer wrote to a folder on the author's machine; the browser app downloads
# instead, so the destination becomes the file NAME, the original path is kept for
# the panel, and an import note says what happens now.
_ocfg = yxmd.convert(
    b'<AlteryxDocument><Nodes><Node ToolID="1">'
    b'<GuiSettings Plugin="AlteryxBasePluginsGui.DbFileOutput.DbFileOutput"/>'
    b'<Properties><Configuration><File>C:\\out\\r.xlsx|||Sheet1</File></Configuration>'
    b'</Properties></Node></Nodes></AlteryxDocument>')['nodes'][0]['config']
S.check(T, 'importer keeps the file NAME as the download name', _ocfg.get('path'), 'r.xlsx')
S.check(T, 'importer keeps the Excel sheet', _ocfg.get('sheet'), 'Sheet1')
S.check(T, 'importer detects the format', _ocfg.get('format'), 'xlsx')
S.check(T, 'importer remembers the machine path', _ocfg.get('originalPath'), 'C:\\out\\r.xlsx|||Sheet1')
S.check(T, 'importer explains the change on the tool', bool(_ocfg.get('importNotes')), True)

# ============================================ NUMBER FORMAT (Places/Postfix)
# The .yxmd Table writes Places (decimals) and Postfix — NOT DecimalPlaces /
# Suffix. Getting the attribute names wrong dropped all numeric formatting and
# the report showed raw floats (507247.6) instead of the reference's 507,248.
T = 'Table · number format'
ET = __import__('xml.etree.ElementTree', fromlist=['X'])
fcfg, _iss = yxmd._cfg_table(ET.fromstring(
    '<Configuration><TableFields>'
    '<Field name="Last Year" selected="True" Alignment="Right"/>'
    '<Field name="This Year" selected="True" Alignment="Right" Places="0"/>'
    '<Field name="Growth %" selected="True" Alignment="Right" Places="0" Postfix="%"/>'
    '</TableFields></Configuration>'))
bycol = {c['field']: c for c in fcfg['columns']}
S.check(T, 'Places imports as decimals', bycol['This Year'].get('decimals'), '0')
S.check(T, 'a formatted numeric column groups thousands', bycol['This Year'].get('thousands'), True)
S.check(T, 'Postfix imports as suffix', bycol['Growth %'].get('suffix'), '%')

# and the renderer applies it: right-aligned numeric defaults to grouped 0-dec,
# explicit Places/Postfix honoured
doc = html({'columns': [
    {'field': 'Last Year', 'align': 'right'},
    {'field': 'This Year', 'align': 'right', 'decimals': '0', 'thousands': True},
    {'field': 'Growth %', 'align': 'right', 'decimals': '0', 'suffix': '%'}]})
S.check(T, 'right-aligned money groups thousands (Last Year 359778 -> 359,778)',
        '359,778' in doc, True)
S.check(T, 'raw float does not leak into the report', '359778.0' in doc, False)
S.check(T, 'a percent column gets its % postfix',
        re.search(r'>\s*-?\d[\d,]*%\s*<', doc) is not None, True)

sys.exit(1 if S.summary() else 0)
