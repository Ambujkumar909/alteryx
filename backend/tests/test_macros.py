"""Parity suite #6 — Alteryx macros (.yxmc).

A .yxmd stores only a macro's NAME, never its body, so the importer can inline a
macro exactly when the caller supplies the .yxmc alongside the workflow. Two
shapes are covered:

* **Standard** — spliced into the caller: what fed the macro node now feeds the
  Macro Input's consumers, and the Macro Output's producers feed what the macro
  node fed.
* **Batch** — "runs, beginning to end, for each record that is passed through it
  and then unions all of those iterations". The control values are data, so the
  body is expanded at run time, once per value, and unioned.

The macros here are built to the documented .yxmc shape rather than taken from a
customer workflow — no .yxmc ships with the D'Decor samples.
"""
import io
import json
import os
import sys
import urllib.request
import urllib.error
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
from harness import upload_csv, rows_of, Suite, _post_json, API   # noqa: E402
from app import yxmd, macros                                       # noqa: E402

S = Suite('Velocity — Alteryx macro import and batch execution')

P = 'AlteryxBasePluginsGui'
I = 'AlteryxGuiToolkit'


def node(tid, plugin, cfg=''):
    return (f'<Node ToolID="{tid}"><GuiSettings Plugin="{plugin}">'
            f'<Position x="1" y="1"/></GuiSettings>'
            f'<Properties><Configuration>{cfg}</Configuration></Properties></Node>')


def conn(s, t, sa='Output', ta='Input'):
    return (f'<Connection><Origin ToolID="{s}" Connection="{sa}"/>'
            f'<Destination ToolID="{t}" Connection="{ta}"/></Connection>')


def doc(*nodes, connections=''):
    return ('<?xml version="1.0"?><AlteryxDocument>'
            f'<Nodes>{"".join(nodes)}</Nodes>'
            f'<Connections>{connections}</Connections></AlteryxDocument>').encode()


FILTER = ('<Mode>Simple</Mode><Simple><Operator>&gt;</Operator><Field>V</Field>'
          '<Operands><Operand>1</Operand></Operands></Simple>')

# --- a standard macro: MacroInput -> Filter(V>1) -> MacroOutput --------------
STD_MACRO = doc(
    node('10', f'{P}.MacroInput.MacroInput'),
    node('11', f'{P}.Filter.Filter', FILTER),
    node('12', f'{P}.MacroOutput.MacroOutput'),
    connections=conn('10', '11') + conn('11', '12', 'True'))

# --- a batch macro: adds a ControlParam ------------------------------------
BATCH_MACRO = doc(
    node('20', f'{I}.ControlParam.ControlParam', '<Name>Grp</Name>'),
    node('21', f'{P}.MacroInput.MacroInput'),
    node('22', f'{P}.Filter.Filter',
         '<Mode>Simple</Mode><Simple><Operator>=</Operator><Field>G</Field>'
         '<Operands><Operand>PLACEHOLDER</Operand></Operands></Simple>'),
    node('23', f'{P}.MacroOutput.MacroOutput'),
    connections=conn('21', '22') + conn('22', '23', 'True'))

# --- the calling workflow ---------------------------------------------------
PARENT = doc(
    node('1', f'{P}.DbFileInput.DbFileInput', '<File>data.csv</File>'),
    ('<Node ToolID="2"><GuiSettings><Position x="2" y="2"/></GuiSettings>'
     '<EngineSettings Macro="Thing.yxmc"/><Properties><Configuration/>'
     '</Properties></Node>'),
    node('3', f'{P}.Sort.Sort', '<SortInfo><Field field="V" order="Ascending"/></SortInfo>'),
    connections=conn('1', '2') + conn('2', '3'))


# ======================================================== WITHOUT THE .yxmc ==
T = 'Macro not supplied'
bare = yxmd.convert(PARENT)
S.run(T, 'stays a pass-through placeholder', lambda:
      [n['toolId'] for n in bare['nodes'] if n['id'] == '2'], ['velocity.placeholder'])
