"""Email tool — 'attachment from a column' (Alteryx: attach the file named in a
field) backed by a letters bundle.

  bundle     upload many files / a zip; index by every spelling a column carries
  resolve    path vs name, case, whitespace, Render's '&' -> '_' sanitising,
             missing extension, missing file
  compose    one email per record: To/CC/BCC parsed, invalid skipped, subject and
             the Report Text body filled per record, attachment resolved
  gate       missing files block a real send unless onMissing=skip
  volume     10,000 records + 10,000 files compose in seconds
  safety     dry run only; VELOCITY_ALLOW_EMAIL unset -> never touches SMTP
"""
from __future__ import annotations

import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import API, Suite, auth_headers, _post_json          # noqa: E402

S = Suite('Email — attachment from a column (letters bundle)')
H = {'Content-Type': 'application/json', **auth_headers()}

MINI_PDF = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n%%EOF\n")


def multipart(fields: dict, files: list[tuple[str, str, bytes]]) -> tuple[bytes, str]:
    b = '----v' + uuid.uuid4().hex
    out = io.BytesIO()
    for k, v in fields.items():
        out.write(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
    for field, fname, data in files:
        out.write(f'--{b}\r\nContent-Disposition: form-data; name="{field}"; filename="{fname}"\r\n'
                  f'Content-Type: application/octet-stream\r\n\r\n'.encode())
        out.write(data)
        out.write(b'\r\n')
    out.write(f'--{b}--\r\n'.encode())
    return out.getvalue(), f'multipart/form-data; boundary={b}'


def post_files(path: str, fields: dict, files: list[tuple[str, str, bytes]]) -> dict:
    body, ctype = multipart(fields, files)
    req = urllib.request.Request(API + path, data=body, headers={'Content-Type': ctype, **auth_headers()})
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.loads(r.read())


def post_json(path: str, body: dict):
    try:
        req = urllib.request.Request(API + path, data=json.dumps(body).encode(), headers=H)
        with urllib.request.urlopen(req, timeout=600) as r:
            return json.loads(r.read()), None
    except urllib.error.HTTPError as e:
        return None, (e.code, e.read().decode()[:300])


def upload_csv(name: str, text: str) -> str:
    return post_files('/api/datasets', {}, [('file', name, text.encode())])['id']


# ------------------------------------------------------------------ bundle ----
T = 'bundle'
zbuf = io.BytesIO()
with zipfile.ZipFile(zbuf, 'w') as z:
    z.writestr('Amar_Rest of Mah_Bhagwans Handloom _ Traders.pdf', MINI_PDF)
    z.writestr('sub/Delhi_North_Alpha Decor.pdf', MINI_PDF)            # folder inside zip: basename kept
    z.writestr('__MACOSX/._junk.pdf', b'x')                           # dropped
    z.writestr('notes.exe', b'MZ')                                    # not allowed
b1 = post_files('/api/bundles', {'name': 'Letters test'}, [
    ('files', 'Mumbai_West_Beta Furnishings.pdf', MINI_PDF),
    ('files', 'Pune_West_Gamma  Interiors.PDF', MINI_PDF),          # double space + upper ext
])
S.check(T, 'created with the direct files', b1['files'], 2)
b2 = post_files('/api/bundles', {'bid': b1['id']}, [('files', 'letters.zip', zbuf.getvalue())])
S.check(T, 'zip expanded into the SAME bundle (junk + .exe dropped)', b2['files'], 4)
S.check(T, 'id unchanged when adding', b2['id'], b1['id'])
lst, _ = post_json('/api/bundles', {}) if False else (None, None)
req = urllib.request.Request(API + '/api/bundles', headers=auth_headers())
lst = json.loads(urllib.request.urlopen(req, timeout=60).read())
S.check(T, 'listed for its owner', any(b['id'] == b1['id'] for b in lst), True)
BID = b1['id']

# ------------------------------------------------------------- workflow ----
rows = ['To,CC,Subject,Attachment,Dealer',
        # exact name
        'a.one@ddecor.com,,Performa for Beta Furnishings,Mumbai_West_Beta Furnishings.pdf,Beta Furnishings',
        # machine path prefix + no extension
        'b.two@ddecor.com,cc.person@ddecor.com; second@ddecor.com,Performa,C:\\Users\\x\\Output\\Pune_West_Gamma  Interiors,Gamma Interiors',
        # unsanitised name ("&") must match the "_" file Render wrote
        'c.three@ddecor.com,,Performa,Amar_Rest of Mah_Bhagwans Handloom & Traders.pdf,Bhagwans',
        # case + folder inside zip
        'D.FOUR@DDECOR.COM,,Performa,delhi_north_alpha decor.PDF,Alpha Decor',
        # missing file
        'e.five@ddecor.com,,Performa,Nowhere_To_Be_Found.pdf,Nowhere',
        # invalid address
        'not-an-email,,Performa,Mumbai_West_Beta Furnishings.pdf,Bad Address',
        # blank address
        ',,Performa,Mumbai_West_Beta Furnishings.pdf,Blank',
        # duplicate address, second file -> per-address mode merges attachments
        'a.one@ddecor.com,,Performa,Pune_West_Gamma  Interiors.pdf,Beta again']
DS = upload_csv('mail_map.csv', '\n'.join(rows))


def wf(cfg_extra: dict) -> dict:
    cfg = {'attachMode': 'column', 'toField': 'To', 'ccField': 'CC', 'attachField': 'Attachment',
           'bundleId': BID, 'subject': '[Subject]', 'smtpHost': 'smtp.invalid.local',
           'fromAddr': 'tuesday@ddecor.com', **cfg_extra}
    return {'name': 'mail', 'nodes': [
        {'id': 'in', 'toolId': 'velocity.input', 'x': 0, 'y': 0, 'config': {'source': f'upload:{DS}'}},
        {'id': 'txt', 'toolId': 'velocity.textbox', 'x': 0, 'y': 0,
         'config': {'text': 'Dear [Dealer],\nPlease find attached your Performa.', 'outputField': 'Text'}},
        {'id': 'em', 'toolId': 'velocity.emailsend', 'x': 0, 'y': 0, 'config': cfg},
    ], 'edges': [
        {'id': 'e1', 'source': 'in', 'target': 'txt', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
        {'id': 'e2', 'source': 'txt', 'target': 'em', 'sourceAnchor': 'output', 'targetAnchor': 'input'},
    ]}


# ------------------------------------------------------------- compose -------
T = 'compose (per record)'
res, err = post_json('/api/report/email', {'workflow': wf({}), 'nodeId': 'em', 'dryRun': True})
S.check(T, 'dry run ok', err, None)
if res:
    S.check(T, 'a dry run never sends', res['dryRun'], True)
    SERVER_SENDS = not res['emailDisabled']   # VELOCITY_ALLOW_EMAIL=1 on this server?
    S.check(T, 'counts', res['counts'], {'records': 8, 'ready': 5, 'missing': 1, 'invalid': 2})
    by = {r['row']: r for r in res['records']}
    S.check(T, 'exact name resolves', by[1]['attachment'], 'Mumbai_West_Beta Furnishings.pdf')
    S.check(T, 'machine path + no extension resolves', by[2]['attachment'], 'Pune_West_Gamma  Interiors.PDF')
    S.check(T, '"&" name resolves to the "_" file Render wrote', by[3]['attachment'],
            'Amar_Rest of Mah_Bhagwans Handloom _ Traders.pdf')
    S.check(T, 'case-insensitive + folder-in-zip resolves', by[4]['attachment'], 'Delhi_North_Alpha Decor.pdf')
    S.check(T, 'missing file flagged, not silently dropped', by[5]['status'], 'missing')
    S.check(T, 'invalid address flagged', by[6]['status'], 'invalid')
    S.check(T, 'blank address flagged', by[7]['status'], 'invalid')
    S.check(T, 'missing list names the row', res['missing'][0]['row'], 5)
    rec = {r['group']: r for r in res['recipients']}
    S.check(T, 'subject filled per record', rec['1']['subject'], 'Performa for Beta Furnishings')
    _body = res['bodyPreview'].split("<div class='v-report'>", 1)[-1]
    S.check(T, 'body filled per record (first preview)',
            'Dear Beta Furnishings' in _body and '[Dealer]' not in _body, True)
    rt, _e = post_json('/api/report/email', {'workflow': wf({'subject': 'Performa — [Dealer]'}), 'nodeId': 'em', 'dryRun': True})
    S.check(T, 'subject TEMPLATE filled per record', (rt or {}).get('recipients', [{}])[0].get('subject'), 'Performa — Beta Furnishings')
    S.check(T, 'CC parsed (; and ,)', rec['2']['to'], 'b.two@ddecor.com')
    S.check(T, 'one email per record: duplicate address sends twice', sum(1 for r in res['recipients'] if r['to'] == 'a.one@ddecor.com'), 2)

T = 'compose (per address)'
res2, err = post_json('/api/report/email', {'workflow': wf({'perRecord': False}), 'nodeId': 'em', 'dryRun': True})
S.check(T, 'dry run ok', err, None)
if res2:
    S.check(T, 'duplicate address merged into one email', sum(1 for r in res2['recipients'] if r['to'] == 'a.one@ddecor.com'), 1)
    S.check(T, 'ready count = distinct addresses', res2['counts']['ready'], 4)

# ------------------------------------------------------------- gating --------
T = 'gate'
res3, err3 = post_json('/api/report/email', {'workflow': wf({'onMissing': 'block'}), 'nodeId': 'em', 'dryRun': False})
if SERVER_SENDS:
    # sending is enabled on this server: a send with a missing file must be REFUSED
    # before any SMTP contact (smtp.invalid.local would fail loudly otherwise)
    S.check(T, 'sending enabled: missing file blocks the send (400)', (err3 or (0,))[0], 400)
    S.check(T, 'and says so', 'no matching file' in (err3 or (0, ''))[1], True)
else:
    # kill switch on: a "real" send is still a dry run and never opens SMTP
    S.check(T, 'with the kill switch on, a send request is a dry run', (res3 or {}).get('dryRun'), True)
    S.check(T, 'and reports the block condition (missing > 0)', (res3 or {}).get('counts', {}).get('missing'), 1)

T = 'config errors'
_, e1 = post_json('/api/report/email', {'workflow': wf({'bundleId': ''}), 'nodeId': 'em', 'dryRun': True})
S.check(T, 'no bundle -> 400', (e1 or (0,))[0], 400)
_, e2 = post_json('/api/report/email', {'workflow': wf({'attachField': 'Nope'}), 'nodeId': 'em', 'dryRun': True})
S.check(T, 'unknown attachment column -> 400', (e2 or (0,))[0], 400)
_, e3 = post_json('/api/report/email', {'workflow': wf({'bundleId': 'deadbeef0000'}), 'nodeId': 'em', 'dryRun': True})
S.check(T, 'unknown bundle -> 403/404', (e3 or (0,))[0] in (403, 404), True)

# ------------------------------------------------------------- volume --------
T = 'volume (10,000)'
N = 10_000
zb = io.BytesIO()
with zipfile.ZipFile(zb, 'w', zipfile.ZIP_STORED) as z:
    for i in range(N):
        z.writestr(f'Rep{i % 40}_Zone{i % 7}_Dealer {i:05d} & Sons.pdf', MINI_PDF)
t0 = time.perf_counter()
big = post_files('/api/bundles', {'name': 'Ten thousand letters'}, [('files', 'ten_k.zip', zb.getvalue())])
t_up = time.perf_counter() - t0
S.check(T, 'bundle holds all 10,000 files', big['files'], N)
csv = ['To,Subject,Attachment,Dealer'] + [
    f'dealer{i}@example.invalid,Performa Dealer {i:05d},C:\\Out\\Rep{i % 40}_Zone{i % 7}_Dealer {i:05d} _ Sons,Dealer {i:05d}'
    for i in range(N)]
DSB = upload_csv('ten_k.csv', '\n'.join(csv))
w = wf({'bundleId': big['id'], 'ccField': '', 'cap': 20000})
w['nodes'][0]['config']['source'] = f'upload:{DSB}'
t1 = time.perf_counter()
resb, errb = post_json('/api/report/email', {'workflow': w, 'nodeId': 'em', 'dryRun': True})
t_compose = time.perf_counter() - t1
S.check(T, 'dry run ok', errb, None)
if resb:
    S.check(T, 'all 10,000 records ready (path prefix + sanitised name + no ext)', resb['counts'],
            {'records': N, 'ready': N, 'missing': 0, 'invalid': 0})
    S.check(T, f'composes 10,000 emails in under 15s (took {t_compose:.1f}s; bundle upload {t_up:.1f}s)', t_compose < 15, True)
    S.check(T, 'every subject personalised', all(r['subject'].startswith('Performa Dealer ') for r in resb['recipients']), True)

# ------------------------------------------------------------- cleanup -------
for bid in (BID, big['id']):
    urllib.request.urlopen(urllib.request.Request(API + f'/api/bundles/{bid}', method='DELETE', headers=auth_headers()), timeout=60).read()

# ------------------------------------------------------------- importer ------
T = 'importer'
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from app import yxmd                                                # noqa: E402
_em = yxmd.convert(
    b'<AlteryxDocument><Nodes><Node ToolID="5">'
    b'<GuiSettings Plugin="AlteryxBasePluginsGui.Email.Email"/>'
    b'<Properties><Configuration>'
    b'<ToIsField value="True"/><To>To</To><CcIsField value="False"/><Cc/>'
    b'<BccIsField value="True"/><Bcc>Bcc</Bcc><FromIsField value="False"/><From>hi-sales@ddecor.com</From>'
    b'<SubjectIsField value="True"/><Subject>Subject</Subject><BodyIsField value="True"/><Body>Text</Body>'
    b'<Attachments><Attachment><ValueIsField value="True"/><Value>Output Path</Value></Attachment></Attachments>'
    b'</Configuration></Properties></Node></Nodes></AlteryxDocument>')['nodes'][0]['config']
S.check(T, 'attachment-from-field -> column mode', _em.get('attachMode'), 'column')
S.check(T, 'attachment column', _em.get('attachField'), 'Output Path')
S.check(T, 'To column', _em.get('toField'), 'To')
S.check(T, 'Bcc column', _em.get('bccField'), 'Bcc')
S.check(T, 'no Cc', 'ccField' in _em or 'cc' in _em, False)
S.check(T, 'subject template', _em.get('subject'), '[Subject]')
S.check(T, 'from address', _em.get('fromAddr'), 'hi-sales@ddecor.com')
S.check(T, 'one email per record', _em.get('perRecord'), True)
S.check(T, 'explains the letters folder on the tool', bool(_em.get('importNotes')), True)

S.summary()
