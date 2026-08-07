import { Icon } from '../../shared/ui/Icon';
import type { Schema } from '../../shared/types';

interface Agg {
  column: string;
  fn: string;
  as?: string;
}
interface Props {
  schema: Schema;
  value: Agg[];
  onChange: (v: Agg[]) => void;
}

const FNS = [
  'sum',
  'avg',
  'product',
  'min',
  'max',
  'count',
  'countdistinct',
  'countnonnull',
  'countnull',
  'countblank',
  'countnonblank',
  'median',
  'mode',
  'p25',
  'p75',
  'p90',
  'std',
  'variance',
  'first',
  'last',
  'longest',
  'shortest',
  'concat',
  'concatdistinct',
];

export function AggListEditor({ schema, value, onChange }: Props) {
  const rows = value.length ? value : [];

  const update = (i: number, patch: Partial<Agg>) => {
    const next = rows.map((r, j) => (j === i ? { ...r, ...patch } : r));
    // auto-name
    const row = next[i]!;
    if (patch.column || patch.fn) row.as = `${row.fn}_${row.column}`;
    onChange(next);
  };
  const add = () => {
    const col = schema[0]?.name ?? 'value';
    onChange([...rows, { column: col, fn: 'sum', as: `sum_${col}` }]);
  };
  const remove = (i: number) => onChange(rows.filter((_r, j) => j !== i));

  return (
    <div className="v-agg">
      {rows.map((r, i) => (
        <div className="v-agg-row" key={i}>
          <div className="v-select-wrap grow">
            <select className="v-input v-select sm" value={r.fn} onChange={(e) => update(i, { fn: e.target.value })}>
              {FNS.map((f) => (
                <option key={f} value={f}>
                  {f}
                </option>
              ))}
            </select>
            <Icon name="ChevronDown" size={12} className="v-select-caret" />
          </div>
          <span className="v-agg-of">of</span>
          <div className="v-select-wrap grow">
            <select className="v-input v-select sm" value={r.column} onChange={(e) => update(i, { column: e.target.value })}>
              {schema.length === 0 && <option value={r.column}>{r.column}</option>}
              {schema.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name}
                </option>
              ))}
            </select>
            <Icon name="ChevronDown" size={12} className="v-select-caret" />
          </div>
          <button className="v-btn icon ghost sm" onClick={() => remove(i)} title="Remove">
            <Icon name="X" size={13} />
          </button>
        </div>
      ))}
      {rows.length > 0 && (
        <div className="v-agg-names">
          {rows.map((r, i) => (
            <input
              key={i}
              className="v-input sm mono"
              value={r.as ?? ''}
              placeholder="output name"
              onChange={(e) => onChange(rows.map((x, j) => (j === i ? { ...x, as: e.target.value } : x)))}
            />
          ))}
        </div>
      )}
      <button className="v-btn sm" onClick={add} disabled={schema.length === 0}>
        <Icon name="Plus" size={13} /> Add aggregation
      </button>
    </div>
  );
}