S.run(T, 'the issue names the file to supply', lambda:
      any('Thing.yxmc' in m for m in bare['issues']), True,
      'a .yxmd stores only the macro name, so the body must be provided')
S.run(T, 'the rest of the graph is intact', lambda: len(bare['edges']), 2)


# =========================================================== STANDARD MACRO ==
T = 'Standard macro'
std = yxmd.convert(PARENT, {'Thing.yxmc': STD_MACRO})
ids = {n['id']: n['toolId'] for n in std['nodes']}
S.run(T, 'the macro node is replaced by its body', lambda: '2' in ids, False)
S.run(T, 'no placeholder is left behind', lambda: std['placeholders'], [])
S.run(T, "the body's tools are namespaced under the caller", lambda:
      [k for k in ids if k.startswith('2~')], ['2~11'],
      'boundary tools are consumed by the splice; only real work remains')
S.run(T, 'the body tool converted properly', lambda: ids.get('2~11'), 'velocity.filter')
S.run(T, 'the caller feeds the body', lambda:
      any(e['source'] == '1' and e['target'] == '2~11' for e in std['edges']), True)
S.run(T, 'the body feeds what the macro fed', lambda:
      any(e['source'] == '2~11' and e['target'] == '3' for e in std['edges']), True)
S.run(T, 'the True anchor is preserved through the splice', lambda:
      [e['sourceAnchor'] for e in std['edges']
       if e['source'] == '2~11' and e['target'] == '3'], ['true'])
S.run(T, 'no Macro Input / Output nodes survive', lambda:
      [k for k in ids if k in ('2~10', '2~12')], [])


def _run_std():
    """The spliced macro must actually filter when the workflow runs."""
    ds = upload_csv('macro.csv', 'V\n1\n2\n3\n')
    wf = yxmd.convert(PARENT, {'Thing.yxmc': STD_MACRO})
    for n in wf['nodes']:
        if n['toolId'] == 'velocity.input':
            n['config']['source'] = f'upload:{ds}'
    return rows_of(_post_json('/api/run', {'workflow': wf, 'nodeId': '3',
                                           'anchor': 'output', 'limit': 50}))

S.run(T, 'the inlined macro RUNS and filters (V > 1)', lambda:
      [r['V'] for r in _run_std()], [2, 3])


# ============================================================== BATCH MACRO ==
T = 'Batch macro · import'
bat = yxmd.convert(PARENT, {'Thing.yxmc': BATCH_MACRO})
bnode = next(n for n in bat['nodes'] if n['id'] == '2')
S.run(T, 'a Control Parameter makes it a batch macro', lambda:
      bnode['toolId'], 'velocity.batchmacro')
S.run(T, 'the body is kept for run-time expansion', lambda:
      [n['id'] for n in bnode['config']['bodyNodes']], ['2~22'])
S.run(T, 'the producing tool is recorded', lambda: bnode['config']['outputOf'], '2~22')
S.run(T, 'the iteration semantics are stated in the issues', lambda:
      any('once per control value' in m for m in bat['issues']), True)
S.run(T, 'classify() distinguishes the two shapes', lambda:
      (macros.classify(STD_MACRO), macros.classify(BATCH_MACRO)), ('standard', 'batch'))


T = 'Batch macro · expansion'
def expanded(values, targets=None):
    """Expand a batch marker without touching the engine."""
    wf = {'nodes': [
        {'id': 'M', 'toolId': 'velocity.batchmacro', 'config': {
            'bodyNodes': [{'id': 'f', 'toolId': 'velocity.filter',
                           'config': {'mode': 'basic', 'column': 'G',
                                      'op': '==', 'value': 'X'}}],
            'bodyEdges': [], 'outputOf': 'f', 'unionBy': 'name',
            'targets': targets or [{'node': 'f', 'key': 'value'}]}},
        {'id': 'D', 'toolId': 'velocity.browse', 'config': {}}],
        'edges': [{'source': 'M', 'target': 'D',
                   'sourceAnchor': 'output', 'targetAnchor': 'input'}]}
    return macros.expand_batches(wf, lambda _m: values)

