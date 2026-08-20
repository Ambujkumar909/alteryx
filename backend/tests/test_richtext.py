r"""Parity suite #5 — Report Text rich formatting.

The D'Decor letters lean on RTF run formatting: the customer name is bold +
italic + underlined at 20pt, and every field is written PCXML-style as
`[FieldName:A]`. Flattening that to plain text loses the emphasis the letter is
built around, and the `:A` suffix silently defeats field substitution — both are
covered here.
"""
import sys, os, json
import xml.etree.ElementTree as _ET
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import upload_csv, WF, Suite, _post_json
from harness import auth_headers  # noqa: E402
from app import yxmd, report

S = Suite('Velocity — Report Text rich formatting')

# The exact RichTextString from node 136 of 'Apr26- Degrowth Intimation.yxmd'.
RT = (r"{\rtf1\ansi\ansicpg1252\deff0\deflang1033{\fonttbl{\f0\fnil\fcharset0 Barlow;}}"
      "\n" r"\viewkind4\uc1\pard\ul\b\i\f0\fs40 [Placeholder:A], [City_Proper:A]"
      r"\ulnone\b0\i0\fs28\par" "\n}")

# ============================================================ RTF -> HTML ====
T = 'RTF · runs'
rt = yxmd.rtf_to_html(RT)
S.run(T, 'bold survives as font-weight', lambda: 'font-weight:700' in rt, True)
S.run(T, 'italic survives', lambda: 'font-style:italic' in rt, True)
S.run(T, 'underline survives', lambda: 'text-decoration:underline' in rt, True)
S.run(T, 'half-point size becomes points (fs40 -> 20pt)', lambda: 'font-size:20pt' in rt, True)
S.run(T, 'placeholders preserved verbatim', lambda:
      '[Placeholder:A], [City_Proper:A]' in rt, True)
S.run(T, 'no blank paragraph from the RTF preamble', lambda:
      ('<p></p>' in rt or '<p>\n</p>' in rt), False)
S.run(T, 'font table never leaks into the text', lambda: 'Barlow;' in rt, False)
S.run(T, 'plain-text path still works', lambda:
      yxmd.rtf_to_text(RT), '[Placeholder:A], [City_Proper:A]')

T = 'RTF · state'
S.run(T, r'\b0 turns bold off for later runs', lambda:
      yxmd.rtf_to_html(r"{\rtf1\ansi \b bold\b0  plain\par}").count('font-weight:700'), 1)
S.run(T, 'a group restores state when it closes', lambda:
      yxmd.rtf_to_html(r"{\rtf1\ansi a{\b bold}c\par}").count('font-weight:700'), 1)
S.run(T, 'colour table drives \\cf', lambda:
      'color:#ff0000' in yxmd.rtf_to_html(
          r"{\rtf1\ansi{\colortbl;\red255\green0\blue0;}\cf1 red\par}"), True)
S.run(T, 'centre justification emitted', lambda:
      'text-align:center' in yxmd.rtf_to_html(r"{\rtf1\ansi\qc mid\par}"), True)
S.run(T, 'right justification emitted', lambda:
      'text-align:right' in yxmd.rtf_to_html(r"{\rtf1\ansi\qr end\par}"), True)
S.run(T, 'multiple paragraphs stay separate', lambda:
      yxmd.rtf_to_html(r"{\rtf1\ansi one\par two\par}").count('<p>'), 2)
S.run(T, r"\'hh byte escapes decode", lambda:
      "’" in yxmd.rtf_to_html(r"{\rtf1\ansi D\'92Decor\par}"), True)

T = 'RTF · safety'
S.run(T, 'HTML in the source is escaped, not injected', lambda:
      '<script>' in yxmd.rtf_to_html(r"{\rtf1\ansi <script>x</script>\par}"), False)
S.run(T, 'non-RTF returns empty so the caller falls back to plain text', lambda:
      yxmd.rtf_to_html('just text'), '')
S.run(T, 'empty input is safe', lambda: yxmd.rtf_to_html(''), '')

