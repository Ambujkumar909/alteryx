import { Icon } from '../../shared/ui/Icon';
import type { Schema } from '../../shared/types';
import { ExpressionEditor } from './ExpressionEditor';

interface F {
  target: string;
  type: string;
  expression: string;
}
interface Props {
  schema: Schema;
  value: F[];
  onChange: (v: F[]) => void;
}

const TYPES = ['auto', 'string', 'int', 'float', 'decimal', 'bool', 'date'];

export function FormulaListEditor({ schema, value, onChange }: Props) {
  const rows = value.length ? value : [{ target: 'NewField', type: 'auto', expression: '' }];
  const set = (i: number, patch: Partial<F>) => onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  const add = () => onChange([...rows, { target: `NewField${rows.length + 1}`, type: 'auto', expression: '' }]);
  const remove = (i: number) => onChange(rows.filter((_r, j) => j !== i));

  // schema seen by later expressions includes earlier targets
  const schemaAt = (i: number): Schema => [
    ...schema,
    ...rows.slice(0, i).filter((r) => r.target).map((r) => ({ name: r.target, type: 'string' as const })),
  ];

  return (
    <div className="v-flist">
      {rows.map((r, i) => (
        <div className="v-flist-row" key={i}>
          <div className="v-flist-head">
            <span className="v-flist-idx num">{i + 1}</span>
            <input
              className="v-input sm"
              value={r.target}
              placeholder="output column"
              onChange={(e) => set(i, { target: e.target.value })}
            />
            <div className="v-select-wrap">
              <select className="v-input v-select sm" value={r.type} onChange={(e) => set(i, { type: e.target.value })} style={{ width: 92 }}>
                {TYPES.map((t) => (
                  <option key={t} value={t}>
                    {t}
                  </option>
                ))}
              </select>
              <Icon name="ChevronDown" size={12} className="v-select-caret" />
            </div>
            <button className="v-btn icon ghost sm" onClick={() => remove(i)} title="Remove" disabled={rows.length === 1}>
              <Icon name="X" size={13} />
            </button>
          </div>
          <ExpressionEditor schema={schemaAt(i)} value={r.expression} onChange={(v) => set(i, { expression: v })} />
        </div>
      ))}
      <button className="v-btn sm" onClick={add}>
        <Icon name="Plus" size={13} /> Add expression
      </button>
    </div>
  );
}
