import { Icon } from '../../shared/ui/Icon';
import type { DType, Schema } from '../../shared/types';

interface ColCfg {
  keep: boolean;
  rename?: string;
  type?: string;
}
export interface SelectValue {
  cols: Record<string, ColCfg>;
  order: string[];
}
interface Props {
  schema: Schema;
  value: SelectValue | undefined;
  onChange: (v: SelectValue) => void;
}

const TYPES = ['string', 'int', 'float', 'float32', 'decimal', 'bool', 'date', 'datetime'];

export function SelectGridEditor({ schema, value, onChange }: Props) {
  if (!schema.length) return <div className="v-config-hint">Connect an input to configure columns.</div>;

  const cols = value?.cols ?? {};
  // display order = saved order (filtered to existing) + any new schema cols appended
  const saved = (value?.order ?? []).filter((n) => schema.some((s) => s.name === n));
  const order = [...saved, ...schema.filter((s) => !saved.includes(s.name)).map((s) => s.name)];

  const cfgOf = (name: string): ColCfg => cols[name] ?? { keep: true };
  const commit = (nextCols: Record<string, ColCfg>, nextOrder = order) => onChange({ cols: nextCols, order: nextOrder });
  const set = (name: string, patch: Partial<ColCfg>) => commit({ ...cols, [name]: { ...cfgOf(name), ...patch } });
  const setAll = (keep: boolean) => {
    const next: Record<string, ColCfg> = {};
    order.forEach((n) => (next[n] = { ...cfgOf(n), keep }));
    commit(next);
  };
  const move = (i: number, d: number) => {
    const j = i + d;
    if (j < 0 || j >= order.length) return;
    const next = [...order];
    [next[i], next[j]] = [next[j]!, next[i]!];
    commit(cols, next);
  };

  return (
    <div className="v-selgrid">
      <div className="v-selgrid-bar">
        <button className="v-link" onClick={() => setAll(true)}>
          Select all
        </button>
        <button className="v-link" onClick={() => setAll(false)}>
          Deselect all
        </button>
      </div>
      <div className="v-selgrid-rows">
        {order.map((name, i) => {
          const c = cfgOf(name);
          const orig = schema.find((s) => s.name === name);
          return (
            <div className={`v-selgrid-row ${c.keep === false ? 'off' : ''}`} key={name}>
              <button className={`v-check ${c.keep !== false ? 'on' : ''}`} onClick={() => set(name, { keep: c.keep === false })}>
                {c.keep !== false && <Icon name="Check" size={11} />}
              </button>
              <span className="v-selgrid-orig mono" title={name}>
                {name}
              </span>
              <input
                className="v-input sm v-selgrid-rename"
                value={c.rename ?? ''}
                placeholder={name}
                onChange={(e) => set(name, { rename: e.target.value })}
              />
              <div className="v-select-wrap">
                <select
                  className="v-input v-select sm"
                  value={c.type ?? orig?.type ?? 'string'}
                  onChange={(e) => set(name, { type: e.target.value as DType })}
                  style={{ width: 84 }}
                >
                  {TYPES.map((t) => (
                    <option key={t} value={t}>
                      {t}
                    </option>
                  ))}
                </select>
                <Icon name="ChevronDown" size={12} className="v-select-caret" />
              </div>
              <button className="v-btn icon ghost sm" onClick={() => move(i, -1)} disabled={i === 0} title="Up">
                <Icon name="ChevronUp" size={13} />
              </button>
              <button className="v-btn icon ghost sm" onClick={() => move(i, 1)} disabled={i === order.length - 1} title="Down">
                <Icon name="ChevronDown" size={13} />
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