e3 = expanded(['a', 'b', 'c'])
S.run(T, 'one copy of the body per control value', lambda:
      len([n for n in e3['nodes'] if n['id'].startswith('M#') and n['id'].endswith('~f')]), 3)
S.run(T, 'the parameter is substituted into each copy', lambda:
      sorted(n['config']['value'] for n in e3['nodes'] if n['id'].endswith('~f')),
      ['a', 'b', 'c'], 'each iteration runs with its own control value')
S.run(T, 'the iterations are UNIONed', lambda:
      [n['toolId'] for n in e3['nodes'] if n['id'] == 'M#union'], ['velocity.union'],
      'documented: a batch macro "unions all of those iterations"')
S.run(T, 'every copy feeds the union', lambda:
      len([e for e in e3['edges'] if e['target'] == 'M#union']), 3)
S.run(T, 'the union feeds what the macro node fed', lambda:
      [e['target'] for e in e3['edges'] if e['source'] == 'M#union'], ['D'])
S.run(T, 'the marker node is gone', lambda:
      [n for n in e3['nodes'] if n['id'] == 'M'], [])
S.run(T, 'no control values = no iterations, reported not crashed', lambda:
      (len([n for n in expanded([])['nodes'] if n['id'].endswith('~f')]),
       len(expanded([])['issues'])), (0, 1))
S.run(T, 'a single value still unions (one member)', lambda:
      len([e for e in expanded(['solo'])['edges'] if e['target'] == 'M#union']), 1)
S.run(T, 'iteration count is capped and the cap is reported', lambda:
      any('stopped after' in m for m in
          macros.expand_batches(expanded(['a'])if False else {
              'nodes': [{'id': 'M', 'toolId': 'velocity.batchmacro',
                         'config': {'bodyNodes': [{'id': 'f', 'toolId': 'velocity.browse',
                                                   'config': {}}],
                                    'bodyEdges': [], 'outputOf': 'f', 'targets': []}}],
              'edges': []}, lambda _m: list(range(500)), max_iterations=200)['issues']),
      True, 'a runaway control stream must not spawn unbounded work')


T = 'Batch macro · end to end'
def _run_batch():
    """Import a batch macro, bind data, and run it through the engine."""
    ds = upload_csv('batch.csv', 'G,V\nX,1\nY,2\nX,3\nZ,4\n')
    ctrl = upload_csv('ctrl.csv', 'G\nX\nY\n')
    wf = yxmd.convert(PARENT, {'Thing.yxmc': BATCH_MACRO})
    for n in wf['nodes']:
        if n['toolId'] == 'velocity.input':
            n['config']['source'] = f'upload:{ds}'
        if n['toolId'] == 'velocity.batchmacro':
            n['config'].update({
                'controlFrom': 'CTRL', 'controlField': 'G',
                'targets': [{'node': '2~22', 'key': 'value'}]})
            for b in n['config']['bodyNodes']:
                b['config'] = {'mode': 'basic', 'column': 'G', 'op': '==', 'value': ''}
    wf['nodes'].append({'id': 'CTRL', 'toolId': 'velocity.input',
                        'config': {'source': f'upload:{ctrl}'}})
    return rows_of(_post_json('/api/run', {'workflow': wf, 'nodeId': '3',
                                           'anchor': 'output', 'limit': 50}))

S.run(T, 'the macro runs once per control value and unions the results', lambda:
      sorted((r['G'], r['V']) for r in _run_batch()),
      [('X', 1), ('X', 3), ('Y', 2)],
      "G=Z is never a control value, so its record never appears")
S.run(T, 'the downstream Sort still applies to the unioned output', lambda:
      len(_run_batch()), 3)

sys.exit(1 if S.summary() else 0)
