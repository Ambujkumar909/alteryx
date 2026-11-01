/* Find and Replace window (Designer: Edit > Find Ctrl+F / Replace Ctrl+H). */
import { useMemo, useState } from 'react';
import { create } from 'zustand';
import { useReactFlow } from '@xyflow/react';
import { Icon } from '../shared/ui/Icon';
import { useStore } from '../shared/store';
import { getTool } from '../shared/registry';
import { findInWorkflow, replaceInWorkflow } from '../shared/findReplace';

type Mode = 'find' | 'replace';
export const useFind = create<{ mode: Mode | null; open: (m: Mode | null) => void }>((set) => ({
  mode: null,
  open: (mode) => set({ mode }),
}));

export function FindReplace() {
  const mode = useFind((s) => s.mode);
  const open = useFind((s) => s.open);
  const wf = useStore((s) => s.workflow);
  const selectNode = useStore((s) => s.selectNode);
  const { fitView } = useReactFlow();
  const [q, setQ] = useState('');
  const [repl, setRepl] = useState('');
  const [matchCase, setMatchCase] = useState(false);
  const [wholeWord, setWholeWord] = useState(false);
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const opts = { matchCase, wholeWord };
  const hits = useMemo(() => findInWorkflow(wf, q, { matchCase, wholeWord }), [wf, q, matchCase, wholeWord]);
  const tools = [...new Set(hits.map((h) => h.nodeId))];
  if (!mode) return null;

  const name = (id: string) => {
    const n = wf.nodes.find((x) => x.id === id);
    return `${n?.label || getTool(n?.toolId ?? '')?.name || 'Tool'} (${id})`;
  };
  const go = (id: string) => {
    selectNode(id);
    void fitView({ nodes: [{ id }], duration: 300, maxZoom: 1.2 });
  };
  const replace = (only?: Set<string>) =>
    useStore.setState((s) => ({ workflow: replaceInWorkflow(s.workflow, q, repl, opts, only) }));

  return (
    <div className="v-cmdk-scrim" onMouseDown={() => open(null)}>
      <div className="v-cmdk v-find" onMouseDown={(e) => e.stopPropagation()}>
        <div className="v-find-tabs">
          {(['find', 'replace'] as Mode[]).map((m) => (
            <button key={m} className={mode === m ? 'on' : ''} onClick={() => open(m)}>
              {m === 'find' ? 'Find' : 'Replace'}
            </button>
          ))}
          <button className="v-btn icon ghost" title="Close" onClick={() => open(null)}>
            <Icon name="X" size={14} />
          </button>
        </div>
        <div className="v-cmdk-input">
          <Icon name="Search" size={16} />
          <input autoFocus value={q} onChange={(e) => setQ(e.target.value)} placeholder="Find what"
            onKeyDown={(e) => e.key === 'Escape' && open(null)} />
        </div>
        {mode === 'replace' && (
          <div className="v-cmdk-input">
            <Icon name="Replace" size={16} />
            <input value={repl} onChange={(e) => setRepl(e.target.value)} placeholder="Replace with" />
          </div>
        )}
        <div className="v-find-opts">
          <label><input type="checkbox" checked={matchCase} onChange={(e) => setMatchCase(e.target.checked)} /> Match case</label>
          <label><input type="checkbox" checked={wholeWord} onChange={(e) => setWholeWord(e.target.checked)} /> Whole word</label>
          <span>{q ? `${hits.length} match${hits.length === 1 ? '' : 'es'} in ${tools.length} tool${tools.length === 1 ? '' : 's'}` : ''}</span>
        </div>
        <div className="v-cmdk-list">
          {tools.map((id) => (
            <div key={id} className="v-cmdk-row" onClick={() => go(id)}>
              {mode === 'replace' && (
                <input type="checkbox" checked={picked.has(id)} onClick={(e) => e.stopPropagation()}
                  onChange={(e) => {
                    const s = new Set(picked);
                    if (e.target.checked) s.add(id);
                    else s.delete(id);
                    setPicked(s);
                  }} />
              )}
              <div className="v-cmdk-txt">
                <div className="v-cmdk-name">{name(id)}</div>
                {hits.filter((h) => h.nodeId === id).map((h, i) => (
                  <div key={i} className="v-cmdk-blurb" title={h.text}>
                    <b>{h.path}</b>: {h.text.length > 120 ? `${h.text.slice(0, 120)}…` : h.text}
                  </div>
                ))}
              </div>
            </div>
          ))}
        </div>
        {mode === 'replace' && (
          <div className="v-cmdk-foot">
            <button className="v-btn sm" disabled={!q || picked.size === 0} onClick={() => replace(picked)}>
              Replace in selected ({picked.size})
            </button>
            <button className="v-btn sm" disabled={!q || hits.length === 0} onClick={() => replace()}>
              Replace all
            </button>
          </div>
        )}
      </div>
    </div>
  );
}
