"""Velocity parity test harness.

Uploads fixture datasets to the running engine, then runs small workflows
node-by-node through /api/run and asserts on the returned rows.

Every assertion encodes an Alteryx-documented behaviour, so a failure means a
real parity gap, not a style difference.
"""
from __future__ import annotations
import io, json, sys, urllib.request, urllib.error, uuid, os

API = os.environ.get('VELOCITY_API', 'http://localhost:8000')

# ----------------------------------------------------------------- HTTP ----

def _post_json(path, payload):
    data = json.dumps(payload).encode()
    req = urllib.request.Request(API + path, data=data,
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'{e.code}: {e.read().decode()[:2000]}') from None


def upload_csv(name: str, text: str) -> str:
    """Multipart upload of an in-memory CSV; returns dataset id."""
    boundary = '----velocity' + uuid.uuid4().hex
    body = io.BytesIO()
    body.write(f'--{boundary}\r\n'.encode())
    body.write(f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'.encode())
    body.write(b'Content-Type: text/csv\r\n\r\n')
    body.write(text.encode('utf-8'))
    body.write(f'\r\n--{boundary}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/datasets', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read())['id']
    except urllib.error.HTTPError as e:
        raise RuntimeError(f'upload {name}: {e.code} {e.read().decode()[:1000]}') from None


def upload_bytes(name: str, blob: bytes, ctype='application/octet-stream') -> str:
    boundary = '----velocity' + uuid.uuid4().hex
    body = io.BytesIO()
    body.write(f'--{boundary}\r\n'.encode())
    body.write(f'Content-Disposition: form-data; name="file"; filename="{name}"\r\n'.encode())
    body.write(f'Content-Type: {ctype}\r\n\r\n'.encode())
    body.write(blob)
    body.write(f'\r\n--{boundary}--\r\n'.encode())
    req = urllib.request.Request(API + '/api/datasets', data=body.getvalue(),
                                 headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    with urllib.request.urlopen(req, timeout=180) as r:
        return json.loads(r.read())


# ------------------------------------------------------------ workflow ----

class WF:
    """Tiny workflow builder mirroring the frontend's JSON shape."""
    def __init__(self):
        self.nodes, self.edges, self._n = [], [], 0

    def node(self, tool, cfg=None, nid=None):
        nid = nid or f'n{self._n}'
        self._n += 1
        self.nodes.append({'id': nid, 'toolId': tool, 'config': cfg or {}})
        return nid

    def src(self, dsid, cfg=None):
        c = {'source': f'upload:{dsid}'}
        c.update(cfg or {})
        return self.node('velocity.input', c)

    def edge(self, s, t, sa='output', ta='input'):
        self.edges.append({'source': s, 'target': t, 'sourceAnchor': sa, 'targetAnchor': ta})
        return t

    def chain(self, first, *tools):
        """chain(src, ('velocity.filter', {...}), ...) -> last node id"""
        prev = first
        for tool, cfg in tools:
            n = self.node(tool, cfg)
            self.edge(prev, n)
            prev = n
        return prev

    def json(self):
        return {'nodes': self.nodes, 'edges': self.edges}

    def run(self, nid, anchor='output', limit=500):
        return _post_json('/api/run', {'workflow': self.json(), 'nodeId': nid,
                                       'anchor': anchor, 'limit': limit})


def rows_of(res):
    """/api/run already returns rows as dicts; keep a helper for symmetry."""
    return res['rows']


def schema_of(res):
    return {c['name']: c['type'] for c in res['schema']}


# --------------------------------------------------------------- report ----

class Suite:
    def __init__(self, name):
        self.name, self.results = name, []

    def check(self, tool, case, got, want, note=''):
        ok = got == want
        self.results.append((tool, case, ok, got, want, note))
        return ok

    def error(self, tool, case, exc):
        self.results.append((tool, case, False, f'ERROR: {str(exc)[:300]}', 'no error', ''))

    def run(self, tool, case, fn, want, note=''):
        try:
            got = fn()
        except Exception as e:   # noqa: BLE001
            self.error(tool, case, e)
            return False
        return self.check(tool, case, got, want, note)

    def summary(self):
        by = {}
        for tool, case, ok, *_ in self.results:
            p, f = by.get(tool, (0, 0))
            by[tool] = (p + int(ok), f + int(not ok))
        total_p = sum(v[0] for v in by.values())
        total_f = sum(v[1] for v in by.values())
        print(f'\n{"="*86}\n{self.name}: {total_p} passed, {total_f} FAILED  ({total_p+total_f} cases)\n{"="*86}')
        for tool in sorted(by):
            p, f = by[tool]
            mark = 'OK  ' if f == 0 else 'FAIL'
            print(f'  [{mark}] {tool:<34} {p:>4} pass  {f:>3} fail')
        fails = [r for r in self.results if not r[2]]
        if fails:
            print(f'\n{"-"*86}\nFAILURES ({len(fails)})\n{"-"*86}')
            for tool, case, _, got, want, note in fails:
                print(f'\n  {tool} :: {case}')
                if note:
                    print(f'     alteryx: {note}')
                print(f'     want: {want!r}')
                print(f'     got : {got!r}')
        return total_f
