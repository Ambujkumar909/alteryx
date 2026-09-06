import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import type { DType, Schema } from '../../shared/types';

const typeGlyph: Record<DType, string> = {
  string: 'Aa',
  int: '#',
  float: '#.',
  float32: '#.',
  decimal: '$',
  bool: 'T/F',
  date: '📅',
  datetime: '🕑',
};

interface Props {
  schema: Schema;
  multi: boolean;
  value: string | string[] | undefined;
  onChange: (v: string | string[]) => void;
}

export function ColumnPicker({ schema, multi, value, onChange }: Props) {
  const [open, setOpen] = useState(false);
  const [q, setQ] = useState('');
  const ref = useRef<HTMLDivElement>(null);
  const selected = multi ? ((value as string[]) ?? []) : value ? [value as string] : [];

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  const toggle = (name: string) => {
    if (multi) {
      const set = new Set(selected);
      set.has(name) ? set.delete(name) : set.add(name);
      onChange([...set]);
    } else {
      onChange(name);
      setOpen(false);
    }
  };

  const filtered = schema.filter((s) => s.name.toLowerCase().includes(q.toLowerCase()));
  const noSchema = schema.length === 0;

  return (
    <div className="v-colpick" ref={ref}>
      <button className={`v-colpick-btn ${open ? 'open' : ''}`} onClick={() => setOpen((o) => !o)} disabled={noSchema}>
        <span className="v-colpick-val">
          {noSchema ? (
            <span className="muted">Connect an input first</span>
          ) : selected.length === 0 ? (
            <span className="muted">{multi ? 'All columns' : 'Choose column…'}</span>
          ) : multi ? (
            <span className="v-colpick-chips">
              {selected.slice(0, 4).map((c) => (
                <span key={c} className="v-chip">
                  {c}
                </span>
              ))}
              {selected.length > 4 && <span className="v-chip more">+{selected.length - 4}</span>}
            </span>
          ) : (
            <span className="v-colpick-single">{selected[0]}</span>
          )}
        </span>
        <Icon name="ChevronDown" size={14} />
      </button>

      {open && (
        <div className="v-colpick-pop">
          <div className="v-colpick-search">
            <Icon name="Search" size={13} />
            <input autoFocus value={q} placeholder="Filter columns…" onChange={(e) => setQ(e.target.value)} />
            {multi && selected.length > 0 && (
              <button className="v-link" onClick={() => onChange([])}>
                Clear
              </button>
            )}
          </div>
          <div className="v-colpick-list">
            {filtered.map((s) => {
              const on = selected.includes(s.name);
              return (
                <button key={s.name} className={`v-colpick-item ${on ? 'on' : ''}`} onClick={() => toggle(s.name)}>
                  {multi && <span className={`v-check ${on ? 'on' : ''}`}>{on && <Icon name="Check" size={11} />}</span>}
                  <span className={`v-type-badge t-${s.type}`}>{typeGlyph[s.type]}</span>
                  <span className="v-colpick-name">{s.name}</span>
                  {!multi && on && <Icon name="Check" size={13} className="v-colpick-tick" />}
                </button>
              );
            })}
            {filtered.length === 0 && <div className="v-colpick-empty">No columns match.</div>}
          </div>
        </div>
      )}
    </div>
  );
}
