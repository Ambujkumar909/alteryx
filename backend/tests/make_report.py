"""Rebuild the D'Decor 'Letter of Concern' in Velocity and render it to PDF.

This is the visual parity check for the reporting chain: the same letter as
`smple_workflow/Aditya Foam & Furnishing      Degrowth Intimation.pdf`, built
from a sample dataset through Velocity's own tools — Report Text (RTF-derived
rich runs), Table, Image, Header/Footer, Layout, Render.

The logo and signature are the ones lifted out of the Alteryx PDF itself
(`frontend/public/assets/`), so the artwork is identical rather than
approximated.

    python backend/tests/make_report.py [outdir]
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


# --------------------------------------------------------------- dataset ----
# One row per table line; the letter's own fields repeat so any row can supply
# the [Field] substitutions, exactly as Alteryx's per-record model works.
LETTER = (
    'Placeholder,City_Proper,Subscription,Period,Year so far,Fabric + FabriCare Sale\n'
    '"Aditya Foam & Furnishing",Korba,HI,"April - 30, June, 2026","April to June, 2025","281,623"\n'
    '"Aditya Foam & Furnishing",Korba,HI,"April - 30, June, 2026","April to June, 2026","68,581"\n'
    '"Aditya Foam & Furnishing",Korba,HI,"April - 30, June, 2026","Change from Last Year",-76%\n'
)

# ------------------------------------------------------- report text (RTF) ---
# Written as RTF so the run formatting travels through the same importer path a
# real .yxmd takes — this is not a hand-authored HTML shortcut.
F = r"{\rtf1\ansi\ansicpg1252\deff0{\fonttbl{\f0\fnil\fcharset0 Barlow;}}"
H1 = F + r"\viewkind4\uc1\pard\ul\b\i\f0\fs40 [Placeholder:A], [City_Proper:A]\ulnone\b0\i0\par}"
H2 = F + r"\pard\f0\fs28 Degrowth Intimation\par}"
H3 = F + r"\pard\f0\fs20 [Period:A]\par Book Package: [Subscription:A]\par}"
BODY = F + (
    r"\pard\f0\fs20 We value the long-standing relationship we share with you and sincerely "
    r"appreciate your association with the D\'92Decor family.\par "
    r"However, it has come to our attention that, [Placeholder:A] sales performance this year "
    r"has seen a significant decline. Please find below your performance in the Fresh Fabric "
    r"Business for reference:\par}")
AFTER = F + (
    r"\pard\f0\fs20 This degrowth is a matter of genuine concern and needs immediate attention. "
    r"However, with timely collaboration and the right interventions, we are confident that this "
    r"situation can be turned around.\par "
    r"We are here to support you. Please feel free to reach out for any discussion, assistance, "
    r"or strategy planning that could help revive growth and restore momentum.\par "
    r"Let\'92s work together to regain the positive trajectory that you\'92ve shown in the past.\par "
    r"Kindly treat this as urgent and important.\par Best regards,\par Manik Khosla\par "
    r"Assistant Vice President - India Sales (B2B)\par D\'92Decor Home Fabrics Pvt Ltd\par "
    r"Mobile: +91 981031 9347\par}")
SIGNOFF = F + r"\pard\f0\fs20 ----------------------------------------\par Stay Safe. Live Beautiful!\par}"

FOOTER = (
    "<strong>DDECOR HOME STORE LLP</strong><br/>"
    "<span style='color:#777'>1401A, Solitaire Corporate Park, S-14, 167 Guru Hargovindji Marg, "
    "Andheri - Ghatkopar Link Road, Chakala, Andheri East, Mumbai 400093, Tel No: 022-40082000 l "
    "</span><span style='color:#1a4fbf'>hi-sales@ddecor.com</span>")


def rtf(src: str) -> dict:
    """Same conversion an imported Report Text goes through."""
    return {'text': yxmd.rtf_to_text(src), 'html': yxmd.rtf_to_html(src)}


def build() -> bytes:
    ds = upload_csv('degrowth-letter.csv', LETTER)
    w = WF()
    src = w.src(ds)

    texts = [w.node('velocity.textbox', rtf(t)) for t in (H1, H2, H3, BODY)]
    for n in texts:
        w.edge(src, n)

    table = w.node('velocity.table', {
        'columns': [{'field': 'Year so far', 'align': 'center'},
                    {'field': 'Fabric + FabriCare Sale', 'align': 'center'}],
        'rules': [{'name': 'Change red', 'field': 'Fabric + FabriCare Sale', 'test': 'when',
                   'var': 'Year so far', 'op': '==', 'const': 'Change from Last Year',
                   'scope': 'data', 'style': {'css': 'color: red;'}}],
    })
    w.edge(src, table)

    tail = [w.node('velocity.textbox', rtf(AFTER))]
    sign = w.node('velocity.image', {'src': data_uri('signature.png'), 'width': '105px'})
    tail.append(sign)
    tail.append(w.node('velocity.textbox', rtf(SIGNOFF)))
    for n in tail:
        w.edge(src, n)

    layout = w.node('velocity.layout', {'orientation': 'vertical'})
    for n in [*texts, table, *tail]:
        w.edge(n, layout)

    render = w.node('velocity.render', {
        'paperWidth': '612', 'paperHeight': '792',
        'marginTop': '36', 'marginRight': '36', 'marginBottom': '36', 'marginLeft': '36',
        'headerText': 'Letter of Concern',
        'headerDate': 'July, 2026',
        'headerLogo': data_uri('ddecor-logo.png'),
        'footerHtml': FOOTER,
    })
    w.edge(layout, render)

    body = json.dumps({'workflow': w.json(), 'nodeId': render,
                       'title': 'Letter of Concern', 'groupBy': '', 'format': 'pdf'}).encode()
    req = urllib.request.Request(API + '/api/render', data=body,
                                 headers={'Content-Type': 'application/json'})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.read()


if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    pdf = build()
    path = os.path.join(OUT, 'letter-of-concern.pdf')
    with open(path, 'wb') as fh:
        fh.write(pdf)
    print(f'wrote {path}  ({len(pdf):,} bytes)')
    try:
        import fitz
        d = fitz.open(path)
        print(f'  {d.page_count} page(s), {d[0].rect.width:g}x{d[0].rect.height:g}pt')
        print('  fonts:', sorted({f[3].split("+")[-1] for f in d[0].get_fonts()}))
        png = os.path.join(OUT, 'letter-of-concern.png')
        d[0].get_pixmap(dpi=110).save(png)
        print(f'  preview {png}')
    except ImportError:
        pass
