"""Parity suite #2 — Arrange/Transpose/CrossTab + the whole Reporting chain
(Text -> Table -> Layout -> Render -> Email), which is what both Degrowth
workflows are actually built out of.
"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import upload_csv, WF, rows_of, Suite, _post_json
from harness import auth_headers  # noqa: E402

S = Suite('Velocity vs Alteryx — Arrange + Reporting chain')

# Degrowth-letter shape: one row per customer, LY/TY per product category.
PERF = """Customer Id,Proper,City,To,Subscription,Fabric LY,Fabric TY,FabriCare LY,FabriCare TY
C001,Alpha Furnishing,Mumbai,alpha@example.com,Gold,1000,750,200,120
C002,Beta Decor,Pune,beta@example.com,Silver,500,600,100,140
C003,Gamma Retail,Delhi,gamma@example.com,Gold,2000,900,400,150
"""
print('uploading fixture...')
DS = upload_csv('perf.csv', PERF)
print('  ->', DS)


def wf_src(cfg=None):
    w = WF()
    return w, w.src(DS, cfg)


def render(nid, w, **kw):
    body = {'workflow': w.json(), 'nodeId': nid, 'title': kw.pop('title', 'T'),
            'groupBy': kw.pop('groupBy', ''), 'format': kw.pop('format', 'json')}
    return _post_json('/api/render', body)


# ============================================================== ARRANGE ====
# Alteryx Arrange: each input record becomes one output row per row of the
# output grid; key fields repeat; column sets align by index.
T = 'Arrange'
def _arr(cfg):
    w, s = wf_src()
    n = w.node('velocity.arrange', cfg)
    w.edge(s, n)
    return rows_of(w.run(n))

cfg1 = {'keys': ['Proper'], 'fields': ['Fabric LY', 'FabriCare LY'],
        'header': 'Last Year', 'descHeader': 'Category'}
S.run(T, '1 record x 2 grid rows = 2 output rows', lambda: len(_arr(cfg1)), 6,
      '3 input records x 2 column-set rows')
S.run(T, 'key field repeats on every output row', lambda:
      [r['Proper'] for r in _arr(cfg1)][:2], ['Alpha Furnishing', 'Alpha Furnishing'])
S.run(T, 'description column carries the source FIELD NAME', lambda:
      [r['Category'] for r in _arr(cfg1)][:2], ['Fabric LY', 'FabriCare LY'])
S.run(T, 'value column carries the source value', lambda:
      [r['Last Year'] for r in _arr(cfg1)][:2], ['1000', '200'])
S.run(T, 'record order is preserved', lambda:
      [r['Proper'] for r in _arr(cfg1)][::2], ['Alpha Furnishing', 'Beta Decor', 'Gamma Retail'])

cfg2 = {'keys': ['Proper'], 'fields': ['Fabric LY', 'FabriCare LY'], 'header': 'Last Year',
        'fields2': ['Fabric TY', 'FabriCare TY'], 'header2': 'This Year', 'descHeader': 'Category'}
S.run(T, 'second column set aligns by index', lambda:
      [(r['Category'], r['Last Year'], r['This Year']) for r in _arr(cfg2)][:2],
      [('Fabric LY', '1000', '750'), ('FabriCare LY', '200', '120')])
S.run(T, 'two column sets do NOT multiply rows', lambda: len(_arr(cfg2)), 6)
S.run(T, 'descMode=none drops the description column', lambda:
      'Category' in _arr({**cfg2, 'descMode': 'none'})[0], False)

# ============================================================ TRANSPOSE ====
T = 'Transpose'
def _tr(cfg):
    w, s = wf_src()
    n = w.node('velocity.transpose', cfg)
    w.edge(s, n)
    return rows_of(w.run(n))
tcfg = {'keys': ['Proper'], 'data': ['Fabric LY', 'Fabric TY']}
S.run(T, 'emits Name/Value pairs', lambda:
      sorted(_tr(tcfg)[0].keys()), ['Name', 'Proper', 'Value'])
S.run(T, 'one row per key x data column', lambda: len(_tr(tcfg)), 6)
S.run(T, 'Name holds the source column name', lambda:
      sorted({r['Name'] for r in _tr(tcfg)}), ['Fabric LY', 'Fabric TY'])

# ============================================================= CROSSTAB ====
T = 'Cross Tab'
def _ct(cfg):
    w, s = wf_src()
    t = w.node('velocity.transpose', {'keys': ['Proper'], 'data': ['Fabric LY', 'Fabric TY']})
    w.edge(s, t)
    n = w.node('velocity.crosstab', cfg)
    w.edge(t, n)
    return rows_of(w.run(n))
S.run(T, 'round-trips a transpose back to wide', lambda:
      len(_ct({'group': ['Proper'], 'header': 'Name', 'value': 'Value', 'agg': 'first'})), 3)
S.run(T, 'header values become columns', lambda:
      all(k in _ct({'group': ['Proper'], 'header': 'Name', 'value': 'Value', 'agg': 'first'})[0]
          for k in ('Fabric LY', 'Fabric TY')), True)

# ========================================================== REPORT TEXT ====
T = 'Report Text'
def _text(text, with_input=True):
    w, s = wf_src()
    n = w.node('velocity.textbox', {'text': text})
    if with_input:
        w.edge(s, n)
    r = w.node('velocity.render', {})
    w.edge(n, r)
    return render(r, w)

S.run(T, 'static text reaches the rendered report', lambda:
      'Degrowth Intimation' in json.dumps(_text('Degrowth Intimation')), True)
S.run(T, '[Field] placeholder is substituted from record 1', lambda:
      'Alpha Furnishing' in json.dumps(_text('Dear [Proper],')), True,
      'Alteryx Report Text embeds [FieldName] from the incoming record')
S.run(T, 'placeholder + literal text in one string', lambda:
      'Dear Alpha Furnishing, Mumbai' in json.dumps(_text('Dear [Proper], [City]')).replace('\\n', ' '), True)
S.run(T, 'unknown [Field] does not crash the render', lambda:
      isinstance(_text('Hello [NoSuchField]'), dict), True)
S.run(T, 'HTML in the text is escaped, not injected', lambda:
      '<script>' not in json.dumps(_text('<script>x</script>')), True)

# ========================================================= REPORT TABLE ====
T = 'Report Table'
def _table(cfg=None, extra=None):
    w, s = wf_src()
    n = w.node('velocity.table', cfg or {})
    w.edge(s, n)
    r = w.node('velocity.render', extra or {})
    w.edge(n, r)
    return render(r, w)

S.run(T, 'renders a <table>', lambda: '<table' in json.dumps(_table()), True)
S.run(T, 'includes a header row with field names', lambda:
      'Fabric LY' in json.dumps(_table()), True)
S.run(T, 'includes every data row', lambda:
      all(n in json.dumps(_table()) for n in ('Alpha Furnishing', 'Beta Decor', 'Gamma Retail')), True)
S.run(T, 'title is emitted', lambda: 'Performance' in json.dumps(_table({'title': 'Performance'})), True)
S.run(T, 'maxRows caps the table', lambda:
      'Gamma Retail' not in json.dumps(_table({'maxRows': 2})), True)

# ======================================================== REPORT LAYOUT ====
T = 'Report Layout'
def _layout(orientation='vertical'):
    w, s = wf_src()
    t1 = w.node('velocity.textbox', {'text': 'Letter of Concern'})
    t2 = w.node('velocity.table', {})
    w.edge(s, t1); w.edge(s, t2)
    lay = w.node('velocity.layout', {'orientation': orientation})
    w.edge(t1, lay); w.edge(t2, lay)
    r = w.node('velocity.render', {})
    w.edge(lay, r)
    return render(r, w)

S.run(T, 'composes multiple snippets into one document', lambda:
      all(x in json.dumps(_layout()) for x in ('Letter of Concern', '<table')), True)
S.run(T, 'horizontal orientation also renders', lambda:
      'Letter of Concern' in json.dumps(_layout('horizontal')), True)

# ============================================================== RENDER ====
T = 'Render'
S.run(T, 'json format returns a document', lambda:
      isinstance(_table().get('html') or _table().get('documents'), (str, list)), True)

def _grouped():
    w, s = wf_src()
    n = w.node('velocity.table', {})
    w.edge(s, n)
    r = w.node('velocity.render', {})
    w.edge(n, r)
    return render(r, w, groupBy='Proper')
S.run(T, 'group into separate reports = one doc per group', lambda:
      len(_grouped().get('documents', [])), 3,
      "Alteryx 'Group Data Into Separate Reports'")
S.run(T, 'each grouped doc contains only its own group', lambda:
      ('Beta Decor' in json.dumps(_grouped()['documents'][0])), False)

def _pdf():
    w, s = wf_src()
    n = w.node('velocity.table', {})
    w.edge(s, n)
    r = w.node('velocity.render', {})
    w.edge(n, r)
    import urllib.request
    body = json.dumps({'workflow': w.json(), 'nodeId': r, 'title': 'T',
                       'groupBy': '', 'format': 'pdf'}).encode()
    req = urllib.request.Request('http://localhost:8000/api/render', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    with urllib.request.urlopen(req, timeout=180) as resp:
        return resp.read()[:5]
S.run(T, 'PDF output is a real PDF', _pdf, b'%PDF-', 'WeasyPrint path must actually produce a PDF')

# =============================================================== EMAIL ====
T = 'Email'
def _mail(cfg):
    w, s = wf_src()
    t = w.node('velocity.table', {})
    w.edge(s, t)
    e = w.node('velocity.emailsend', cfg)
    w.edge(t, e)
    return _post_json('/api/report/email',
                      {'workflow': w.json(), 'nodeId': e, 'dryRun': True})

base = {'mode': 'pergroup', 'groupBy': 'Proper', 'toField': 'To',
        'subject': 'Degrowth — [Proper]', 'attachReport': True,
        'attachFormat': 'pdf', 'fromAddr': 'hi-sales@ddecor.com'}
S.run(T, 'dry run previews one email per group', lambda:
      _mail(base)['wouldSend'], 3, 'Alteryx mail merge: one email per group')
S.run(T, 'recipient comes from the To FIELD, per group', lambda:
      sorted(m['to'] for m in _mail(base)['recipients']),
      ['alpha@example.com', 'beta@example.com', 'gamma@example.com'])
S.run(T, 'subject [Field] is personalised per group', lambda:
      sorted(m['subject'] for m in _mail(base)['recipients'])[0],
      'Degrowth — Alpha Furnishing')
S.run(T, 'PDF attachment is built per recipient', lambda:
      all(m['attachment'].endswith('.pdf') for m in _mail(base)['recipients']), True)
S.run(T, 'dry run sends NOTHING', lambda:
      _mail(base).get('sent', 0), 0, 'dry-run must never hit SMTP')
S.run(T, 'invalid address is skipped, not sent', lambda:
      isinstance(_mail(base).get('skipped'), list), True)

# KILL SWITCH: even with dryRun=false AND an smtpHost set, the server must NOT
# send while outbound email is disabled (VELOCITY_ALLOW_EMAIL != 1). The .yxmd
# recipient lists are live D'Decor customers — an accidental send is impossible.
def _try_send(cfg):
    w, s = wf_src()
    t = w.node('velocity.table', {})
    w.edge(s, t)
    e = w.node('velocity.emailsend', cfg)
    w.edge(t, e)
    return _post_json('/api/report/email',
                      {'workflow': w.json(), 'nodeId': e, 'dryRun': False})

_hot = {**base, 'smtpHost': 'smtp.example.invalid', 'smtpPort': '25'}
_SENDS = not _mail(base).get('emailDisabled', True)     # VELOCITY_ALLOW_EMAIL=1 on this server?
if not _SENDS:
    S.run(T, 'KILL SWITCH: dryRun=false + smtpHost still does not send', lambda:
          _try_send(_hot).get('dryRun'), True,
          'outbound email is off by default (VELOCITY_ALLOW_EMAIL)')
    S.run(T, 'KILL SWITCH: response flags email disabled', lambda:
          _try_send(_hot).get('emailDisabled'), True)
    S.run(T, 'KILL SWITCH: nothing was sent', lambda:
          _try_send(_hot).get('sent', 0), 0)
else:
    # Sending is switched on for this server: the unresolvable host must fail
    # cleanly at connection time, with nothing sent and a clear message.
    def _hot_err():
        try:
            _try_send(_hot)
            return 'sent?!'
        except Exception as e:  # noqa: BLE001
            return str(e)
    S.run(T, 'SENDING ON: unresolvable SMTP host fails cleanly (400)', lambda:
          '400' in _hot_err() and 'SMTP connection failed' in _hot_err(), True)

# Map a recipient COLUMN in single mode -> one email to everyone in it
# (Alteryx 'email the whole list'), invalid addresses skipped.
T = 'Email · recipient column'
LIST = upload_csv('emaillist.csv',
                  'To,Subject\na@x.invalid,Hi\nb@x.invalid,Hi\na@x.invalid,Hi\nnope,Hi\n')
def _maplist():
    w = WF(); s = w.src(LIST)
    e = w.node('velocity.emailsend', {'mode': 'single', 'toField': 'To', 'subject': 'U'})
    w.edge(s, e)
    return _post_json('/api/report/email', {'workflow': w.json(), 'nodeId': e, 'dryRun': True})
_ml = _maplist()
S.check(T, 'single mode composes ONE email to the whole column', _ml['wouldSend'], 1)
S.check(T, 'every distinct valid address in the column is a recipient',
        sorted(_ml['recipients'][0]['to'].split(', ')),
        ['a@x.invalid', 'b@x.invalid'], 'deduped; invalid "nope" dropped')
S.check(T, 'the invalid address is reported as skipped, not sent',
        bool(_ml.get('skipped')), True)

sys.exit(1 if S.summary() else 0)
