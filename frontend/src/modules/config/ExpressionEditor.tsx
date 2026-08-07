import { useMemo, useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { validate, FUNCTION_NAMES } from '../../shared/expr';
import type { Schema } from '../../shared/types';

interface Props {
  schema: Schema;
  value: string;
  onChange: (v: string) => void;
}

/** Lightweight VEL editor: monospace input, live validation, and click-to-insert
 *  column + function chips with autocomplete. (Full Monaco loads in the engine build.) */
export function ExpressionEditor({ schema, value, onChange }: Props) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const [focus, setFocus] = useState(false);
  const error = useMemo(() => (value.trim() ? validate(value) : null), [value]);

  const insert = (text: string) => {
    const ta = ref.current;
    if (!ta) {
      onChange(value + text);
      return;
    }
    const start = ta.selectionStart ?? value.length;
    const end = ta.selectionEnd ?? value.length;
    const next = value.slice(0, start) + text + value.slice(end);
    onChange(next);
    requestAnimationFrame(() => {
      ta.focus();
      const pos = start + text.length;
      ta.setSelectionRange(pos, pos);
    });
  };

  return (
    <div className={`v-expr ${focus ? 'focus' : ''} ${error ? 'has-error' : value.trim() ? 'valid' : ''}`}>
      <div className="v-expr-head">
        <span className="v-expr-lang">
          <Icon name="FunctionSquare" size={12} /> VEL
        </span>
        {value.trim() &&
          (error ? (
            <span className="v-expr-status err">
              <Icon name="CircleAlert" size={12} /> {error}
            </span>
          ) : (
            <span className="v-expr-status ok">
              <Icon name="CircleCheck" size={12} /> valid
            </span>
          ))}
      </div>
      <textarea
        ref={ref}
        className="v-expr-input mono"
        rows={3}
        spellCheck={false}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onFocus={() => setFocus(true)}
        onBlur={() => setFocus(false)}
        placeholder={'e.g.  IF [Sales] > 1000 THEN "High" ELSE "Low" ENDIF'}
      />
      <div className="v-expr-chips">
        {schema.slice(0, 8).map((s) => (
          <button key={s.name} className="v-expr-chip col" onClick={() => insert(`[${s.name}]`)} title={`Insert [${s.name}]`}>
            {s.name}
          </button>
        ))}
      </div>
      <details className="v-expr-fns">
        <summary>
          <Icon name="Sigma" size={12} /> {FUNCTION_NAMES.length} functions
        </summary>
        <div className="v-expr-fnlist">
          {FUNCTION_NAMES.map((fn) => (
            <button key={fn} className="v-expr-chip fn" onClick={() => insert(`${fn}()`)}>
              {fn}
            </button>
          ))}
        </div>
      </details>
    </div>
  );
}
