"""/api/run/graph — the Run button's engine-side whole-workflow execution.

Pins the behaviours that made the imported Performa run clean:
  - one NDJSON event per node, topological order
  - DISABLED tools are SKIPPED (Alteryx never runs them), not errored
  - everything downstream of a failed node is skipped, not cascade-errored
  - per-node counts match /api/run's counts (same compiled SQL, materialised)
  - multi-output tools report a count per consumed anchor
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from harness import API, auth_headers, Suite, WF as Wf, upload_csv, _post_json          # noqa: E402

S = Suite('/api/run/graph — whole-workflow engine run')
T = 'Run graph'

DS = upload_csv('graph_run.csv', 'a,b\n1,x\n2,y\n3,x\n4,z\n5,x\n')


def run_graph(wf, target=None):
    body = json.dumps({'workflow': wf, 'target': target}).encode()
    req = urllib.request.Request(API + '/api/run/graph', data=body,
                                 headers={'Content-Type': 'application/json', **auth_headers()})
    events = []
    with urllib.request.urlopen(req) as r:
        for line in r:
            events.append(json.loads(line))
    return events


def by_node(events, status=None):
    return {e['nodeId']: e for e in events
            if 'nodeId' in e and (status is None or e['status'] == status)}


# ---- happy path: input -> filter -> select, plus a DISABLED branch ---------
w = Wf()
src1 = w.src(DS)
w.node('velocity.filter', {'mode': 'basic', 'column': 'b', 'op': '==',
                           'value': 'x'}, nid='f')
w.node('velocity.select', {'grid': {'order': [], 'cols': {}}, 'unknown': True},
       nid='sel')
w.node('velocity.sort', {'keys': [{'column': 'a', 'dir': 'desc'}],
                         'disabled': True}, nid='off')
w.node('velocity.browse', {}, nid='offb')
w.edge(src1, 'f')
w.edge('f', 'sel', 'true')
w.edge('f', 'off', 'false')
w.edge('off', 'offb')
ev = run_graph(w.json())
done = by_node(ev, 'done')
skip = by_node(ev, 'skipped')
S.check(T, 'final summary event arrives', any(e.get('done') for e in ev), True)
S.check(T, 'input counted', done.get(src1, {}).get('rows'), 5)
S.check(T, 'filter counts BOTH consumed anchors',
        done.get('f', {}).get('counts'), {'false': 2, 'true': 3})
S.check(T, 'select sees the true branch', done.get('sel', {}).get('rows'), 3)
S.check(T, 'a DISABLED tool is skipped, not errored',
        skip.get('off', {}).get('reason'), 'switched off (disabled container)')
S.check(T, 'the disabled branch browse errors or skips without killing the run',
        'offb' in by_node(ev, 'error') or 'offb' in skip, True)
S.check(T, 'no error events on the live branch',
        [n for n in by_node(ev, 'error') if n in (src1, 'f', 'sel')], [])

# ---- error isolation: bad node kills ONLY its descendants -------------------
w2 = Wf()
src2 = w2.src(DS)
w2.node('velocity.formula', {'formulas': [{'target': 'c', 'enabled': True,
                                           'expression': '[no_such_col] + 1'}]},
        nid='bad')
w2.node('velocity.browse', {}, nid='after')
w2.node('velocity.sort', {'keys': [{'column': 'a', 'dir': 'asc'}]}, nid='side')
w2.edge(src2, 'bad')
w2.edge('bad', 'after')
w2.edge(src2, 'side')
ev2 = run_graph(w2.json())
S.check(T, 'the broken formula reports ONE error',
        list(by_node(ev2, 'error')), ['bad'])
S.check(T, 'its descendant is skipped (upstream error), not errored',
        by_node(ev2, 'skipped').get('after', {}).get('reason'), 'upstream error')
S.check(T, 'the independent branch still runs',
        by_node(ev2, 'done').get('side', {}).get('rows'), 5)

# ---- target (Run to node) runs only the ancestors ---------------------------
ev3 = run_graph(w2.json(), target='side')
S.check(T, 'Run-to-node touches only the ancestors',
        sorted(by_node(ev3).keys()), sorted([src2, 'side']))

# ---- counts agree with /api/run (materialised == recompiled) ----------------
one = _post_json('/api/run', {'workflow': w.json(), 'nodeId': 'sel',
                              'anchor': 'output', 'limit': 1})
S.check(T, 'graph-run count == /api/run count for the same node',
        done.get('sel', {}).get('rows'), one['total'])

# ---- Detour: the switched-off side does not run; Detour End takes the live one ----
w4 = Wf()
s4 = w4.src(DS)
w4.node('velocity.detour', {'right': True}, nid='dt')
w4.node('velocity.sort', {'keys': [{'column': 'a', 'dir': 'desc'}]}, nid='lside')
w4.node('velocity.filter', {'mode': 'basic', 'column': 'b', 'op': '==', 'value': 'x'}, nid='rside')
w4.node('velocity.detourend', {}, nid='de')
w4.edge(s4, 'dt')
w4.edge('dt', 'lside', 'left')
w4.edge('dt', 'rside', 'right')
w4.edge('lside', 'de', 'output', 'left')
w4.edge('rside', 'de', 'output', 'right')
ev4 = run_graph(w4.json())
S.check(T, 'Detour: the left side is skipped', by_node(ev4, 'skipped').get('lside', {}).get('reason', '')[:8], 'detoured')
S.check(T, 'Detour End passes the live right side', by_node(ev4, 'done').get('de', {}).get('rows'), 3)

# ---- Message / Test: Results-window messages ride on the done event ----------
w5 = Wf()
s5 = w5.src(DS)
w5.node('velocity.message', {'when': 'Filter', 'filter': '[a] > 3', 'type': 'Warning',
                             'expression': '"row " + ToString([_RecordNumber_])'}, nid='msg')
w5.node('velocity.test', {'tests': 'five | #1 | RecCountValue | 5\nsix | #1 | RecCountValue | 6',
                          'dontReportSubsequent': False}, nid='tst')
w5.edge(s5, 'msg')
w5.edge('msg', 'tst')
done5 = by_node(run_graph(w5.json()), 'done')
S.check(T, 'Message writes one line per matching row', done5.get('msg', {}).get('messages'),
        [{'level': 'warn', 'text': 'row 4'}, {'level': 'warn', 'text': 'row 5'}])
S.check(T, 'Test reports only the failed test, in Designer wording', done5.get('tst', {}).get('messages'),
        [{'level': 'error', 'text': 'The test "six" failed: ExpectedNumRecords==6, NumRecords(#1)==5'}])

sys.exit(1 if S.summary() else 0)
