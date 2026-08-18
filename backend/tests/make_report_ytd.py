"""Rebuild the D'Decor 'Year till Date Report on Sales, Accounts & Service Levels'.

The second reference PDF (`Amar_Rest of Mah_Alankar Mangal Decor Furnishings P..pdf`)
is the harder of the two: two tables with different shapes, a cyan highlight row,
a bold grey Total row, red negative growth, and green "Achieved" cells — i.e. the
whole Table style-rule precedence stack, not just formatting.

    python backend/tests/make_report_ytd.py [outdir]
"""
import base64
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import upload_csv, WF, API           # noqa: E402
from app import yxmd                              # noqa: E402

REPO = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..'))
ASSETS = os.path.join(REPO, 'frontend', 'public', 'assets')
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(REPO, 'build')


def data_uri(name: str) -> str:
    with open(os.path.join(ASSETS, name), 'rb') as fh:
        return 'data:image/png;base64,' + base64.b64encode(fh.read()).decode()


# ---------------------------------------------------------------- datasets ---
SALES = (
    'Category,Last Year,This Year,Growth %\n'
    'Fabric (Regular),359778,344297,-4\nFabriCare,50710,0,-100\n'
    'Roll Module,0,0,0\nMTM,0,0,0\nFur Mkt,0,0,0\n'
    'Fabric (Surplus),0,6870,100\nBed & Bath,58534,0,-100\n'
    'Wallpaper,0,47880,100\nRugs,0,0,0\nBlinds,0,0,0\n'
    'Total,469022,399048,-15\n'
)
ACCOUNTS = (
    'Type (Ageing in Days),0-30,30-60,60-90,>90,Total\n'
    'Outstanding,112321,,,,199951\n'
    'Overdue,,87630,0,0,87630\n'
)
LETTER = (
    'Proper,City,Subscription,Period,FullFY\n'
    '"Alankar Mangal Decor Furnishings P.",Pune,Aura,"April - 30, June, 2026","1,561,635"\n'
)

F = r"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\fnil\fcharset0 Barlow;}}"
H1 = F + r"\viewkind4\uc1\pard\ul\b\i\f0\fs40 [Proper:A], [City:A]\ulnone\b0\i0\par}"
H2 = F + r"\pard\f0\fs28 Home Ideas Summary\par}"
H3 = F + r"\pard\f0\fs20 [Period:A]\par Your Book Package: [Subscription:A]\par}"
SALES_HDR = F + r"\pard\ul\b\f0\fs24 SALES\ulnone\b0\par}"
FY = F + r"\pard\f0\fs18 Full FY25 Sale \par (Fresh + FabriCare + MTM) = [FullFY:A]\par}"
ACCT_HDR = F + r"\pard\ul\b\f0\fs24 ACCOUNTS\ulnone\b0\par}"

FOOTER = (
    "<strong>DDECOR HOME STORE LLP</strong><br/>"
    "<span style='color:#777'>1401A, Solitaire Corporate Park, S-14, 167 Guru Hargovindji Marg, "
    "Andheri - Ghatkopar Link Road, Chakala, Andheri East, Mumbai 400093, Tel No: 022-40082000 l "
    "</span><span style='color:#1a4fbf'>hi-sales@ddecor.com</span>")

# The style rules exactly as node 76 of '1 Click Performa' declares them.
SEMIBOLD = '--Barlow SemiBold'
SALES_RULES = [
    {'name': 'Growth % Rule 1', 'field': 'Growth %', 'test': 'when', 'var': 'Growth %',
     'op': '<', 'const': '0', 'scope': 'data', 'style': {'css': 'color: red;'}},
    {'name': 'Fabric (Regular)', 'row': True, 'test': 'when', 'var': 'Category', 'op': '==',
     'const': 'Fabric (Regular)', 'scope': 'data',
     'style': {'backColor': '#80ffff', 'textColor': '#000000', 'font': SEMIBOLD, 'size': '14'}},
    {'name': 'Total', 'row': True, 'test': 'when', 'var': 'Category', 'op': '==',
     'const': 'Total', 'scope': 'data',
     'style': {'backColor': '#e8e9e8', 'textColor': '#000000', 'font': SEMIBOLD, 'size': '14'}},
]
ACCT_RULES = [
    {'name': 'Total Rule 1', 'field': 'Total', 'test': 'when', 'var': '30-60', 'op': '>',
     'const': '0', 'scope': 'data', 'style': {'css': 'color: red;'}},
]


def rtf(src: str) -> dict:
    return {'text': yxmd.rtf_to_text(src), 'html': yxmd.rtf_to_html(src)}


def build() -> bytes:
    ds_letter = upload_csv('ytd-letter.csv', LETTER)
    ds_sales = upload_csv('ytd-sales.csv', SALES)
    ds_acct = upload_csv('ytd-accounts.csv', ACCOUNTS)

    w = WF()
    letter, sales, acct = w.src(ds_letter), w.src(ds_sales), w.src(ds_acct)

    heads = [w.node('velocity.textbox', rtf(t)) for t in (H1, H2, H3)]
    for n in heads:
        w.edge(letter, n)

    sales_hdr = w.node('velocity.textbox', rtf(SALES_HDR)); w.edge(letter, sales_hdr)
    fy = w.node('velocity.textbox', rtf(FY)); w.edge(letter, fy)
    sales_tbl = w.node('velocity.table', {
        'columns': [{'field': 'Category'},
                    {'field': 'Last Year', 'decimals': 0},
                    {'field': 'This Year', 'decimals': 0},
                    {'field': 'Growth %', 'suffix': '%'}],
        'rules': SALES_RULES})
    w.edge(sales, sales_tbl)

    acct_hdr = w.node('velocity.textbox', rtf(ACCT_HDR)); w.edge(letter, acct_hdr)
    acct_tbl = w.node('velocity.table', {
        'columns': [{'field': 'Type (Ageing in Days)'},
                    {'field': '0-30', 'decimals': 0}, {'field': '30-60', 'decimals': 0},
                    {'field': '60-90', 'decimals': 0}, {'field': '>90', 'decimals': 0},
                    {'field': 'Total', 'decimals': 0}],
        'rules': ACCT_RULES})
    w.edge(acct, acct_tbl)

    layout = w.node('velocity.layout', {'orientation': 'vertical'})
    for n in (*heads, sales_hdr, fy, sales_tbl, acct_hdr, acct_tbl):
        w.edge(n, layout)

    render = w.node('velocity.render', {
        'paperWidth': '612', 'paperHeight': '792',
        'marginTop': '36', 'marginRight': '36', 'marginBottom': '36', 'marginLeft': '36',
        'headerText': 'Year till Date Report on Sales, Accounts & Service Levels',
        'headerDate': 'July, 2026',
        'headerLogo': data_uri('ddecor-logo.png'),
        'footerHtml': FOOTER,
    })
    w.edge(layout, render)

    body = json.dumps({'workflow': w.json(), 'nodeId': render,
                       'title': 'Year till Date Report', 'groupBy': '', 'format': 'pdf'}).encode()
    req = urllib.request.Request(API + '/api/render', data=body,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.read()


if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    pdf = build()
    path = os.path.join(OUT, 'year-till-date.pdf')
    with open(path, 'wb') as fh:
        fh.write(pdf)
    print(f'wrote {path}  ({len(pdf):,} bytes)')
    try:
        import fitz
        d = fitz.open(path)
        print(f'  {d.page_count} page(s), {d[0].rect.width:g}x{d[0].rect.height:g}pt')
        d[0].get_pixmap(dpi=110).save(os.path.join(OUT, 'year-till-date.png'))
    except ImportError:
        pass
