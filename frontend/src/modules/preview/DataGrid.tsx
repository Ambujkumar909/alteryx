import { useEffect, useMemo, useRef, useState } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import type { Cell, DType, Table } from '../../shared/types';
import { FILTER_OPS, toTsv, viewRows, type ColFilter, type FilterOp, type SortSpec } from './gridOps';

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
  const { schema } = table;
  // Results window manipulations — they change the view, never the data.
  const [search, setSearch] = useState('');
  const [sort, setSort] = useState<SortSpec | null>(null);
  const [filters, setFilters] = useState<ColFilter[]>([]);
  const [editing, setEditing] = useState<string | null>(null);
  const [cell, setCell] = useState<{ row: number; col: string } | null>(null);
  useEffect(() => {
    setSearch('');
    setSort(null);
    setFilters([]);
    setCell(null);
  }, [nodeId, anchor]);
  const rows = useMemo(() => viewRows(table.rows, schema, filters, search, sort), [table.rows, schema, filters, search, sort]);
  const cycleSort = (col: string) =>
    setSort((s) => (s?.col !== col ? { col, dir: 'asc' } : s.dir === 'asc' ? { col, dir: 'desc' } : null));
  const copy = (txt: string) => void navigator.clipboard?.writeText(txt).catch(() => undefined);
  const selected = cell ? rows[cell.row]?.[cell.col] : undefined;
  const onGridKey = (e: React.KeyboardEvent) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'c' && cell) {
      e.preventDefault();
      e.stopPropagation(); // the canvas would otherwise copy the selected tool
      copy(selected === null || selected === undefined ? '' : String(selected));
    }
  };
  const backendReady = useStore((s) => s.backendReady);
  const ensureProfile = useStore((s) => s.ensureProfile);

  // sample stats from the preview rows — fast, but only a fallback (marked ~approx)
  const sample = useMemo<Record<string, ColProfile>>(() => {
    const p: Record<string, ColProfile> = {};
    const all = table.rows;
    const cap = Math.min(all.length, 4000);
    for (const s of schema) {
      let nulls = 0;
      const seen = new Set<string>();
      for (let i = 0; i < cap; i++) {
        const v = all[i]![s.name];
        if (v === null || v === '' || v === undefined) nulls++;
        else seen.add(String(v));
      }
      p[s.name] = { nulls, distinct: seen.size, total: cap };
    }
    return p;
  }, [schema, table.rows]);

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
  const filtered = filters.length > 0 || search.trim() !== '';

  return (
    <div className="v-grid-wrap">
    <div className="v-grid-tools">
      <span className="v-grid-search">
        <Icon name="Search" size={13} />
        <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search records" spellCheck={false} />
      </span>
      {filters.map((f) => (
        <button key={f.col} className="v-grid-chip" title="Remove filter"
          onClick={() => setFilters((fs) => fs.filter((x) => x.col !== f.col))}>
          {f.col} {FILTER_OPS.find((o) => o.op === f.op)?.label.toLowerCase()} {f.value}
          <Icon name="X" size={11} />
        </button>
      ))}
      <span className="v-grid-count">
        {filtered ? `${rows.length.toLocaleString()} of ${table.rows.length.toLocaleString()}` : table.rows.length.toLocaleString()} records
      </span>
      <button className="v-grid-btn" title="Copy all rows with headers" onClick={() => copy(toTsv(rows, schema))}>
        <Icon name="ClipboardCopy" size={13} /> Copy
      </button>
    </div>
    <div className="v-grid" ref={parentRef} tabIndex={0} onKeyDown={onGridKey}>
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
                  <button className="v-grid-colttl" title={`${s.name} — click to sort`} onClick={() => cycleSort(s.name)}>
                    {s.name}
                  </button>
                  {sort?.col === s.name && <Icon name={sort.dir === 'asc' ? 'ArrowUp' : 'ArrowDown'} size={12} />}
                  <button
                    className={`v-grid-filterbtn ${filters.some((f) => f.col === s.name) ? 'on' : ''}`}
                    title="Filter this column"
                    onClick={() => setEditing(editing === s.name ? null : s.name)}
                  >
                    <Icon name="Filter" size={11} />
                  </button>
                </div>
                {editing === s.name && (
                  <FilterEditor
                    col={s.name}
                    initial={filters.find((f) => f.col === s.name)}
                    onApply={(f) => {
                      setFilters((fs) => [...fs.filter((x) => x.col !== s.name), ...(f ? [f] : [])]);
                      setEditing(null);
                    }}
                  />
                )}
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
                  <div
                    className={`v-grid-cell t-${s.type}${cell?.row === vi.index && cell.col === s.name ? ' sel' : ''}`}
                    key={s.name}
                    style={{ width: widths[i] }}
                    onClick={() => setCell({ row: vi.index, col: s.name })}
                  >
                    <CellView value={row[s.name] ?? null} type={s.type} />
                  </div>
                ))}
              </div>
            );
          })}
        </div>
      </div>
    </div>
    {cell && (
      <div className="v-grid-cellview">
        <b>{cell.col}</b>
        <span className="v-grid-cellval">{selected === null || selected === undefined ? '[Null]' : String(selected)}</span>
        <button className="v-grid-btn" title="Copy value (Ctrl+C)"
          onClick={() => copy(selected === null || selected === undefined ? '' : String(selected))}>
          <Icon name="Copy" size={12} />
        </button>
      </div>
    )}
    </div>
  );
}

function FilterEditor({ col, initial, onApply }: { col: string; initial?: ColFilter; onApply: (f: ColFilter | null) => void }) {
  const [op, setOp] = useState<FilterOp>(initial?.op ?? 'eq');
  const [value, setValue] = useState(initial?.value ?? '');
  const needs = FILTER_OPS.find((o) => o.op === op)?.needsValue;
  return (
    <form
      className="v-grid-filter"
      onSubmit={(e) => {
        e.preventDefault();
        onApply({ col, op, value });
      }}
    >
      <select value={op} onChange={(e) => setOp(e.target.value as FilterOp)}>
        {FILTER_OPS.map((o) => (
          <option key={o.op} value={o.op}>{o.label}</option>
        ))}
      </select>
      {needs && <input autoFocus value={value} onChange={(e) => setValue(e.target.value)} placeholder="value" />}
      <button type="submit">Apply</button>
      {initial && <button type="button" onClick={() => onApply(null)}>Clear</button>}
    </form>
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