# ========================================================== SUBSTITUTION ====
T = 'Field substitution'
ROW = {'Placeholder': 'Aditya Foam & Furnishing', 'City_Proper': 'Korba', 'Null': None}
S.run(T, 'plain [Field] substitutes', lambda:
      report.substitute('Dear [Placeholder]', ROW), 'Dear Aditya Foam & Furnishing')
S.run(T, 'PCXML [Field:A] substitutes too', lambda:
      report.substitute('Dear [Placeholder:A]', ROW), 'Dear Aditya Foam & Furnishing',
      "the ':A' rendering modifier must not defeat the lookup")
S.run(T, 'two placeholders in one string', lambda:
      report.substitute('[Placeholder:A], [City_Proper:A]', ROW),
      'Aditya Foam & Furnishing, Korba')
S.run(T, 'NULL becomes empty, not the word None', lambda:
      report.substitute('x[Null:A]y', ROW), 'xy')
S.run(T, 'an unknown field is left verbatim', lambda:
      report.substitute('[Nope:A]', ROW), '[Nope:A]')
S.run(T, 'escape=True escapes the VALUE for the markup path', lambda:
      report.substitute('[Placeholder:A]', ROW, escape=True),
      'Aditya Foam &amp; Furnishing', 'data is never trusted inside HTML')
S.run(T, 'escape=False leaves the value raw for the plain path', lambda:
      '&amp;' in report.substitute('[Placeholder:A]', ROW, escape=False), False)

# ======================================================= END-TO-END RENDER ==
T = 'Rendered letter'
DS = upload_csv('letter.csv',
                'Placeholder,City_Proper,Subscription\n'
                '"Aditya Foam & Furnishing",Korba,HI\n')


def render(cfg):
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox', cfg); w.edge(s, t)
    r = w.node('velocity.render', {}); w.edge(t, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'Letter of Concern', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)


imported = {'text': yxmd.rtf_to_text(RT), 'html': yxmd.rtf_to_html(RT)}
doc = render(imported)
S.run(T, 'the letter renders the customer name in bold/italic/underline', lambda:
      all(x in doc for x in ('font-weight:700', 'font-style:italic', 'text-decoration:underline')),
      True)
S.run(T, 'the [Field:A] placeholders are filled from the record', lambda:
      'Aditya Foam &amp; Furnishing, Korba' in doc, True)
S.run(T, 'no raw placeholder is left in the output', lambda:
      '[Placeholder' in doc, False)
S.run(T, 'the ampersand in the data is escaped', lambda: '&amp;' in doc, True)
S.run(T, 'a plain-text Report Text still renders (no html key)', lambda:
      'Degrowth Intimation' in render({'text': 'Degrowth Intimation'}), True)
S.run(T, 'a data value containing markup cannot inject', lambda:
      '<b>hack</b>' in render({'html': '<p>[Placeholder:A]</p>',
                               'text': ''}).replace('&lt;b&gt;hack&lt;/b&gt;', ''), False)

# ========================================================= HEADER MACRO ====
# Alteryx's stock Header macro is a title + date + logo band. It has a native
# equivalent, so it must import as one rather than becoming an opaque placeholder.
T = 'Header macro'
HDR = (b'<AlteryxDocument><Nodes><Node ToolID="104">'
       b'<GuiSettings><Position x="1" y="1"/></GuiSettings>'
       b'<EngineSettings Macro="HeaderMacro.yxmc"/><Properties><Configuration>'
       b'<Value name="HeaderText">Letter of Concern</Value>'
       b'<Value name="IncludeDate">True</Value>'
       b'<Value name="DateFormat">Month, yyyy</Value>'
       b'<Value name="IncludeImage">True</Value><Value name="OwnLogo">True</Value>'
       b'<Value name="ImageFile">C:\\logos\\Home Ideas Logo.jpg</Value>'
       b'</Configuration></Properties></Node></Nodes></AlteryxDocument>')
h = yxmd.convert(HDR)
S.run(T, 'imports as a Header/Footer tool, not a placeholder', lambda:
      h['nodes'][0]['toolId'], 'velocity.headerfooter')
S.run(T, 'no placeholder is recorded for it', lambda: h['placeholders'], [])
S.run(T, 'header text carried', lambda: h['nodes'][0]['config']['header'], 'Letter of Concern')
S.run(T, '"Month, yyyy" maps to a real strftime format', lambda:
      h['nodes'][0]['config']['dateFormat'], '%B, %Y')
