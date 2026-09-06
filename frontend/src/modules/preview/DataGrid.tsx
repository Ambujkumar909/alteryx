import { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import type { Cell, DType, Table } from '../../shared/types';

const typeGlyph: Record<DType, string> = {
  string: 'Aa',
  int: '#',
  float: '#.',
  float32: '#.',
  decimal: '$',
  bool: '01',
  date: 'dt',
  datetime: 'ts',
};

interface ColProfile {
  nulls: number;
  distinct: number;
  total: number;
}

export function DataGrid({ table, nodeId, anchor }: { table: Table; nodeId?: string; anchor?: string }) {
  const parentRef = useRef<HTMLDivElement>(null);
  const { schema, rows } = table;
  const backendReady = useStore((s) => s.backendReady);
  const ensureProfile = useStore((s) => s.ensureProfile);

  // sample stats from the preview rows — fast, but only a fallback (marked ~approx)
  const sample = useMemo<Record<string, ColProfile>>(() => {
    const p: Record<string, ColProfile> = {};
    const cap = Math.min(rows.length, 4000);
    for (const s of schema) {
      let nulls = 0;
      const seen = new Set<string>();
      for (let i = 0; i < cap; i++) {
        const v = rows[i]![s.name];
        if (v === null || v === '' || v === undefined) nulls++;
        else seen.add(String(v));
      }
      p[s.name] = { nulls, distinct: seen.size, total: cap };
    }
    return p;
  }, [schema, rows]);

  // real full-dataset stats via the SAME cached profile the Profile tab uses
  const [full, setFull] = useState<Record<string, ColProfile> | null>(null);
  useEffect(() => {
    setFull(null); // clear stale stats immediately when the previewed node/data changes
    if (!backendReady || !nodeId) return;
    let cancelled = false;
    void ensureProfile(nodeId, anchor ?? 'output').then((res) => {
      if (cancelled || !res) return;
      const m: Record<string, ColProfile> = {};
      for (const c of res.columns) m[c.name] = { nulls: c.nulls, distinct: c.distinct, total: c.count };
      setFull(m);
    });
    return () => {
      cancelled = true;
    };
  }, [backendReady, nodeId, anchor, ensureProfile, table]);

  const ZERO: ColProfile = { nulls: 0, distinct: 0, total: 0 };

  const rowVirtualizer = useVirtualizer({
    count: rows.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 30,
    overscan: 14,
  });

  const colWidth = (name: string, type: DType): number => {
    const base = Math.max(name.length * 8 + 60, 108);
    if (type === 'string') return Math.min(base + 40, 260);
    return Math.min(base, 180);
  };
  const widths = schema.map((s) => colWidth(s.name, s.type));
  const totalWidth = widths.reduce((a, b) => a + b, 0) + 56;

  if (schema.length === 0) {
    return (
      <div className="v-grid-empty">
        <Icon name="TableProperties" size={26} />
        <p>No data to preview. Run the workflow or click a node's preview.</p>
      </div>
    );
  }

  const items = rowVirtualizer.getVirtualItems();

  return (
    <div className="v-grid" ref={parentRef}>
      <div className="v-grid-inner" style={{ width: totalWidth, height: rowVirtualizer.getTotalSize() + 62 }}>
        {/* header */}
        <div className="v-grid-head" style={{ width: totalWidth }}>
          <div className="v-grid-cell idx head">#</div>
          {schema.map((s, i) => {
            // per-column: prefer the full-dataset stat; fall back to sample; never crash
            const fp = full?.[s.name];
            const prof = fp ?? sample[s.name] ?? ZERO;
            const approx = !fp;
            const nullPct = prof.total ? Math.round((prof.nulls / prof.total) * 100) : 0;
            return (
              <div className="v-grid-cell head" key={s.name} style={{ width: widths[i] }}>
                <div className="v-grid-colname">
                  <span className={`v-type-badge t-${s.type}`}>{typeGlyph[s.type]}</span>
                  <span className="v-grid-colttl" title={s.name}>
                    {s.name}
                  </span>
                </div>
                <div
                  className="v-grid-colprof"
                  title={`${nullPct}% null · ${prof.distinct.toLocaleString()} distinct${approx ? ' (from preview sample)' : ' (full dataset)'}`}
                >
                  <span className="v-grid-bar">
                    <span style={{ width: `${100 - nullPct}%` }} />
                  </span>
                  <span className="v-grid-prof-txt">
                    {nullPct === 0 ? `${approx ? '~' : ''}${prof.distinct.toLocaleString()} uniq` : `${nullPct}% null`}
                  </span>
                </div>
              </div>
            );
          })}
        </div>

        {/* virtualized rows */}
        <div className="v-grid-body" style={{ height: rowVirtualizer.getTotalSize(), position: 'relative' }}>
          {items.map((vi) => {
            const row = rows[vi.index]!;
            return (
              <div
                key={vi.key}
                className={`v-grid-row ${vi.index % 2 ? 'odd' : ''}`}
                style={{ transform: `translateY(${vi.start}px)`, width: totalWidth }}
              >
                <div className="v-grid-cell idx num">{vi.index + 1}</div>
                {schema.map((s, i) => (
                  <div className={`v-grid-cell t-${s.type}`} key={s.name} style={{ width: widths[i] }}>
                    <CellView value={row[s.name] ?? null} type={s.type} />
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function CellView({ value, type }: { value: Cell; type: DType }) {
  if (value === null || value === undefined || value === '') return <span className="v-cell-null">null</span>;
  if (type === 'bool') return <span className={`v-cell-bool ${value ? 'on' : 'off'}`}>{String(value)}</span>;
  if (type === 'decimal') {
    const n = Number(value);
    return <span className="num v-cell-money">{Number.isFinite(n) ? n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : String(value)}</span>;
  }
  if (type === 'int' || type === 'float') {
    const n = Number(value);
    return <span className="num">{Number.isFinite(n) ? n.toLocaleString() : String(value)}</span>;
  }
  return <span title={String(value)}>{String(value)}</span>;
}
