import { Icon } from '../../shared/ui/Icon';
import type { Schema } from '../../shared/types';

interface Key {
  column: string;
  dir: string;
}
interface Props {
  schema: Schema;
  value: Key[];
  onChange: (v: Key[]) => void;
}

export function SortListEditor({ schema, value, onChange }: Props) {
  const keys = value.length ? value : [{ column: '', dir: 'asc' }];
  const set = (i: number, patch: Partial<Key>) => onChange(keys.map((k, j) => (j === i ? { ...k, ...patch } : k)));
  const add = () => onChange([...keys, { column: schema[0]?.name ?? '', dir: 'asc' }]);
  const remove = (i: number) => onChange(keys.filter((_k, j) => j !== i));
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= keys.length) return;
    const next = [...keys];
    [next[i], next[j]] = [next[j]!, next[i]!];
    onChange(next);
  };

  return (
    <div className="v-agg">
      {keys.map((k, i) => (
        <div className="v-agg-row" key={i}>
          <span className="v-sort-pri num">{i + 1}</span>
          <div className="v-select-wrap grow">
            <select className="v-input v-select sm" value={k.column} onChange={(e) => set(i, { column: e.target.value })}>
              <option value="">column…</option>
              {schema.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
            <Icon name="ChevronDown" size={12} className="v-select-caret" />
          </div>
          <div className="v-select-wrap">
            <select className="v-input v-select sm" value={k.dir} onChange={(e) => set(i, { dir: e.target.value })} style={{ width: 92 }}>
              <option value="asc">Asc ↑</option>
              <option value="desc">Desc ↓</option>
            </select>
            <Icon name="ChevronDown" size={12} className="v-select-caret" />
          </div>
          <button className="v-btn icon ghost sm" onClick={() => move(i, -1)} title="Up" disabled={i === 0}>
            <Icon name="ChevronUp" size={13} />
          </button>
          <button className="v-btn icon ghost sm" onClick={() => remove(i)} title="Remove">
            <Icon name="X" size={13} />
          </button>
        </div>
      ))}
      <button className="v-btn sm" onClick={add} disabled={!schema.length}>
        <Icon name="Plus" size={13} /> Add sort key
      </button>
    </div>
  );
}