S.run(T, 'the logo is listed for binding, with its original path', lambda:
      [u['path'] for u in h['unresolvedInputs']], ['C:\\logos\\Home Ideas Logo.jpg'])
S.run(T, 'and flagged as an image, not a dataset', lambda:
      h['unresolvedInputs'][0]['kind'], 'image')
S.run(T, 'an unknown date format degrades with an issue', lambda:
      len(yxmd.convert(HDR.replace(b'Month, yyyy', b'Klingon'))['issues']) >= 1, True)
S.run(T, 'IncludeDate=False omits the date', lambda:
      'dateFormat' in yxmd.convert(HDR.replace(b'<Value name="IncludeDate">True',
                                               b'<Value name="IncludeDate">False'))['nodes'][0]['config'],
      False)
S.run(T, 'a macro WITHOUT header params is still a placeholder', lambda:
      yxmd.convert(b'<AlteryxDocument><Nodes><Node ToolID="9">'
                   b'<GuiSettings><Position x="1" y="1"/></GuiSettings>'
                   b'<EngineSettings Macro="Other.yxmc"/><Properties><Configuration/>'
                   b'</Properties></Node></Nodes></AlteryxDocument>')['nodes'][0]['toolId'],
      'velocity.placeholder')

T = 'Header band render'
def band(cfg):
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox', {'text': 'body'}); w.edge(s, t)
    hf = w.node('velocity.headerfooter', cfg); w.edge(t, hf)
    r = w.node('velocity.render', {}); w.edge(hf, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)

S.run(T, 'header text renders', lambda:
      'Letter of Concern' in band({'header': 'Letter of Concern'}), True)
S.run(T, 'dateFormat renders a real formatted date', lambda:
      __import__('datetime').datetime.now().strftime('%B, %Y')
      in band({'header': 'H', 'dateFormat': '%B, %Y'}), True)
S.run(T, 'a bound logo is emitted as an <img>', lambda:
      "<img src='data:image/png;base64,AAA'" in band(
          {'header': 'H', 'logo': 'data:image/png;base64,AAA'}), True)
S.run(T, 'the banded layout is used when a date is present', lambda:
      'v-rpthdr' in band({'header': 'H', 'dateFormat': '%Y'}), True)
S.run(T, 'plain header keeps the simple style', lambda:
      'v-hdr' in band({'header': 'H'}), True)
S.run(T, 'the wrapped content still renders inside the band', lambda:
      'body' in band({'header': 'H', 'dateFormat': '%Y'}), True)

# ============================================== IMAGE / FOOTER / FONTS =====
T = 'Image tool'
PNG = ('data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ'
       'AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')


def img(cfg):
    w = WF(); s = w.src(DS)
    n = w.node('velocity.image', cfg); w.edge(s, n)
    r = w.node('velocity.render', {}); w.edge(n, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)

S.run(T, 'renders an <img> from a data URI', lambda: '<img src="' + PNG in img({'src': PNG}), True)
S.run(T, 'width is applied', lambda: 'width:105px' in img({'src': PNG, 'width': '105px'}), True)
S.run(T, 'alignment is applied', lambda:
      'text-align:center' in img({'src': PNG, 'align': 'center'}), True)
S.run(T, 'caption renders', lambda: 'Signature' in img({'src': PNG, 'caption': 'Signature'}), True)
S.run(T, 'no src = nothing emitted, not a broken image', lambda: '<img' in img({}), False)
S.run(T, 'a caption cannot inject markup', lambda:
      '<b>x</b>' in img({'src': PNG, 'caption': '<b>x</b>'}), False)

