import { useEffect, useMemo, useRef, useState } from 'react';
import { Icon } from '../shared/ui/Icon';
import { useStore } from '../shared/store';
import { TOOLS, CATEGORIES, categoryColorVar } from '../shared/registry';
import type { ToolMeta } from '../shared/types';

type Item =
  | { kind: 'tool'; tool: ToolMeta }
  | { kind: 'action'; id: string; name: string; icon: string; run: () => void };

export function CommandPalette() {
  const open = useStore((s) => s.paletteOpen);
  const setPalette = useStore((s) => s.setPalette);
  const addNode = useStore((s) => s.addNode);
  const run = useStore((s) => s.run);
  const newWorkflow = useStore((s) => s.newWorkflow);
  const clearRun = useStore((s) => s.clearRun);

  const [q, setQ] = useState('');
  const [active, setActive] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  const actions: Item[] = useMemo(
    () => [
      { kind: 'action', id: 'run', name: 'Run workflow', icon: 'Play', run: () => void run() },
      { kind: 'action', id: 'input', name: 'Add Input Data', icon: 'Database', run: () => addNode('velocity.input', 320, 240) },
      { kind: 'action', id: 'new', name: 'New workflow', icon: 'FilePlus2', run: newWorkflow },
      { kind: 'action', id: 'reset', name: 'Reset run state', icon: 'RotateCcw', run: clearRun },
    ],
    [run, addNode, newWorkflow, clearRun],
  );

  const results: Item[] = useMemo(() => {
    const query = q.trim().toLowerCase();
    const toolItems: Item[] = TOOLS.map((tool) => ({ kind: 'tool', tool }));
    const all = [...actions, ...toolItems];
    if (!query) return all.slice(0, 60);
    const scored = all
      .map((it) => {
        const name = it.kind === 'tool' ? it.tool.name : it.name;
        const blurb = it.kind === 'tool' ? it.tool.blurb : '';
        const hay = `${name} ${blurb}`.toLowerCase();
        let score = -1;
        if (name.toLowerCase().startsWith(query)) score = 100;
        else if (name.toLowerCase().includes(query)) score = 60;
        else if (hay.includes(query)) score = 30;
        return { it, score };
      })
      .filter((x) => x.score >= 0)
      .sort((a, b) => b.score - a.score)
      .map((x) => x.it);
    return scored.slice(0, 60);
  }, [q, actions]);

  useEffect(() => setActive(0), [q, open]);

  useEffect(() => {
    if (!open) {
      setQ('');
      return;
    }
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setPalette(false);
      else if (e.key === 'ArrowDown') {
        e.preventDefault();
        setActive((a) => Math.min(results.length - 1, a + 1));
      } else if (e.key === 'ArrowUp') {
        e.preventDefault();
        setActive((a) => Math.max(0, a - 1));
      } else if (e.key === 'Enter') {
        e.preventDefault();
        pick(results[active]);
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, results, active]);

  useEffect(() => {
    const el = listRef.current?.querySelector('.v-cmdk-row.active');
    el?.scrollIntoView({ block: 'nearest' });
  }, [active]);

  if (!open) return null;

  const pick = (it?: Item) => {
    if (!it) return;
    if (it.kind === 'tool') addNode(it.tool.toolId, 320, 240);
    else it.run();
    setPalette(false);
  };

  const hl = (text: string) => {
    const query = q.trim();
    if (!query) return text;
    const i = text.toLowerCase().indexOf(query.toLowerCase());
    if (i < 0) return text;
    return (
      <>
        {text.slice(0, i)}
        <span className="hl">{text.slice(i, i + query.length)}</span>
        {text.slice(i + query.length)}
      </>
    );
  };

  return (
    <div className="v-cmdk-scrim" onMouseDown={() => setPalette(false)}>
      <div className="v-cmdk" onMouseDown={(e) => e.stopPropagation()}>
        <div className="v-cmdk-input">
          <Icon name="Search" size={18} color="var(--v-text-muted)" />
          <input autoFocus value={q} placeholder="Search 124 tools and actions…" onChange={(e) => setQ(e.target.value)} />
          <kbd style={{ fontSize: 10, color: 'var(--v-text-muted)' }}>ESC</kbd>
        </div>
        <div className="v-cmdk-list" ref={listRef}>
          {results.length === 0 && <div className="v-cmdk-empty">No matches for “{q}”.</div>}
          {results.map((it, i) => {
            const isTool = it.kind === 'tool';
            const name = isTool ? it.tool.name : it.name;
            const icon = isTool ? it.tool.icon : it.icon;
            const blurb = isTool ? it.tool.blurb : 'Action';
            const color = isTool ? `var(${categoryColorVar(it.tool.category)})` : 'var(--v-brand)';
            const cat = isTool ? CATEGORIES.find((c) => c.id === it.tool.category)?.label : 'Command';
            return (
              <div
                key={isTool ? it.tool.toolId : it.id}
                className={`v-cmdk-row ${i === active ? 'active' : ''}`}
                onMouseEnter={() => setActive(i)}
                onClick={() => pick(it)}
              >
                <span className="v-cmdk-ico" style={{ color, background: `color-mix(in srgb, ${color} 14%, transparent)`, border: `1px solid color-mix(in srgb, ${color} 30%, transparent)` }}>
                  <Icon name={icon} size={16} />
                </span>
                <div className="v-cmdk-txt">
                  <div className="v-cmdk-name">{hl(name)}</div>
                  <div className="v-cmdk-blurb">{blurb}</div>
                </div>
                <span className="v-cmdk-cat">{cat}</span>
              </div>
            );
          })}
        </div>
        <div className="v-cmdk-foot">
          <span>
            <kbd>↑↓</kbd>navigate
          </span>
          <span>
            <kbd>↵</kbd>add to canvas
          </span>
          <span>
            <kbd>esc</kbd>close
          </span>
        </div>
      </div>
    </div>
  );
}
