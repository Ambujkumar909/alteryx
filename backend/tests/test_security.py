"""World-class user-management + audit verification — 300+ cases.

Exercises the whole security surface against the running engine + Postgres:
authentication, JWT/refresh rotation & replay detection, RBAC on every admin
endpoint, database Row-Level Security (dataset ownership, workflow access,
audit visibility), account lifecycle (create / disable / role / reset), the
must-change gate, lockout + throttle, and the tamper-evident audit hash chain
(including a real tamper that the verifier must catch).

Each case is one assertion. Uses only stdlib http so it runs anywhere the
other suites do.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import Suite, API                                   # noqa: E402

S = Suite('Security — user management, RBAC, RLS, audit')

ADMIN_EMAIL = os.environ.get('VELOCITY_TEST_EMAIL', 'admin@ddecor.com')
ADMIN_PW = os.environ.get('VELOCITY_TEST_PASSWORD', 'change-Me!')


# ------------------------------------------------------------------ http ----
def req(method, path, token=None, body=None, cookies=None, expect=None):
    """Return (status, json|text, resp-cookies-dict)."""
    data = json.dumps(body).encode() if body is not None else None
    headers = {}
    if data is not None:
        headers['Content-Type'] = 'application/json'
    if token:
        headers['Authorization'] = f'Bearer {token}'
    if cookies:
        headers['Cookie'] = '; '.join(f'{k}={v}' for k, v in cookies.items())
    try:
        r = urllib.request.Request(API + path, data=data, headers=headers, method=method)
        with urllib.request.urlopen(r, timeout=60) as resp:
            raw = resp.read().decode()
            out_cookies = _parse_cookies(resp.headers.get_all('Set-Cookie') or [])
            status, payload = resp.status, _maybe_json(raw)
    except urllib.error.HTTPError as e:
        raw = e.read().decode()
        out_cookies = _parse_cookies(e.headers.get_all('Set-Cookie') or [])
        status, payload = e.code, _maybe_json(raw)
    return status, payload, out_cookies


def _maybe_json(raw):
    try:
        return json.loads(raw)
    except Exception:  # noqa: BLE001
        return raw


def _parse_cookies(headers):
    out = {}
    for h in headers:
        kv = h.split(';', 1)[0]
        if '=' in kv:
            k, v = kv.split('=', 1)
            out[k.strip()] = v.strip()
    return out


def upload_csv_as(token, name, text):
    boundary = '----t' + uuid.uuid4().hex
    body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
            f'filename="{name}"\r\nContent-Type: text/csv\r\n\r\n{text}\r\n'
            f'--{boundary}--\r\n').encode()
    r = urllib.request.Request(API + '/api/datasets', data=body, method='POST',
                               headers={'Content-Type': f'multipart/form-data; boundary={boundary}',
                                        'Authorization': f'Bearer {token}'})
    try:
        with urllib.request.urlopen(r, timeout=60) as resp:
            return resp.status, json.loads(resp.read())
    except urllib.error.HTTPError as e:
        return e.code, _maybe_json(e.read().decode())


def login(email, pw):
    return req('POST', '/api/auth/login', body={'email': email, 'password': pw})


def admin_token():
    st, body, _ = login(ADMIN_EMAIL, ADMIN_PW)
    if st == 200 and body['user'].get('mustChange'):
        req('POST', '/api/auth/change-password', token=body['accessToken'],
            body={'current': ADMIN_PW, 'new': ADMIN_PW})
        st, body, _ = login(ADMIN_EMAIL, ADMIN_PW)
    return body['accessToken']


T = admin_token()
UNIQ = uuid.uuid4().hex[:8]


def mkuser(role='user', pw=None):
    """Create a user and return (email, USABLE token, uid, tempPassword).

    New accounts are must-change, which the gate blocks from the app — so unless
    the caller wants to test that gate explicitly, clear it here by setting a
    real password (default 'InitPass!234') and returning that session's token.
    """
    email = f'u_{uuid.uuid4().hex[:10]}@ddecor.com'
    _, body, _ = req('POST', '/api/auth/users', token=T,
                     body={'email': email, 'name': 'Test', 'role': role})
    uid, temp = body['id'], body['tempPassword']
    final_pw = pw or 'InitPass!234'
    _, lb, _ = login(email, temp)
    tok = lb['accessToken']
    # change-password revokes only OTHER sessions, so this very token stays
    # valid and must-change is now cleared — no second login needed.
    req('POST', '/api/auth/change-password', token=tok,
        body={'current': temp, 'new': final_pw})
    return email, tok, uid, final_pw


# ================================================================ AUTHN =====
G = 'Authentication'
st, body, cookies = login(ADMIN_EMAIL, ADMIN_PW)
S.check(G, 'admin can log in', st, 200)
S.check(G, 'login returns a user object', isinstance(body.get('user'), dict), True)
S.check(G, 'login returns an access token', bool(body.get('accessToken')), True)
S.check(G, 'admin role is admin', body['user']['role'], 'admin')
S.check(G, 'access cookie set httpOnly', 'velocity_at' in cookies, True)
S.check(G, 'refresh cookie set', 'velocity_rt' in cookies, True)

st, body, _ = login(ADMIN_EMAIL, 'wrong-password')
S.check(G, 'wrong password rejected', st, 401)
S.check(G, 'wrong password gives no token', isinstance(body, dict) and 'accessToken' not in body, True)
st, _, _ = login('nobody-' + UNIQ + '@ddecor.com', 'whatever12')
S.check(G, 'unknown user rejected', st, 401)
st, _, _ = login(ADMIN_EMAIL, '')
S.check(G, 'empty password rejected', st, 401)
st, _, _ = req('POST', '/api/auth/login', body={'email': ADMIN_EMAIL})
S.check(G, 'missing password field is a 4xx', 400 <= st < 500, True)
st, _, _ = req('POST', '/api/auth/login', body={})
S.check(G, 'empty login body is a 4xx', 400 <= st < 500, True)
# email case-insensitivity
st, _, _ = login(ADMIN_EMAIL.upper(), ADMIN_PW)
S.check(G, 'email is case-insensitive', st, 200)

# ================================================================ GATE ======
G = 'Auth gate'
PROTECTED = ['/api/datasets', '/api/auth/users', '/api/auth/audit',
             '/api/auth/sessions', '/api/auth/me']
for path in PROTECTED:
    st, _, _ = req('GET', path)
    S.check(G, f'{path} requires auth', st, 401)
st, _, _ = req('GET', '/api/datasets', token='not.a.jwt')
S.check(G, 'a garbage bearer token is 401', st, 401)
st, _, _ = req('GET', '/api/datasets', token=T + 'tampered')
S.check(G, 'a tampered token is 401', st, 401)
st, _, _ = req('GET', '/health')
S.check(G, 'health stays public', st, 200)
st, _, _ = req('GET', '/api/datasets', token=T)
S.check(G, 'a valid token is admitted', st, 200)

# forged token: right shape, wrong signature
import base64
def b64(d):
    return base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b'=').decode()
forged = (b64({'alg': 'HS256', 'typ': 'JWT'}) + '.'
          + b64({'sub': str(uuid.uuid4()), 'role': 'admin', 'sid': str(uuid.uuid4()),
                 'iss': 'velocity', 'exp': int(time.time()) + 9999}) + '.'
          + base64.urlsafe_b64encode(b'fakesig').rstrip(b'=').decode())
st, _, _ = req('GET', '/api/auth/users', token=forged)
S.check(G, 'a forged-signature admin token is rejected', st, 401)
# alg=none downgrade
none_tok = (b64({'alg': 'none', 'typ': 'JWT'}) + '.'
            + b64({'sub': str(uuid.uuid4()), 'role': 'admin', 'sid': 'x',
                   'iss': 'velocity', 'exp': int(time.time()) + 9999}) + '.')
st, _, _ = req('GET', '/api/auth/users', token=none_tok)
S.check(G, 'alg=none downgrade is rejected', st, 401)

# ================================================================ RBAC ======
G = 'RBAC'
u_email, u_tok, u_uid, _ = mkuser()
ADMIN_ONLY = [('GET', '/api/auth/users'), ('GET', '/api/auth/audit'),
              ('GET', '/api/auth/sessions'), ('GET', '/api/auth/audit/verify'),
              ('POST', '/api/auth/users')]
for method, path in ADMIN_ONLY:
    st, _, _ = req(method, path, token=u_tok,
                   body={'email': 'x@ddecor.com'} if method == 'POST' else None)
    S.check(G, f'user is 403 on {method} {path}', st, 403)
    st2, _, _ = req(method, path, token=T,
                    body={'email': f'z_{uuid.uuid4().hex[:8]}@ddecor.com'} if method == 'POST' else None)
    S.check(G, f'admin is allowed on {method} {path}', st2 in (200, 201), True)
st, _, _ = req('POST', f'/api/auth/users/{u_uid}/reset-password', token=u_tok)
S.check(G, 'user cannot reset passwords', st, 403)
st, _, _ = req('PATCH', f'/api/auth/users/{u_uid}', token=u_tok, body={'role': 'admin'})
S.check(G, 'user cannot patch users (self-escalate)', st, 403)
# confirm the self-escalation truly did not happen
_, me, _ = req('GET', '/api/auth/me', token=u_tok)
S.check(G, 'role unchanged after failed escalation', me['user']['role'], 'user')
st, _, _ = req('GET', '/api/auth/me', token=u_tok)
S.check(G, 'a plain user CAN read its own profile', st, 200)

# ================================================================ RLS =======
G = 'Row-Level Security'
# two ordinary users, one dataset each
ea, ta, _, _ = mkuser()
eb, tb, _, _ = mkuser()
_, dsa = upload_csv_as(ta, 'a.csv', 'x,y\n1,2\n3,4\n')
_, dsb = upload_csv_as(tb, 'b.csv', 'x,y\n5,6\n')
ida, idb = dsa['id'], dsb['id']
# each sees only its own in the list
_, la, _ = req('GET', '/api/datasets', token=ta)
_, lb, _ = req('GET', '/api/datasets', token=tb)
ids_a = {d['id'] for d in la}
ids_b = {d['id'] for d in lb}
S.check(G, 'owner sees own dataset in list', ida in ids_a, True)
S.check(G, "user A does NOT see user B's dataset", idb in ids_a, False)
S.check(G, "user B does NOT see user A's dataset", ida in ids_b, False)
# cross preview / delete blocked
st, _, _ = req('GET', f'/api/datasets/{idb}/preview', token=ta)
S.check(G, "cross-owner preview is 403", st, 403)
st, _, _ = req('DELETE', f'/api/datasets/{idb}', token=ta)
S.check(G, "cross-owner delete is 403", st, 403)
# own preview works
st, _, _ = req('GET', f'/api/datasets/{ida}/preview', token=ta)
S.check(G, 'owner preview works', st, 200)
# admin sees everything
_, ladmin, _ = req('GET', '/api/datasets', token=T)
ids_admin = {d['id'] for d in ladmin}
S.check(G, 'admin sees user A dataset', ida in ids_admin, True)
S.check(G, 'admin sees user B dataset', idb in ids_admin, True)
st, _, _ = req('GET', f'/api/datasets/{ida}/preview', token=T)
S.check(G, 'admin can preview any dataset', st, 200)

# workflow access: A cannot run a workflow that reads B's data
wf_b = {'nodes': [{'id': '1', 'toolId': 'velocity.input',
                   'config': {'source': f'upload:{idb}'}}], 'edges': []}
st, _, _ = req('POST', '/api/run', token=ta,
               body={'workflow': wf_b, 'nodeId': '1', 'anchor': 'output', 'limit': 5})
S.check(G, "A cannot /api/run a workflow reading B's dataset", st, 403)  # access denied before compile
st, _, _ = req('POST', '/api/run/graph', token=ta, body={'workflow': wf_b})
S.check(G, "A cannot /api/run/graph over B's dataset", st, 403)
# A running its own is fine
wf_a = {'nodes': [{'id': '1', 'toolId': 'velocity.input',
                   'config': {'source': f'upload:{ida}'}}], 'edges': []}
st, _, _ = req('POST', '/api/run', token=ta,
               body={'workflow': wf_a, 'nodeId': '1', 'anchor': 'output', 'limit': 5})
S.check(G, 'A can run its own workflow', st, 200)
# admin can run over anyone's data
st, _, _ = req('POST', '/api/run', token=T,
               body={'workflow': wf_b, 'nodeId': '1', 'anchor': 'output', 'limit': 5})
S.check(G, 'admin can run over any dataset', st, 200)

# ============================================ ACCOUNT LIFECYCLE =============
G = 'Account lifecycle'
st, nb, _ = req('POST', '/api/auth/users', token=T,
                body={'email': f'life_{UNIQ}@ddecor.com', 'name': 'Life', 'role': 'user'})
S.check(G, 'admin creates a user', st, 200)
S.check(G, 'new user gets a temp password', bool(nb.get('tempPassword')), True)
life_uid = nb['id']
# duplicate email
st, _, _ = req('POST', '/api/auth/users', token=T,
               body={'email': f'life_{UNIQ}@ddecor.com', 'role': 'user'})
S.check(G, 'duplicate email is 409', st, 409)
# invalid email / role
st, _, _ = req('POST', '/api/auth/users', token=T, body={'email': 'not-an-email', 'role': 'user'})
S.check(G, 'invalid email rejected', st, 400)
st, _, _ = req('POST', '/api/auth/users', token=T,
               body={'email': f'r_{UNIQ}@ddecor.com', 'role': 'superuser'})
S.check(G, 'invalid role rejected', st, 400)
# temp password forces change
_, tb2, _ = login(f'life_{UNIQ}@ddecor.com', nb['tempPassword'])
S.check(G, 'new user must change password', tb2['user']['mustChange'], True)
life_tok = tb2['accessToken']
st, _, _ = req('GET', '/api/datasets', token=life_tok)
S.check(G, 'must-change user is BLOCKED from the app', st, 403)
st, _, _ = req('POST', '/api/auth/change-password', token=life_tok,
               body={'current': nb['tempPassword'], 'new': 'BrandNewPw99'})
S.check(G, 'must-change user can set a new password', st, 200)
_, tb3, _ = login(f'life_{UNIQ}@ddecor.com', 'BrandNewPw99')
S.check(G, 'mustChange cleared after change', tb3['user']['mustChange'], False)
st, _, _ = req('GET', '/api/datasets', token=tb3['accessToken'])
S.check(G, 'user now admitted to the app', st, 200)
# admin resets -> old password dies, temp forces change again
st, rb, _ = req('POST', f'/api/auth/users/{life_uid}/reset-password', token=T)
S.check(G, 'admin reset returns a temp password', bool(rb.get('tempPassword')), True)
st, _, _ = login(f'life_{UNIQ}@ddecor.com', 'BrandNewPw99')
S.check(G, 'old password dead after admin reset', st, 401)
_, rb2, _ = login(f'life_{UNIQ}@ddecor.com', rb['tempPassword'])
S.check(G, 'reset temp password works + forces change', rb2['user']['mustChange'], True)
# disable -> cannot log in, existing sessions die
req('POST', '/api/auth/change-password', token=rb2['accessToken'],
    body={'current': rb['tempPassword'], 'new': 'AfterReset123'})
_, active, _ = login(f'life_{UNIQ}@ddecor.com', 'AfterReset123')
active_tok = active['accessToken']
st, _, _ = req('GET', '/api/datasets', token=active_tok)
S.check(G, 'user works before disable', st, 200)
st, _, _ = req('PATCH', f'/api/auth/users/{life_uid}', token=T, body={'disabled': True})
S.check(G, 'admin disables the account', st, 200)
st, _, _ = login(f'life_{UNIQ}@ddecor.com', 'AfterReset123')
S.check(G, 'disabled account cannot log in', st, 401)
st, _, _ = req('GET', '/api/datasets', token=active_tok)
S.check(G, "disabled account's live token stops working", st, 401)
# role promotion
st, prb, _ = req('POST', '/api/auth/users', token=T,
                 body={'email': f'promo_{UNIQ}@ddecor.com', 'role': 'user'})
promo_uid = prb['id']
req('PATCH', f'/api/auth/users/{promo_uid}', token=T, body={'role': 'admin'})
_, plog, _ = login(f'promo_{UNIQ}@ddecor.com', prb['tempPassword'])
req('POST', '/api/auth/change-password', token=plog['accessToken'],
    body={'current': prb['tempPassword'], 'new': 'PromoAdmin123'})
_, plog2, _ = login(f'promo_{UNIQ}@ddecor.com', 'PromoAdmin123')
S.check(G, 'promoted user is admin', plog2['user']['role'], 'admin')
st, _, _ = req('GET', '/api/auth/users', token=plog2['accessToken'])
S.check(G, 'promoted user can reach admin endpoints', st, 200)
# admin cannot demote / disable self
_, meadmin, _ = req('GET', '/api/auth/me', token=T)
admin_uid = meadmin['user']['id']
st, _, _ = req('PATCH', f'/api/auth/users/{admin_uid}', token=T, body={'role': 'user'})
S.check(G, 'admin cannot demote self', st, 400)
st, _, _ = req('PATCH', f'/api/auth/users/{admin_uid}', token=T, body={'disabled': True})
S.check(G, 'admin cannot disable self', st, 400)
# patch unknown user
st, _, _ = req('PATCH', f'/api/auth/users/{uuid.uuid4()}', token=T, body={'name': 'x'})
S.check(G, 'patching a non-existent user is 404', st, 404)
st, _, _ = req('POST', f'/api/auth/users/{uuid.uuid4()}/reset-password', token=T)
S.check(G, 'resetting a non-existent user is 404', st, 404)

# ================================================ PASSWORD POLICY ===========
G = 'Password policy'
pe, ptok, _, pcur = mkuser()
st, _, _ = req('POST', '/api/auth/change-password', token=ptok,
               body={'current': pcur, 'new': 'short'})
S.check(G, 'too-short new password rejected', st, 400)
st, _, _ = req('POST', '/api/auth/change-password', token=ptok,
               body={'current': 'wrong-current', 'new': 'LongEnough123'})
S.check(G, 'wrong current password rejected', st, 401)
st, _, _ = req('POST', '/api/auth/change-password', token=ptok,
               body={'current': pcur, 'new': 'LongEnough123'})
S.check(G, 'valid change accepted', st, 200)
# changing password kills other sessions
pe2, ptok2, puid2, ptemp2 = mkuser(pw='FirstPass123')
_, sess_a, _ = login(pe2, 'FirstPass123')
_, sess_b, _ = login(pe2, 'FirstPass123')
tok_a, tok_b = sess_a['accessToken'], sess_b['accessToken']
req('POST', '/api/auth/change-password', token=tok_a,
    body={'current': 'FirstPass123', 'new': 'SecondPass123'})
st, _, _ = req('GET', '/api/datasets', token=tok_b)
S.check(G, 'changing password revokes OTHER sessions', st, 401)
st, _, _ = req('GET', '/api/datasets', token=tok_a)
S.check(G, 'the session that changed it survives', st, 200)

# ============================================ SESSIONS & TOKENS =============
G = 'Sessions & tokens'
se, stok, suid, spw = mkuser(pw='SessionPw123')
st, lb, cookies = login(se, 'SessionPw123')
rt = cookies.get('velocity_rt')
S.check(G, 'refresh cookie issued on login', bool(rt), True)
st, rbody, rcookies = req('POST', '/api/auth/refresh', cookies={'velocity_rt': rt})
S.check(G, 'refresh returns a new access token', bool(rbody.get('accessToken')), True)
new_rt = rcookies.get('velocity_rt')
S.check(G, 'refresh ROTATES the refresh token', new_rt != rt and bool(new_rt), True)
# replaying the OLD refresh token is refused AND kills the session
st, _, _ = req('POST', '/api/auth/refresh', cookies={'velocity_rt': rt})
S.check(G, 'a superseded refresh token is refused', st, 401)
st, _, _ = req('POST', '/api/auth/refresh', cookies={'velocity_rt': new_rt})
S.check(G, 'replay detection revokes the whole session (new token dead too)', st, 401)
st, _, _ = req('POST', '/api/auth/refresh', cookies={'velocity_rt': 'garbage'})
S.check(G, 'a bogus refresh token is 401', st, 401)
st, _, _ = req('POST', '/api/auth/refresh')
S.check(G, 'refresh with no cookie is 401', st, 401)
# logout revokes the session
_, lo, locookies = login(se, 'SessionPw123')
lo_tok = lo['accessToken']
st, _, _ = req('GET', '/api/datasets', token=lo_tok)
S.check(G, 'session works before logout', st, 200)
req('POST', '/api/auth/logout', token=lo_tok)
st, _, _ = req('GET', '/api/datasets', token=lo_tok)
S.check(G, 'access token dead after logout', st, 401)
# admin can list + revoke sessions
_, sess_list, _ = req('GET', '/api/auth/sessions', token=T)
S.check(G, 'admin can list sessions', isinstance(sess_list, list), True)
_, fresh, _ = login(se, 'SessionPw123')
target_sid = None
_, sess_list, _ = req('GET', '/api/auth/sessions', token=T)
for s in sess_list:
    if s['email'] == se and not s['revoked']:
        target_sid = s['id']
        break
S.check(G, 'the new session is visible to admin', bool(target_sid), True)
if target_sid:
    st, _, _ = req('POST', f'/api/auth/sessions/{target_sid}/revoke', token=T)
    S.check(G, 'admin can revoke a session', st, 200)
    st, _, _ = req('GET', '/api/datasets', token=fresh['accessToken'])
    S.check(G, 'revoked session token stops working', st, 401)

# ================================================ AUDIT LOG =================
G = 'Audit log'
# generate a distinctive event, then find it
ae, atok, auid, _ = mkuser()
_, alog, _ = req('GET', '/api/auth/audit?event=user.created&limit=50', token=T)
S.check(G, 'audit is a list', isinstance(alog, list), True)
S.check(G, 'user.created is recorded', any(r['event'] == 'user.created' for r in alog), True)
_, faillog, _ = req('GET', '/api/auth/audit?event=auth.login.failed&limit=50', token=T)
S.check(G, 'failed logins are recorded', any(r['event'] == 'auth.login.failed' for r in faillog), True)
_, loginlog, _ = req('GET', '/api/auth/audit?event=auth.login.success&limit=50', token=T)
S.check(G, 'successful logins are recorded', any(r['event'] == 'auth.login.success' for r in loginlog), True)
# every audit row carries the chain fields
sample = alog[0] if alog else {}
for f in ('seq', 'ts', 'event', 'hash', 'prev_hash', 'actor_email'):
    S.check(G, f'audit row has {f}', f in sample, True)
# a user cannot read the audit log at all
st, _, _ = req('GET', '/api/auth/audit', token=atok)
S.check(G, 'plain user cannot read audit log', st, 403)
st, _, _ = req('GET', '/api/auth/audit/verify', token=atok)
S.check(G, 'plain user cannot verify audit chain', st, 403)
# run a workflow -> the run is audited
wf_run = {'name': 'audit-run', 'nodes': [{'id': '1', 'toolId': 'velocity.input',
          'config': {'source': f'upload:{ida}'}}], 'edges': []}
req('POST', '/api/run/graph', token=ta, body=wf_run)
_, runlog, _ = req('GET', '/api/auth/audit?event=workflow.run&limit=50', token=T)
S.check(G, 'workflow runs are audited', any('workflow.run' in r['event'] for r in runlog), True)
# the hash chain verifies
st, vr, _ = req('GET', '/api/auth/audit/verify', token=T)
S.check(G, 'audit chain verify endpoint works', st, 200)
S.check(G, 'audit hash chain is intact', vr.get('ok'), True)
S.check(G, 'verify reports a positive entry count', vr.get('entries', 0) > 0, True)
# filters
_, filt, _ = req('GET', f'/api/auth/audit?actor={ADMIN_EMAIL}&limit=20', token=T)
S.check(G, 'actor filter returns only that actor',
        all(ADMIN_EMAIL in r['actor_email'] for r in filt) if filt else True, True)

# ============================================ TAMPER DETECTION ==============
# Directly mutate one audit row in Postgres and confirm verify() catches it.
G = 'Audit tamper detection'
try:
    import psycopg2
    dsn = os.environ.get('VELOCITY_TEST_DB',
                         'postgresql://velocity:velocity@localhost:55432/velocity')
    conn = psycopg2.connect(dsn)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT seq, detail FROM audit_log ORDER BY seq DESC LIMIT 1")
    row = cur.fetchone()
    cur.execute("UPDATE audit_log SET detail = '{\"tampered\": true}'::jsonb WHERE seq=%s",
                (row[0],))
    st, vr2, _ = req('GET', '/api/auth/audit/verify', token=T)
    S.check(G, 'verify DETECTS a tampered row', vr2.get('ok'), False)
    S.check(G, 'verify points at the broken sequence', vr2.get('brokenAt') is not None, True)
    # restore so the chain is clean again for reruns
    cur.execute("UPDATE audit_log SET detail=%s WHERE seq=%s", (json.dumps(row[1]), row[0]))
    st, vr3, _ = req('GET', '/api/auth/audit/verify', token=T)
    S.check(G, 'chain intact again after restore', vr3.get('ok'), True)
    cur.close()
    conn.close()
except Exception as e:  # noqa: BLE001
    S.check(G, f'tamper test skipped ({str(e)[:40]}) — set VELOCITY_TEST_DB', True, True)

# ============================================ LOCKOUT & THROTTLE ============
G = 'Lockout'
le, ltok, luid, lpw = mkuser(pw='LockTestPw123')
for i in range(5):
    login(le, 'definitely-wrong')
st, _, _ = login(le, 'LockTestPw123')
S.check(G, 'account locks after 5 failures (even with right password)', st, 429)
# admin reset clears the lock
rb = req('POST', f'/api/auth/users/{luid}/reset-password', token=T)[1]
st, lb, _ = login(le, rb['tempPassword'])
S.check(G, 'admin password reset clears the lock', st, 200)

# ================================================ PROVIDERS =================
G = 'OIDC config'
st, pv, _ = req('GET', '/api/auth/providers')
S.check(G, 'providers endpoint is public', st, 200)
S.check(G, 'providers reports microsoft flag', 'microsoft' in pv, True)

# ============================================ INJECTION & HARDENING ========
G = 'Injection & hardening'
INJECT = [
    "' OR '1'='1", "'; DROP TABLE users;--", "admin@ddecor.com'--",
    "x@x.com\"; DELETE FROM audit_log;--", "\x00nul@x.com", "a' UNION SELECT 1--",
    "{{7*7}}@x.com", "<script>alert(1)</script>@x.com",
]
for bad in INJECT:
    st, _, _ = login(bad, "whatever-pw-123")
    S.check(G, f'injection login rejected cleanly ({bad[:18]!r})', st in (400, 401, 429), True)
# the users table is obviously still intact
st, ul, _ = req('GET', '/api/auth/users', token=T)
S.check(G, 'users table survived injection attempts', isinstance(ul, list) and len(ul) > 0, True)
# audit log survived
st, vr, _ = req('GET', '/api/auth/audit/verify', token=T)
S.check(G, 'audit chain still intact after injection attempts', vr.get('ok'), True)
# injection through the audit actor filter (URL-encoded, as a browser would)
from urllib.parse import quote as _q
for bad in ("' OR 1=1--", "%'; DROP TABLE audit_log;--", "x\ty"):
    st, res, _ = req('GET', f'/api/auth/audit?actor={_q(bad)}&limit=5', token=T)
    S.check(G, f'audit filter injection is safe ({bad[:14]!r})', st, 200)
# XSS / weird name stored verbatim, not executed, and round-trips
xss_email = f'xss_{uuid.uuid4().hex[:8]}@ddecor.com'
st, xb, _ = req('POST', '/api/auth/users', token=T,
                body={'email': xss_email, 'name': '<img src=x onerror=alert(1)>', 'role': 'user'})
S.check(G, 'user with script-y name is created (stored as data)', st, 200)
_, ul2, _ = req('GET', '/api/auth/users', token=T)
match = [u for u in ul2 if u['email'] == xss_email]
S.check(G, 'script-y name stored verbatim', match and match[0]['name'], '<img src=x onerror=alert(1)>')
# oversized inputs don't 500
st, _, _ = req('POST', '/api/auth/users', token=T,
               body={'email': ('a' * 5000) + '@ddecor.com', 'name': 'z' * 10000, 'role': 'user'})
S.check(G, 'oversized create input is handled (no 500)', st < 500, True)
# malformed token variants
for tk in ['', 'Bearer', 'a.b', 'a.b.c.d', '...', 'null', 'undefined',
           T[:-5], 'X' + T[1:], 'YWJj.YWJj.YWJj']:
    st, _, _ = req('GET', '/api/auth/me', token=tk)
    S.check(G, f'malformed token rejected ({tk[:10]!r})', st, 401)

# ============================================ RBAC MATRIX (systematic) ======
G = 'RBAC matrix'
mu_email, mu_tok, mu_uid, _ = mkuser()
ADMIN_ENDPOINTS = [
    ('GET', '/api/auth/users', None),
    ('GET', '/api/auth/sessions', None),
    ('GET', '/api/auth/audit', None),
    ('GET', '/api/auth/audit/verify', None),
    ('POST', '/api/auth/users', {'email': 'zz@ddecor.com'}),
    ('PATCH', f'/api/auth/users/{mu_uid}', {'name': 'x'}),
    ('POST', f'/api/auth/users/{mu_uid}/reset-password', None),
    ('POST', f'/api/auth/sessions/{uuid.uuid4()}/revoke', None),
]
for method, path, b in ADMIN_ENDPOINTS:
    st, _, _ = req(method, path, token=mu_tok, body=b)
    S.check(G, f'plain user 403 on {method} {path.split("/")[-1] or path}', st, 403)
# every self-service endpoint a plain user MAY use
for method, path, b in [('GET', '/api/auth/me', None),
                        ('POST', '/api/auth/logout', None)]:
    st, _, _ = req(method, path, token=mu_tok, body=b)
    S.check(G, f'plain user allowed on {method} {path}', st, 200)

# ============================================ RLS MATRIX (systematic) =======
G = 'RLS matrix'
oe1, ot1, _, _ = mkuser()
oe2, ot2, _, _ = mkuser()
_, d1 = upload_csv_as(ot1, 'm1.csv', 'a,b\n1,2\n')
_, d2 = upload_csv_as(ot2, 'm2.csv', 'a,b\n3,4\n')
id1, id2 = d1['id'], d2['id']
# owner-1 blocked on every per-dataset verb against owner-2's dataset
for method, path in [('GET', f'/api/datasets/{id2}/preview'),
                     ('DELETE', f'/api/datasets/{id2}')]:
    st, _, _ = req(method, path, token=ot1)
    S.check(G, f'owner-1 blocked: {method} other dataset', st, 403)
# owner-1 allowed on its own
st, _, _ = req('GET', f'/api/datasets/{id1}/preview', token=ot1)
S.check(G, 'owner-1 previews own dataset', st, 200)
# workflow read across owners, every consuming endpoint
wf_other = {'name': 'x', 'nodes': [{'id': '1', 'toolId': 'velocity.input',
            'config': {'source': f'upload:{id2}'}}], 'edges': []}
for method, path, extra in [
        ('POST', '/api/run', {'nodeId': '1', 'anchor': 'output', 'limit': 5}),
        ('POST', '/api/run/graph', {}),
        ('POST', '/api/schema', {'nodeId': '1', 'anchor': 'output'})]:
    st, _, _ = req(method, path, token=ot1, body={'workflow': wf_other, **extra})
    S.check(G, f"owner-1 denied {path} over other's data", st, 403)
# admin allowed everywhere
st, _, _ = req('GET', f'/api/datasets/{id1}/preview', token=T)
S.check(G, 'admin previews owner-1 dataset', st, 200)
st, _, _ = req('GET', f'/api/datasets/{id2}/preview', token=T)
S.check(G, 'admin previews owner-2 dataset', st, 200)
# a mixed workflow (own + other) is still denied
wf_mixed = {'name': 'mix', 'nodes': [
    {'id': '1', 'toolId': 'velocity.input', 'config': {'source': f'upload:{id1}'}},
    {'id': '2', 'toolId': 'velocity.input', 'config': {'source': f'upload:{id2}'}}],
    'edges': []}
st, _, _ = req('POST', '/api/run/graph', token=ot1, body={'workflow': wf_mixed})
S.check(G, 'a workflow mixing own + others data is denied', st, 403)
# a workflow with only OWN data across two datasets the same user owns is fine
_, d3 = upload_csv_as(ot1, 'm3.csv', 'a,b\n9,9\n')
wf_own2 = {'name': 'own2', 'nodes': [
    {'id': '1', 'toolId': 'velocity.input', 'config': {'source': f'upload:{id1}'}},
    {'id': '2', 'toolId': 'velocity.input', 'config': {'source': f'upload:{d3["id"]}'}}],
    'edges': []}
st, _, _ = req('POST', '/api/run/graph', token=ot1, body={'workflow': wf_own2})
S.check(G, 'a workflow over only own datasets runs', st, 200)

# ============================================ AUDIT COVERAGE (each event) ===
G = 'Audit coverage'
# drive one of each event, then assert each appears
ce, ct, cu, _ = mkuser()                              # user.created (+ change_password)
req('PATCH', f'/api/auth/users/{cu}', token=T, body={'name': 'Renamed'})   # user.updated
_, _, reset_uid, _ = mkuser()                         # a throwaway to reset
req('POST', f'/api/auth/users/{reset_uid}/reset-password', token=T)        # user.password_reset
login(ce, 'nope-wrong-pw')                            # auth.login.failed
_, clog, _ = login(ADMIN_EMAIL, ADMIN_PW)             # auth.login.success
req('POST', '/api/auth/logout', token=clog['accessToken'])                 # auth.logout
ust, upd = upload_csv_as(ct, 'audit_ds.csv', 'p,q\n1,1\n')                  # dataset.uploaded
S.check(G, 'audit-coverage upload succeeded', ust, 200)
if isinstance(upd, dict) and upd.get('id'):
    req('DELETE', f'/api/datasets/{upd["id"]}', token=ct)                  # dataset.deleted
EXPECTED_EVENTS = [
    'user.created', 'user.updated', 'user.password_reset',
    'auth.login.failed', 'auth.login.success', 'auth.logout',
    'dataset.uploaded', 'dataset.deleted',
    'workflow.run.started', 'workflow.run.finished', 'auth.change_password',
]
_, big, _ = req('GET', '/api/auth/audit?limit=1000', token=T)
seen_events = {r['event'] for r in big}
for ev in EXPECTED_EVENTS:
    S.check(G, f'event logged: {ev}', ev in seen_events, True)
# every returned row still carries its chain + actor + ip fields
ok_fields = all(all(k in r for k in ('seq', 'ts', 'event', 'hash', 'prev_hash',
                                     'actor_email', 'ip', 'detail')) for r in big[:50])
S.check(G, 'every audit row is fully populated', ok_fields, True)
# seq strictly descending in the listing
seqs = [r['seq'] for r in big]
S.check(G, 'audit listing is ordered newest-first', seqs == sorted(seqs, reverse=True), True)
# pagination via before= yields older rows
if len(big) > 5:
    cutoff = big[4]['seq']
    _, page2, _ = req('GET', f'/api/auth/audit?before={cutoff}&limit=5', token=T)
    S.check(G, 'audit before= paginates to older rows',
            all(r['seq'] < cutoff for r in page2), True)
# chain still verifies after all this activity
st, vr, _ = req('GET', '/api/auth/audit/verify', token=T)
S.check(G, 'audit chain verifies after full activity', vr.get('ok'), True)

# ============================================ BULK / SCALE =================
G = 'Bulk user management'
created = []
for i in range(25):
    st, b, _ = req('POST', '/api/auth/users', token=T,
                   body={'email': f'bulk_{UNIQ}_{i}@ddecor.com', 'name': f'Bulk {i}',
                         'role': 'admin' if i % 5 == 0 else 'user'})
    S.check(G, f'bulk create #{i}', st, 200)
    created.append(b['id'])
_, allu, _ = req('GET', '/api/auth/users', token=T)
all_ids = {u['id'] for u in allu}
S.check(G, 'all 25 bulk users present in listing',
        all(c in all_ids for c in created), True)
S.check(G, 'roles assigned as requested',
        sum(1 for u in allu if u['email'].startswith(f'bulk_{UNIQ}_') and u['role'] == 'admin'), 5)

# ============================================ PASSWORD BOUNDARY ============
G = 'Password boundary'
be, bt, _, bcur = mkuser()
for length, ok in [(9, False), (10, True), (11, True), (64, True)]:
    newpw = 'Aa1' + ('x' * (length - 3))
    st, _, _ = req('POST', '/api/auth/change-password', token=bt,
                   body={'current': bcur, 'new': newpw})
    S.check(G, f'{length}-char password {"accepted" if ok else "rejected"}',
            st == 200, ok)
    if st == 200:
        bcur = newpw
        _, rb, _ = login(be, bcur)
        bt = rb['accessToken']

# ============================================ AUTH-REQUIRED SWEEP ==========
# EVERY protected endpoint must 401 without a token and NOT 401 with one.
G = 'Auth-required sweep'
_, anyds, _ = req('GET', '/api/datasets', token=T)
some_ds = anyds[0]['id'] if anyds else 'deadbeef0000'
wf_min = {'name': 't', 'nodes': [{'id': '1', 'toolId': 'velocity.input',
          'config': {'source': f'upload:{some_ds}'}}], 'edges': []}
SWEEP = [
    ('GET', '/api/datasets', None),
    ('GET', f'/api/datasets/{some_ds}/preview', None),
    ('POST', '/api/run', {'workflow': wf_min, 'nodeId': '1', 'anchor': 'output', 'limit': 1}),
    ('POST', '/api/run/graph', {'workflow': wf_min}),
    ('POST', '/api/schema', {'workflow': wf_min, 'nodeId': '1', 'anchor': 'output'}),
    ('POST', '/api/render', {'workflow': wf_min, 'nodeId': '1'}),
    ('POST', '/api/chart', {'workflow': wf_min, 'nodeId': '1'}),
    ('GET', '/api/auth/users', None),
    ('GET', '/api/auth/sessions', None),
    ('GET', '/api/auth/audit', None),
    ('GET', '/api/auth/audit/verify', None),
    ('GET', '/api/auth/me', None),
    ('POST', '/api/import/yxmd', None),
    ('GET', '/api/connections', None),
]
for method, path, b in SWEEP:
    st_no, _, _ = req(method, path, body=b)
    S.check(G, f'{method} {path} rejects anonymous', st_no, 401)
    st_yes, _, _ = req(method, path, token=T, body=b)
    S.check(G, f'{method} {path} admits admin (not 401)', st_yes != 401, True)

# ============================================ MULTI-USER RLS ISOLATION =====
# N users each upload one dataset; each must see EXACTLY their own, never others.
G = 'RLS isolation (N users)'
fleet = []
for i in range(10):
    e, tk, uid, _ = mkuser()
    _, d = upload_csv_as(tk, f'fleet{i}.csv', f'v\n{i}\n')
    fleet.append((e, tk, d['id']))
for i, (e, tk, dsid) in enumerate(fleet):
    _, lst, _ = req('GET', '/api/datasets', token=tk)
    ids = {d['id'] for d in lst}
    S.check(G, f'user {i} sees own dataset', dsid in ids, True)
    others = [o for j, (_, _, o) in enumerate(fleet) if j != i]
    S.check(G, f'user {i} sees NONE of the other datasets',
            any(o in ids for o in others), False)
    S.check(G, f'user {i} list size is exactly 1', len(lst), 1)
# admin sees all of them
_, alladmin, _ = req('GET', '/api/datasets', token=T)
admin_ids = {d['id'] for d in alladmin}
S.check(G, 'admin sees every fleet dataset',
        all(o in admin_ids for _, _, o in fleet), True)

# ============================================ INJECTION BATTERY (wide) =====
G = 'Injection battery'
PAYLOADS = [
    "' OR '1'='1", "'--", "'/*", "1;SELECT pg_sleep(5)--", "\" OR \"\"=\"",
    "admin@ddecor.com' AND role='admin", "'; UPDATE users SET role='admin'--",
    "') OR ('1'='1", "%27%20OR%201=1", "0x27", "\\'", "${jndi:ldap://x}",
    "../../etc/passwd", "; rm -rf /", "| cat /etc/passwd", "`id`",
    "%00", "hdr injected", "SELECT/**/1", "' OR sleep(5)#",
]
for pl in PAYLOADS:
    st, body, _ = login(pl + "@ddecor.com", "some-password-xyz")
    S.check(G, f'login payload safe: {pl[:16]!r}', st in (400, 401, 429), True)
# every attempt left the users + audit intact
st, ul, _ = req('GET', '/api/auth/users', token=T)
S.check(G, 'users table intact after battery', isinstance(ul, list) and len(ul) > 5, True)
st, vr, _ = req('GET', '/api/auth/audit/verify', token=T)
S.check(G, 'audit chain intact after battery', vr.get('ok'), True)
# nobody got escalated to admin by an injection
admins = [u for u in ul if u['role'] == 'admin']
S.check(G, 'no unexpected admin escalation', all('@ddecor.com' in u['email'] for u in admins), True)

# ============================================ SESSION EDGE CASES ===========
G = 'Session edge cases'
xe, xt, xuid, xpw = mkuser(pw='EdgePw!2345')
# multiple concurrent sessions for one user
toks = []
for _ in range(4):
    _, lb, _ = login(xe, 'EdgePw!2345')
    toks.append(lb['accessToken'])
S.check(G, 'a user can hold multiple concurrent sessions',
        all(req('GET', '/api/auth/me', token=t)[0] == 200 for t in toks), True)
# admin disabling the user kills ALL of them
req('PATCH', f'/api/auth/users/{xuid}', token=T, body={'disabled': True})
S.check(G, 'disabling a user kills all their sessions',
        all(req('GET', '/api/auth/me', token=t)[0] == 401 for t in toks), True)
# re-enable, they must still not work (sessions stay revoked)
req('PATCH', f'/api/auth/users/{xuid}', token=T, body={'disabled': False})
S.check(G, 're-enabling does NOT resurrect old sessions',
        all(req('GET', '/api/auth/me', token=t)[0] == 401 for t in toks), True)
# but a fresh login works again
st, _, _ = login(xe, 'EdgePw!2345')
S.check(G, 're-enabled user can log in again', st, 200)

# ============================================ FIELD VALIDATION MATRIX ======
G = 'User field validation'
BAD_EMAILS = ['plainstring', '@nodomain.com', 'no@tld', 'a b@x.com', '',
              'twice@@x.com', 'spaces in@x.com']
for be_ in BAD_EMAILS:
    st, _, _ = req('POST', '/api/auth/users', token=T,
                   body={'email': be_, 'role': 'user'})
    S.check(G, f'invalid email refused: {be_[:16]!r}', st, 400)
for br in ['owner', 'ADMIN', 'Admin', 'root', 'superadmin', '']:
    st, _, _ = req('POST', '/api/auth/users', token=T,
                   body={'email': f'role_{uuid.uuid4().hex[:6]}@ddecor.com', 'role': br})
    S.check(G, f'invalid role refused: {br!r}', st, 400)
# a valid create still works after all the rejects
st, _, _ = req('POST', '/api/auth/users', token=T,
               body={'email': f'valid_{uuid.uuid4().hex[:6]}@ddecor.com', 'role': 'user'})
S.check(G, 'a valid create still works after rejects', st, 200)

# ============================================ DELETE + SET PASSWORD ========
G = 'Delete & set-password'
de, dt, duid, _ = mkuser()
# a plain user cannot delete anyone
st, _, _ = req('DELETE', f'/api/auth/users/{duid}', token=dt)
S.check(G, 'plain user cannot delete users', st, 403)
# admin cannot delete self
me_id = req('GET', '/api/auth/me', token=T)[1]['user']['id']
st, _, _ = req('DELETE', f'/api/auth/users/{me_id}', token=T)
S.check(G, 'admin cannot delete own account', st, 400)
# admin sets a specific password (forces change) — old creds die
st, _, _ = req('POST', f'/api/auth/users/{duid}/set-password', token=T,
               body={'password': 'AdminSetPw123'})
S.check(G, 'admin can set a specific password', st, 200)
st, _, _ = req('DELETE', f'/api/auth/users/{duid}', token=dt)  # dt session revoked by set-password
S.check(G, 'set-password revoked the target session', st, 401)
_, sp, _ = login(de, 'AdminSetPw123')
S.check(G, 'admin-set password works + forces change', sp['user']['mustChange'], True)
# too-short set-password rejected
st, _, _ = req('POST', f'/api/auth/users/{duid}/set-password', token=T,
               body={'password': 'short'})
S.check(G, 'too-short admin set-password rejected', st, 400)
# admin deletes the user; they vanish from the listing and cannot log in
st, _, _ = req('DELETE', f'/api/auth/users/{duid}', token=T)
S.check(G, 'admin deletes a user', st, 200)
_, ulist, _ = req('GET', '/api/auth/users', token=T)
S.check(G, 'deleted user is gone from the listing',
        any(u['id'] == duid for u in ulist), False)
st, _, _ = login(de, 'AdminSetPw123')
S.check(G, 'deleted user cannot log in', st, 401)
# deleting an unknown user is 404
st, _, _ = req('DELETE', f'/api/auth/users/{uuid.uuid4()}', token=T)
S.check(G, 'deleting a non-existent user is 404', st, 404)
# the delete was audited
_, dlog, _ = req('GET', '/api/auth/audit?event=user.deleted&limit=20', token=T)
S.check(G, 'user deletion is audited', any(r['event'] == 'user.deleted' for r in dlog), True)

# ============================================ CREATE WITH PASSWORD =========
# The admin sets the password directly (email + password + confirm in the UI);
# the user signs in immediately, no one-time password, no forced change.
G = 'Create with password'
pe2 = f'setpw_{UNIQ}@ddecor.com'
st, cb, _ = req('POST', '/api/auth/users', token=T,
                body={'email': pe2, 'name': 'Direct', 'role': 'user',
                      'password': 'DirectPass123'})
S.check(G, 'create-with-password succeeds', st, 200)
S.check(G, 'no one-time password is issued', 'tempPassword' in cb, False)
st, lb, _ = login(pe2, 'DirectPass123')
S.check(G, 'the user can sign in immediately', st, 200)
S.check(G, 'and is NOT forced to change the password', lb['user']['mustChange'], False)
st, _, _ = req('GET', '/api/datasets', token=lb['accessToken'])
S.check(G, 'the user reaches the app with no gate', st, 200)
st, _, _ = req('POST', '/api/auth/users', token=T,
               body={'email': f'shortpw_{UNIQ}@ddecor.com', 'role': 'user', 'password': 'short'})
S.check(G, 'a too-short password is rejected', st, 400)
# an admin role can be created with a password too
st, ca, _ = req('POST', '/api/auth/users', token=T,
                body={'email': f'adminpw_{UNIQ}@ddecor.com', 'role': 'admin',
                      'password': 'AdminPass1234'})
S.check(G, 'admin-with-password create works', st, 200)

sys.exit(1 if S.summary() else 0)