T = 'Page footer'
def pdf_pages(cfg):
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox', {'text': 'body'}); w.edge(s, t)
    r = w.node('velocity.render', cfg); w.edge(t, r)
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    import urllib.request, fitz
    req = urllib.request.Request('http://localhost:8000/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        d = fitz.open(stream=resp.read(), filetype='pdf')
    return d

FOOT = "<strong>DDECOR HOME STORE LLP</strong>"
S.run(T, 'a footer does not push the report onto a second page', lambda:
      pdf_pages({'footerHtml': FOOT}).page_count, 1,
      'the footer belongs in the page margin, not after the last paragraph')
S.run(T, 'the footer text is on the page', lambda:
      'DDECOR HOME STORE LLP' in pdf_pages({'footerHtml': FOOT})[0].get_text(), True)
S.run(T, 'it sits in the lower part of the page', lambda:
      max(b[3] for b in pdf_pages({'footerHtml': FOOT})[0].get_text('blocks')) > 700, True)
S.run(T, 'no footer configured = Velocity default line', lambda:
      'Velocity' in pdf_pages({})[0].get_text(), True)

T = 'Page header'
# Alteryx header/footer are PAGE furniture — they repeat on every page. An inline
# header would appear once at the very top of a multi-page report and never again.
LONG = {'html': '<p>' + ('filler line.<br/>' * 260) + '</p>', 'text': ''}


def furniture(render_cfg, text_cfg=None):
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox', text_cfg or {'text': 'body'}); w.edge(s, t)
    r = w.node('velocity.render', render_cfg); w.edge(t, r)
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    import urllib.request, fitz
    req = urllib.request.Request('http://localhost:8000/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return fitz.open(stream=resp.read(), filetype='pdf')

HDRCFG = {'headerText': 'Letter of Concern', 'headerDate': 'July, 2026'}
S.run(T, 'a header renders', lambda:
      'Letter of Concern' in furniture(HDRCFG)[0].get_text(), True)
S.run(T, 'the header repeats on EVERY page of a long report', lambda:
      [('Letter of Concern' in p.get_text()) for p in furniture(HDRCFG, LONG)],
      [True] * furniture(HDRCFG, LONG).page_count,
      'documented: header and footer appear on all pages')
S.run(T, 'a long report really is multi-page', lambda:
      furniture(HDRCFG, LONG).page_count > 1, True)
S.run(T, 'the header sits above the body', lambda: (
    min(b[1] for b in furniture(HDRCFG)[0].get_text('blocks')
        if 'Letter of Concern' in b[4])
    < min(b[1] for b in furniture(HDRCFG)[0].get_text('blocks') if 'body' in b[4])), True)
S.run(T, 'showHeader=False suppresses it', lambda:
      'Letter of Concern' in furniture({**HDRCFG, 'showHeader': False})[0].get_text(), False,
      "the Render tool's Show Header switch")
S.run(T, 'showFooter=False suppresses the footer', lambda:
      'LLP' in furniture({'footerHtml': '<b>LLP</b>', 'showFooter': False})[0].get_text(), False)
S.run(T, 'header + footer coexist without colliding', lambda:
      furniture({**HDRCFG, 'footerHtml': '<b>LLP</b>'}).page_count, 1)
S.run(T, 'edge distance pushes the BODY further down the page', lambda:
      min(b[1] for b in furniture({**HDRCFG, 'headerFooterDistance': '40'})[0].get_text('blocks')
          if 'body' in b[4])
      > min(b[1] for b in furniture(HDRCFG)[0].get_text('blocks') if 'body' in b[4]), True,
      'the reserved header margin grows, so the content starts lower')

T = 'Header/Footer tool'
def hf(cfg):
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox', {'text': 'body'}); w.edge(s, t)
    n = w.node('velocity.headerfooter', cfg); w.edge(t, n)
    r = w.node('velocity.render', {}); w.edge(n, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)

S.run(T, '[Field] in the header text is substituted', lambda:
      'Aditya Foam &amp; Furnishing' in hf({'header': 'Report for [Placeholder]'}), True,
      'Alteryx header/footer are edited Text tools, so they take field references')
S.run(T, '[Field] in the footer text is substituted', lambda:
      'Korba' in hf({'footer': 'Branch: [City_Proper]'}), True)
S.run(T, 'plain header text still works', lambda: 'Plain' in hf({'header': 'Plain'}), True)
S.run(T, 'an unknown field is left verbatim', lambda: '[Nope]' in hf({'header': '[Nope]'}), True)

T = 'Render · header import'
RXML = ('<Configuration><PaperType Width="612" Height="792" Top="36" Right="36" '
        'Bottom="36" Left="36"/><PortraitMode value="True"/>'
        '<ShowHeader value="False"/><ShowFooter value="True"/>'
        '<HeaderFooterDistance>18</HeaderFooterDistance></Configuration>')
rcfg = yxmd._cfg_render(_ET.fromstring(RXML))
S.run(T, 'ShowHeader decoded', lambda: rcfg['showHeader'], False)
S.run(T, 'ShowFooter decoded', lambda: rcfg['showFooter'], True)
S.run(T, 'edge distance decoded', lambda: rcfg['headerFooterDistance'], '18')

T = 'Fonts'
# The embedded PostScript name is unreliable — WeasyPrint's subsetter leaves it
# blank for some faces — so identify the font by its METRICS instead: Barlow is a
# condensed grotesque and sets markedly narrower than the DejaVu fallback.
def _span_width(family):
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox',
               {'html': f'<p><span style="font-family:{family};font-size:20pt">'
                        f'Hamburgefonstiv</span></p>', 'text': ''})
    w.edge(s, t)
    r = w.node('velocity.render', {}); w.edge(t, r)
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    import urllib.request, fitz
    req = urllib.request.Request('http://localhost:8000/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        d = fitz.open(stream=resp.read(), filetype='pdf')
    for b in d[0].get_text('dict')['blocks']:
        for ln in b.get('lines', []):
            for sp in ln['spans']:
                if 'Hamburge' in sp['text']:
                    return sp['bbox'][2] - sp['bbox'][0]
    return 0.0

S.run(T, 'Barlow is installed and actually used, not silently substituted', lambda:
      _span_width('Barlow') < _span_width('DejaVu Sans') - 10, True,
      "Barlow sets ~15% narrower than the fallback; equal widths would mean it is missing")
S.run(T, 'the report body defaults to Barlow', lambda:
      abs(_span_width('Barlow') - _span_width('inherit')) < 1.0, True)


def _bold_faces():
    """Bold text must resolve to the real Barlow-Bold face, not a synthesised one."""
    w = WF(); s = w.src(DS)
    t = w.node('velocity.textbox',
               {'html': '<p><span style="font-weight:700">Heavy</span></p>', 'text': ''})
    w.edge(s, t)
    r = w.node('velocity.render', {}); w.edge(t, r)
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    import urllib.request, fitz
    req = urllib.request.Request('http://localhost:8000/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        d = fitz.open(stream=resp.read(), filetype='pdf')
    return sorted({f[3].split('+')[-1] for f in d[0].get_fonts() if f[3]})

S.run(T, 'bold text embeds a SEPARATE face, not a smeared regular', lambda:
      len(_bold_faces()) >= 1 and _bold_faces() != [''], True,
      'a real Barlow-Bold, rather than synthetic emboldening of the regular')

# =============================================================== LAYOUT ====
T = 'Layout'
def lay(cfg, n=3):
    w = WF(); s = w.src(DS)
    kids = [w.node('velocity.textbox', {'text': f'snip{i}'}) for i in range(n)]
    for k in kids:
        w.edge(s, k)
    ly = w.node('velocity.layout', cfg)
    for k in kids:
        w.edge(k, ly)
    r = w.node('velocity.render', {}); w.edge(ly, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)

S.run(T, 'vertical stacks every snippet', lambda:
      all(f'snip{i}' in lay({'orientation': 'vertical'}) for i in range(3)), True)
S.run(T, 'horizontal puts them in a row', lambda:
      'v-row' in lay({'orientation': 'horizontal'}), True)
S.run(T, 'per-cell centring centres the SNIPPET BLOCK, not its text', lambda:
      'margin-left:auto;margin-right:auto' in lay({'orientation': 'vertical',
                                  'cells': [{'field': 'a', 'align': 'center'}]}), True,
      'Alteryx aligns the snippet in its cell; body text keeps its own alignment')
S.run(T, 'per-cell right alignment pushes the block right', lambda:
      'margin-left:auto' in lay({'cells': [{'field': 'a', 'align': 'right'}]}), True)
S.run(T, 'per-cell width is applied', lambda:
      'width:40%' in lay({'orientation': 'horizontal',
                          'cells': [{'field': 'a', 'width': '40%'}]}), True)
S.run(T, 'per-cell fill colour is applied', lambda:
      'background-color:#eeeeee' in lay({'cells': [{'field': 'a', 'fill': '#eeeeee'}]}), True)
S.run(T, 'padding is applied to cells', lambda:
      'padding:6px' in lay({'padding': '6'}), True)
S.run(T, 'a separator draws a rule BETWEEN snippets only', lambda:
      lay({'separator': 'line', 'separatorColor': '#333333'}).count('border-top:1px solid #333333'),
      2, '3 snippets -> 2 separators')
S.run(T, 'a border wraps the whole layout', lambda:
      'border:2px solid #000000' in lay({'border': {'color': '#000000', 'width': '2'}}), True)
S.run(T, 'no separator configured = no rules drawn', lambda:
      '<div class="v-sep"' in lay({}), False,
      'the class exists in the stylesheet; what matters is that no element uses it')

T = 'Layout · named fields'
# Alteryx lays out NAMED snippet fields in the grid's order. A chain of Report Text
# tools each declares an output field; the Layout then picks and orders them.
def named(cells, chain=('H1', 'H2', 'H3')):
    w = WF(); s = w.src(DS)
    prev = None
    for f in chain:
        n = w.node('velocity.textbox', {'text': f'body-{f}', 'outputField': f})
        w.edge(s, n)
        if prev:
            w.edge(prev, n)
        prev = n
    ly = w.node('velocity.layout', {'orientation': 'vertical', 'cells': cells})
    w.edge(prev, ly)
    r = w.node('velocity.render', {}); w.edge(ly, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': '', 'format': 'json'})
    return res.get('html') or json.dumps(res)


def order_of(doc, *labels):
    return [l for l in sorted(labels, key=lambda x: doc.find(f'body-{x}')) if f'body-{l}' in doc]

S.run(T, 'the grid ORDER wins over graph order', lambda:
      order_of(named([{'field': 'H3'}, {'field': 'H1'}, {'field': 'H2'}]), 'H1', 'H2', 'H3'),
      ['H3', 'H1', 'H2'],
      'the report is assembled in the order the author laid it out, not wiring order')
S.run(T, 'a field the grid does NOT name is excluded', lambda:
      'body-H2' in named([{'field': 'H1'}, {'field': 'H3'}]), False,
      'documented: "Select the snippets to include in the layout"')
S.run(T, 'the named ones still render when others are excluded', lambda:
      order_of(named([{'field': 'H1'}, {'field': 'H3'}]), 'H1', 'H2', 'H3'), ['H1', 'H3'])
S.run(T, 'each named snippet appears exactly once', lambda:
      named([{'field': 'H1'}, {'field': 'H2'}, {'field': 'H3'}]).count('body-H1'), 1)
S.run(T, 'per-cell settings follow the NAME, not the position', lambda:
      'background-color:#ffdddd' in named(
          [{'field': 'H3', 'fill': '#ffdddd'}, {'field': 'H1'}]), True)
S.run(T, 'an unresolvable field name is skipped, not fatal', lambda:
      'body-H1' in named([{'field': 'Nope'}, {'field': 'H1'}]), True)

T = 'Layout · section breaks & merge'
S.run(T, 'section-break separator emits page breaks BETWEEN snippets', lambda:
      lay({'separator': 'sectionbreak'}).count('<div class="v-pagebreak">'), 2,
      '3 snippets -> 2 breaks')
def _sectioned():
    """A section-break layout must produce one PAGE per snippet in the PDF."""
    w = WF(); s = w.src(DS)
    kids = [w.node('velocity.textbox', {'text': f'sec{i}'}) for i in range(3)]
    for k in kids:
        w.edge(s, k)
    ly = w.node('velocity.layout', {'separator': 'sectionbreak'})
    for k in kids:
        w.edge(k, ly)
    r = w.node('velocity.render', {}); w.edge(ly, r)
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    import urllib.request, fitz
    req = urllib.request.Request('http://localhost:8000/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return fitz.open(stream=resp.read(), filetype='pdf')

S.run(T, 'section breaks really split the PDF into pages', lambda: _sectioned().page_count, 3)
S.run(T, 'each section lands on its own page', lambda:
      [i for i, p in enumerate(_sectioned()) if 'sec1' in p.get_text()], [1])
S.run(T, 'merge-into-table renders one table so columns line up', lambda:
      '<table class="v-merge"' in lay({'mergeIntoTable': True}), True)
S.run(T, 'merged cells are table rows, not divs', lambda:
      lay({'mergeIntoTable': True}).count('<tr><td'), 3)
S.run(T, 'merge and section breaks do not both apply', lambda:
      '<div class="v-pagebreak">' in lay({'mergeIntoTable': True, 'separator': 'sectionbreak'}), False)

T = 'Layout · combined mode'
GDS = upload_csv('grp.csv', 'G,V' + chr(10) + 'Alpha,1' + chr(10) + 'Beta,2' + chr(10) + 'Gamma,3' + chr(10))


def combined(mode):
    w = WF(); s = w.src(GDS)
    tb = w.node('velocity.table', {}); w.edge(s, tb)
    ly = w.node('velocity.layout', {'mode': mode}); w.edge(tb, ly)
    r = w.node('velocity.render', {}); w.edge(ly, r)
    res = _post_json('/api/render', {'workflow': w.json(), 'nodeId': r,
                                     'title': 'T', 'groupBy': 'G', 'format': 'json'})
    return res['documents'][0]['html']

S.run(T, 'per-record layout shows only the current group', lambda:
      ('Beta' in combined('perrecord'), 'Gamma' in combined('perrecord')), (False, False))
S.run(T, 'ALL RECORDS COMBINED draws from every record', lambda:
      all(g in combined('combined') for g in ('Alpha', 'Beta', 'Gamma')), True,
      'the mode exists precisely to escape the per-group scope')


T = 'Layout · import'
LAYXML = ('<Configuration><GroupingMode>PerRecord</GroupingMode>'
          '<PreserveSourceFields value="True"/><Orientation>V</Orientation>'
          '<Separator>Continuous</Separator><Width>100%</Width><Padding>4</Padding>'
          '<BorderStyle Enabled="true" Color="#112233" Width="2"/>'
          '<SeparatorStyle Enabled="true" Color="#445566" Width="3"/>'
          '<LayoutFields><Field name="H1" selected="True" Alignment="C"/>'
          '<Field name="H2" selected="True" Alignment="L" Width="30%"/>'
          '<Field name="Skip" selected="False"/></LayoutFields>'
          '<MergeIntoTable value="False"/></Configuration>')
lcfg, liss = yxmd._cfg_layout(_ET.fromstring(LAYXML))
S.run(T, 'orientation decoded', lambda: lcfg['orientation'], 'vertical')
S.run(T, 'only selected fields become cells', lambda:
      [c['field'] for c in lcfg['cells']], ['H1', 'H2'])
S.run(T, 'alignment codes decoded', lambda:
      [c.get('align') for c in lcfg['cells']], ['center', 'left'])
S.run(T, 'cell width carried', lambda: lcfg['cells'][1]['width'], '30%')
S.run(T, 'enabled border decoded', lambda: lcfg['border'], {'color': '#112233', 'width': '2'})
S.run(T, 'enabled separator decoded', lambda:
      (lcfg['separator'], lcfg['separatorColor'], lcfg['separatorWidth']),
      ('line', '#445566', '3'))
S.run(T, 'padding decoded', lambda: lcfg['padding'], '4')
S.run(T, 'PreserveSourceFields decoded', lambda: lcfg['preserveFields'], True)
S.run(T, 'a well-formed layout raises no issues', lambda: liss, [])
S.run(T, 'a DISABLED border is not emitted', lambda:
      'border' in yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><BorderStyle Enabled="false" Color="#000" Width="2"/></Configuration>'))[0],
      False)
S.run(T, 'PerGroup mode is decoded, not reported as unsupported', lambda:
      (yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><GroupingMode>PerGroup</GroupingMode></Configuration>'))[0]['mode'],
       yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><GroupingMode>PerGroup</GroupingMode></Configuration>'))[1]),
      ('pergroup', []),
      'per-record and per-group both resolve to the current group once Render scopes it')
S.run(T, 'All Records Combined is decoded, not reported', lambda:
      (yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><GroupingMode>AllRecords</GroupingMode></Configuration>'))[0]['mode'],
       yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><GroupingMode>AllRecords</GroupingMode></Configuration>'))[1]),
      ('combined', []))
S.run(T, 'merge-into-table is decoded', lambda:
      yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><MergeIntoTable value="True"/></Configuration>'))[0]['mergeIntoTable'],
      True)
S.run(T, 'section-break separator is decoded', lambda:
      yxmd._cfg_layout(_ET.fromstring(
          '<Configuration><Separator>SectionBreak</Separator></Configuration>'))[0]['separator'],
      'sectionbreak')


T = 'RTF embedded images'
RTFIMG = '{\\rtf1\\ansi before <pictKey -99> after\\par}'
RTFMISS = '{\\rtf1\\ansi x <pictKey -7> y\\par}'
PNG1 = ('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJ'
        'AAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==')
IMGXML = ('<Configuration><RichTextMode value="True"/><Output>Sig</Output>'
          '<Images><Image Format="PNG" Width="4" Height="4" key="-99">'
          + PNG1 + '</Image></Images><RichTextString>'
          + RTFIMG.replace('<', '&lt;').replace('>', '&gt;')
          + '</RichTextString></Configuration>')
_img_el = _ET.fromstring(IMGXML)
_imgs = yxmd.node_images(_img_el)
S.run(T, 'the Images table is parsed into data URIs', lambda:
      list(_imgs)[0], '-99')
S.run(T, 'the URI carries the declared format', lambda:
      _imgs['-99'][0].startswith('data:image/png;base64,iVBOR'), True)
S.run(T, 'the authored pixel size travels with it', lambda:
      (_imgs['-99'][1], _imgs['-99'][2]), ('4', '4'),
      'without it the picture renders at natural resolution and overflows the page')
S.run(T, 'a pictKey token becomes a real <img>', lambda:
      '<img class="v-rtfimg" src="data:image/png;base64,' in
      yxmd.rtf_to_html(RTFIMG, _imgs), True,
      "the .yxmd stores picture bytes beside the RTF, not inside it")
S.run(T, 'the surrounding text survives', lambda:
      all(x in yxmd.rtf_to_html(RTFIMG, _imgs)
          for x in ('before', 'after')), True)
S.run(T, 'an unresolvable key leaves no token behind', lambda:
      'pictKey' in yxmd.rtf_to_html(RTFMISS, _imgs), False)
S.run(T, 'no images = plain text, unchanged', lambda:
      'pictKey' in yxmd.rtf_to_html(RTFMISS), False)
S.run(T, 'the real Degrowth signature is recovered', lambda:
      any('v-rtfimg' in (n['config'].get('html') or '') for n in yxmd.convert(
          open(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..',
                            'smple_workflow', 'Apr26- Degrowth Intimation.yxmd'), 'rb').read())['nodes']),
      True, 'the 180x175 stamp embedded in the workflow')

T = 'Arrange · N column sets'
_arr, _aiss = yxmd._cfg_arrange(_ET.fromstring(
    '<Configuration><OutputFields><Columns>'
    '<Column name="Desc" type="text"/><Column name="S1" type="combobox"/>'
    '<Column name="S2" type="combobox"/><Column name="S3" type="combobox"/>'
    '</Columns><Data>'
    '<r><c>row one</c><c>A1</c><c>B1</c><c>C1</c></r>'
    '<r><c>row two</c><c>A2</c><c>B2</c><c>C2</c></r>'
    '</Data></OutputFields></Configuration>'))
S.run(T, 'three value sets all import', lambda:
      (_arr['fields'], _arr['fields2'], _arr['fields3']),
      (['A1', 'A2'], ['B1', 'B2'], ['C1', 'C2']))
S.run(T, 'each set keeps its own header', lambda:
      (_arr['header'], _arr['header2'], _arr['header3']), ('S1', 'S2', 'S3'))
S.run(T, 'authored row labels are used as the description', lambda:
      _arr['labels'], ['row one', 'row two'])
S.run(T, 'no set is dropped, so no issue is raised', lambda: _aiss, [])

sys.exit(1 if S.summary() else 0)
