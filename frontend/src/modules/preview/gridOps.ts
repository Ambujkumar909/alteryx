/* Results window data manipulations (Designer: search, sort, filter, copy). */
import type { Cell, Row, Schema } from '../../shared/types';

export type FilterOp = 'eq' | 'ne' | 'contains' | 'notcontains' | 'gt' | 'lt' | 'null' | 'notnull' | 'empty';
export interface ColFilter {
  col: string;
  op: FilterOp;
  value: string;
}
export interface SortSpec {
  col: string;
  dir: 'asc' | 'desc';
}

export const FILTER_OPS: { op: FilterOp; label: string; needsValue: boolean }[] = [
  { op: 'eq', label: 'Equals', needsValue: true },
  { op: 'ne', label: 'Does not equal', needsValue: true },
  { op: 'contains', label: 'Contains', needsValue: true },
  { op: 'notcontains', label: 'Does not contain', needsValue: true },
  { op: 'gt', label: 'Greater than', needsValue: true },
  { op: 'lt', label: 'Less than', needsValue: true },
  { op: 'null', label: 'Is null', needsValue: false },
  { op: 'notnull', label: 'Is not null', needsValue: false },
  { op: 'empty', label: 'Is empty', needsValue: false },
];

const isNull = (v: Cell | undefined) => v === null || v === undefined;
const text = (v: Cell | undefined) => (isNull(v) ? '' : String(v));

/** Compare as numbers when both sides are numeric, else case-blind text. */
export function compare(a: Cell | undefined, b: Cell | undefined): number {
  if (isNull(a) || isNull(b)) return isNull(a) === isNull(b) ? 0 : isNull(a) ? -1 : 1; // nulls first
  const na = Number(a);
  const nb = Number(b);
  if (text(a).trim() !== '' && text(b).trim() !== '' && Number.isFinite(na) && Number.isFinite(nb)) return na - nb;
  return text(a).localeCompare(text(b), undefined, { sensitivity: 'base', numeric: true });
}

export function matches(v: Cell | undefined, f: ColFilter): boolean {
  const s = text(v).toLowerCase();
  const want = f.value.toLowerCase();
  switch (f.op) {
    case 'eq': return !isNull(v) && compare(v, f.value) === 0;
    case 'ne': return isNull(v) || compare(v, f.value) !== 0;
    case 'contains': return s.includes(want);
    case 'notcontains': return !s.includes(want);
    case 'gt': return !isNull(v) && compare(v, f.value) > 0;
    case 'lt': return !isNull(v) && compare(v, f.value) < 0;
    case 'null': return isNull(v);
    case 'notnull': return !isNull(v);
    case 'empty': return isNull(v) || text(v) === '';
  }
}

/** Rows after column filters, the search box, and the sort (stable). */
export function viewRows(rows: Row[], schema: Schema, filters: ColFilter[], search: string, sort: SortSpec | null): Row[] {
  const q = search.trim().toLowerCase();
  let out = rows.filter(
    (r) =>
      filters.every((f) => matches(r[f.col], f)) &&
      (!q || schema.some((c) => text(r[c.name]).toLowerCase().includes(q))),
  );
  if (sort) {
    const k = sort.dir === 'asc' ? 1 : -1;
    out = out.map((r, i) => [r, i] as const).sort((x, y) => compare(x[0][sort.col], y[0][sort.col]) * k || x[1] - y[1]).map((p) => p[0]);
  }
  return out;
}

/** Tab-separated rows with a header line — pastes straight into Excel. */
export function toTsv(rows: Row[], schema: Schema): string {
  const esc = (v: Cell | undefined) => text(v).replace(/[\t\r\n]+/g, ' ');
  return [schema.map((c) => c.name).join('\t'), ...rows.map((r) => schema.map((c) => esc(r[c.name])).join('\t'))].join('\n');
}
