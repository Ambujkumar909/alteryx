/* =========================================================================
   VELOCITY CLIENT ENGINE
   A real, in-browser streaming execution engine. Topologically orders the
   DAG, runs each node's transform, threads Arrow-like tables between nodes,
   and emits per-node telemetry. Architected so a real API client can replace
   `execute()` without touching the UI.
   ========================================================================= */

import type {
  Cell,
  DType,
  Row,
  Schema,
  Table,
  Workflow,
  WorkflowNode,
} from './types';
import { EMPTY_TABLE } from './types';
import { getTool } from './registry';
import { compile } from './expr';
import { getRealDataset } from './datasets';
import { getUpload } from './uploads';

type Inputs = Record<string, Table[]>; // anchorName -> tables (multiple for multi-input)
type Outputs = Record<string, Table>; // anchorName -> table

export interface NodeResult {
  outputs: Outputs;
  rowsIn: number;
  rowsOut: number;
  ms: number;
  warning?: string;
}

export interface RunEvents {
  onNodeStart?: (nodeId: string) => void;
  onNodeProgress?: (nodeId: string, progress: number, rows: number) => void;
  onNodeDone?: (nodeId: string, res: NodeResult) => void;
  onNodeError?: (nodeId: string, message: string) => void;
  onMessage?: (level: 'info' | 'warn' | 'error' | 'ok', text: string, nodeId?: string) => void;
}

/* ------------------------------- helpers -------------------------------- */

const firstInput = (inputs: Inputs): Table => {
  for (const k of Object.keys(inputs)) {
    const arr = inputs[k];
    if (arr && arr.length) return arr[0]!;
  }
  return EMPTY_TABLE;
};

const inferType = (v: Cell): DType => {
  if (v === null) return 'string';
  if (typeof v === 'boolean') return 'bool';
  if (typeof v === 'number') return Number.isInteger(v) ? 'int' : 'float';
  if (/^-?\d+$/.test(v)) return 'int';
  if (/^-?\d*\.\d+$/.test(v)) return 'float';
  if (/^\d{4}-\d{2}-\d{2}/.test(v)) return 'date';
  return 'string';
};

const schemaFromRows = (rows: Row[]): Schema => {
  if (!rows.length) return [];
  const keys = Object.keys(rows[0]!);
  return keys.map((k) => {
    const sample = rows.find((r) => r[k] !== null && r[k] !== undefined)?.[k] ?? null;
    return { name: k, type: inferType(sample) };
  });
};

const coerce = (raw: string): Cell => {
  const s = raw.trim();
  if (s === '') return null;
  if (s === 'true') return true;
  if (s === 'false') return false;
  if (/^-?\d+$/.test(s)) return parseInt(s, 10);
  if (/^-?\d*\.\d+$/.test(s)) return parseFloat(s);
  return raw;
};

function parseCSV(text: string): Table {
  const lines = text.replace(/\r/g, '').split('\n').filter((l) => l.length > 0);
  if (!lines.length) return EMPTY_TABLE;
  const header = splitCsvLine(lines[0]!);
  const rows: Row[] = [];
  for (let i = 1; i < lines.length; i++) {
    const cells = splitCsvLine(lines[i]!);
    const row: Row = {};
    header.forEach((h, j) => (row[h] = coerce(cells[j] ?? '')));
    rows.push(row);
  }
  return { schema: schemaFromRows(rows), rows };
}

function splitCsvLine(line: string): string[] {
  const out: string[] = [];
  let cur = '';
  let q = false;
  for (let i = 0; i < line.length; i++) {
    const c = line[i]!;
    if (q) {
      if (c === '"' && line[i + 1] === '"') {
        cur += '"';
        i++;
      } else if (c === '"') q = false;
      else cur += c;
    } else if (c === '"') q = true;
    else if (c === ',') {
      out.push(cur);
      cur = '';
    } else cur += c;
  }
  out.push(cur);
  return out;
}

const num = (v: Cell): number => (v === null ? NaN : typeof v === 'number' ? v : Number(v));
const asStr = (v: Cell): string => (v === null ? '' : String(v));

/* ---------------------------- aggregations ------------------------------ */

type AggSpec = { column: string; fn: string; as?: string };

// loop-based min/max — NEVER spread large arrays into Math.min/max (stack overflow)
const minOf = (a: number[]): number => {
  let m = a[0]!;
  for (let i = 1; i < a.length; i++) if (a[i]! < m) m = a[i]!;
  return m;
};
const maxOf = (a: number[]): number => {
  let m = a[0]!;
  for (let i = 1; i < a.length; i++) if (a[i]! > m) m = a[i]!;
  return m;
};

function applyAgg(fn: string, values: Cell[]): Cell {
  const nums = values.map(num).filter((x) => !Number.isNaN(x));
  switch (fn) {
    case 'sum':
      return round(nums.reduce((s, x) => s + x, 0));
    case 'avg':
    case 'mean':
      return nums.length ? round(nums.reduce((s, x) => s + x, 0) / nums.length) : null;
    case 'min':
      return nums.length ? minOf(nums) : null;
    case 'max':
      return nums.length ? maxOf(nums) : null;
    case 'count':
      return values.length;
    case 'countnonnull':
      return values.filter((v) => v !== null && v !== '').length;
    case 'countdistinct':
      return new Set(values.map(asStr)).size;
    case 'median':
      return median(nums);
    case 'p25':
      return percentile(nums, 25);
    case 'p75':
      return percentile(nums, 75);
    case 'p90':
      return percentile(nums, 90);
    case 'std':
      return std(nums);
    case 'first':
      return values[0] ?? null;
    case 'last':
      return values[values.length - 1] ?? null;
    case 'concat':
      return values.map(asStr).join(', ');
    default:
      return null;
  }
}
const round = (x: number): number => Math.round(x * 1e6) / 1e6;
function median(a: number[]): Cell {
  if (!a.length) return null;
  const s = [...a].sort((x, y) => x - y);
  const m = Math.floor(s.length / 2);
  return s.length % 2 ? s[m]! : round((s[m - 1]! + s[m]!) / 2);
}
function percentile(a: number[], p: number): Cell {
  if (!a.length) return null;
  const s = [...a].sort((x, y) => x - y);
  const idx = (p / 100) * (s.length - 1);
  const lo = Math.floor(idx);
  const hi = Math.ceil(idx);
  return round(s[lo]! + (s[hi]! - s[lo]!) * (idx - lo));
}
function std(a: number[]): Cell {
  if (a.length < 2) return null;
  const m = a.reduce((s, x) => s + x, 0) / a.length;
  return round(Math.sqrt(a.reduce((s, x) => s + (x - m) ** 2, 0) / (a.length - 1)));
}

/* ------------------------------ transforms ------------------------------ */
/* Each returns a map of outputAnchor -> Table. Pure functions of (inputs, cfg). */

type Transform = (inputs: Inputs, cfg: Record<string, unknown>, node: WorkflowNode) => Outputs;

const TRANSFORMS: Record<string, Transform> = {
  'velocity.input': (_i, cfg) => {
    const src = (cfg.source as string) || '';
    let tb = getUpload(src) ?? getRealDataset(src) ?? EMPTY_TABLE;
    const limit = Number(cfg.limit) || 0;
    if (limit > 0) tb = { schema: tb.schema, rows: tb.rows.slice(0, limit) };
    return { output: tb, quarantine: { schema: tb.schema, rows: [] } };
  },

  'velocity.textinput': (_i, cfg) => ({ output: parseCSV((cfg.csv as string) || '') }),

  // Dynamic Input (offline preview): every listed file as one stream, columns by
  // position of the first file, optional file-name column. The engine does the
  // real read; this only keeps schemas flowing when the backend is unreachable.
  'velocity.dynamicinput': (_i, cfg) => {
    const srcs = ((cfg.sources as string[]) || []).map((x) => String(x));
    const names = (cfg.names as Record<string, string>) || {};
    const fn = String(cfg.filenameField || '');
    const tables = srcs.map((id) => getUpload(id) ?? getUpload(`upload:${id}`) ?? getRealDataset(id));
    const first = tables.find((t) => t && t.schema.length);
    if (!first) return { output: EMPTY_TABLE };
    const schema = [...first.schema, ...(fn ? [{ name: fn, type: 'string' as DType }] : [])];
    const rows: Row[] = [];
    tables.forEach((t, k) => {
      if (!t) return;
      for (const r of t.rows) {
        const o: Row = {};
        first.schema.forEach((c, j) => { o[c.name] = r[t.schema[j]?.name ?? ''] ?? null; });
        if (fn) o[fn] = names[srcs[k]!] ?? srcs[k]!;
        rows.push(o);
      }
    });
    return { output: { schema, rows } };
  },

  'velocity.output': (inputs) => ({ output: firstInput(inputs) }),
  'velocity.browse': (inputs) => ({ output: firstInput(inputs) }),

  'velocity.select': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const grid = (cfg.grid as { cols?: Record<string, { keep?: boolean; rename?: string; type?: string }>; order?: string[] }) || {};
    const order = grid.order?.length ? grid.order.filter((n) => tb.schema.some((s) => s.name === n)) : null;
    if (!order) {
      const keep = (cfg.keep as string[]) || [];
      if (!keep.length) return { output: tb };
      return {
        output: { schema: tb.schema.filter((s) => keep.includes(s.name)), rows: tb.rows.map((r) => Object.fromEntries(keep.map((k) => [k, r[k] ?? null]))) },
      };
    }
    const cols = grid.cols || {};
    const kept = order.filter((n) => cols[n]?.keep !== false);
    const schema: Schema = kept.map((n) => ({ name: cols[n]?.rename || n, type: (cols[n]?.type as DType) || tb.schema.find((s) => s.name === n)?.type || 'string' }));
    const rows = tb.rows.map((r) => {
      const o: Row = {};
      kept.forEach((n) => (o[cols[n]?.rename || n] = r[n] ?? null));
      return o;
    });
    return { output: { schema, rows } };
  },

  'velocity.filter': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const predicate = buildPredicate(cfg);
    const tRows: Row[] = [];
    const fRows: Row[] = [];
    for (const r of tb.rows) (predicate(r) ? tRows : fRows).push(r);
    return {
      true: { schema: tb.schema, rows: tRows },
      false: { schema: tb.schema, rows: fRows },
    };
  },

  'velocity.formula': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const list = (cfg.formulas as { target: string; type?: string; expression: string }[]) ??
      [{ target: (cfg.target as string) || 'NewField', expression: (cfg.expression as string) || 'NULL' }];
    let schema = tb.schema;
    let rows = tb.rows;
    for (const fd of list) {
      if (!fd.expression) continue;
      const fn = compile(fd.expression);
      const target = fd.target || 'NewField';
      rows = rows.map((r) => ({ ...r, [target]: fn.eval(r) }));
      if (!schema.some((s) => s.name === target)) schema = [...schema, { name: target, type: inferType(rows[0]?.[target] ?? null) }];
    }
    return { output: { schema, rows } };
  },

  'velocity.multifield': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const cols = (cfg.columns as string[]) || [];
    const fn = compile((cfg.expression as string) || '_');
    const rows = tb.rows.map((r) => {
      const o = { ...r };
      for (const c of cols) o[c] = fn.eval({ ...r, _: r[c] ?? null });
      return o;
    });
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.sort': (inputs, cfg) => {
    const tb = firstInput(inputs);
    let keys = (cfg.keys as { column: string; dir: string }[]) ?? [];
    if (!keys.length && cfg.column) keys = [{ column: cfg.column as string, dir: (cfg.dir as string) || 'asc' }];
    keys = keys.filter((k) => k.column);
    if (!keys.length) return { output: tb };
    const rows = [...tb.rows].sort((a, b) => {
      for (const k of keys) {
        const c = compareCells(a[k.column] ?? null, b[k.column] ?? null);
        if (c !== 0) return k.dir === 'desc' ? -c : c;
      }
      return 0;
    });
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.sample': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const n = Number(cfg.n) || 100;
    const method = (cfg.method as string) || 'first';
    const all = tb.rows;
    let rows: Row[];
    switch (method) {
      case 'last':
        rows = all.slice(-n);
        break;
      case 'skip':
        rows = all.slice(n);
        break;
      case 'everyn':
        rows = all.filter((_r, i) => i % n === 0);
        break;
      case 'firstpct':
        rows = all.slice(0, Math.ceil((all.length * n) / 100));
        break;
      case 'chance': {
        const rnd = mulberry(Number(cfg.seed) || 42);
        rows = all.filter(() => rnd() < 1 / Math.max(1, n));
        break;
      }
      case 'random': {
        const rnd = mulberry(Number(cfg.seed) || 42);
        rows = [...all].map((r) => ({ r, k: rnd() })).sort((a, b) => a.k - b.k).slice(0, n).map((x) => x.r);
        break;
      }
      default:
        rows = all.slice(0, n);
    }
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.randpct': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const pct = (Number(cfg.pct) || 0) / 100;
    const rnd = mulberry(Number(cfg.seed) || 42);
    const rows = tb.rows.filter(() => rnd() < pct);
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.selectrecords': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const spec = (cfg.ranges as string) || '';
    const keep = parseRanges(spec, tb.rows.length);
    const rows = tb.rows.filter((_r, i) => keep.has(i + 1));
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.unique': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const keys = (cfg.keys as string[]) || [];
    const seen = new Set<string>();
    const uniq: Row[] = [];
    const dupe: Row[] = [];
    for (const r of tb.rows) {
      const k = (keys.length ? keys : tb.schema.map((s) => s.name)).map((c) => asStr(r[c] ?? null)).join('');
      if (seen.has(k)) dupe.push(r);
      else {
        seen.add(k);
        uniq.push(r);
      }
    }
    return { unique: { schema: tb.schema, rows: uniq }, dupe: { schema: tb.schema, rows: dupe } };
  },

  'velocity.cleanse': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const cols = (cfg.columns as string[])?.length ? (cfg.columns as string[]) : tb.schema.map((s) => s.name);
    const trim = cfg.trim !== false;
    const nullEmpty = cfg.nullEmpty !== false;
    const cs = (cfg.case as string) || 'none';
    const rows = tb.rows.map((r) => {
      const o = { ...r };
      for (const c of cols) {
        let v = o[c];
        if (typeof v === 'string') {
          if (trim) v = v.trim();
          if (cs === 'upper') v = v.toUpperCase();
          else if (cs === 'lower') v = v.toLowerCase();
          else if (cs === 'title') v = v.replace(/\w\S*/g, (t) => t[0]!.toUpperCase() + t.slice(1).toLowerCase());
          if (nullEmpty && v === '') v = null;
          o[c] = v;
        }
      }
      return o;
    });
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.imputation': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const cols = (cfg.columns as string[])?.length ? (cfg.columns as string[]) : tb.schema.map((s) => s.name);
    const strategy = (cfg.strategy as string) || 'mean';
    const fills: Record<string, Cell> = {};
    for (const c of cols) {
      const vals = tb.rows.map((r) => r[c] ?? null).filter((v) => v !== null && v !== '');
      if (strategy === 'zero') fills[c] = 0;
      else if (strategy === 'constant') fills[c] = coerce(asStr(cfg.constant as Cell));
      else if (strategy === 'mode') fills[c] = mode(vals);
      else if (strategy === 'median') fills[c] = median(vals.map(num).filter((x) => !Number.isNaN(x)));
      else fills[c] = applyAgg('avg', vals);
    }
    const rows = tb.rows.map((r) => {
      const o = { ...r };
      for (const c of cols) if (o[c] === null || o[c] === '' || o[c] === undefined) o[c] = fills[c] ?? null;
      return o;
    });
    return { output: { schema: tb.schema, rows } };
  },

  'velocity.recordid': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const name = (cfg.name as string) || 'RecordID';
    const start = Number(cfg.start) || 1;
    const rows = tb.rows.map((r, i) => ({ [name]: start + i, ...r }));
    return { output: { schema: [{ name, type: 'int' }, ...tb.schema], rows } };
  },

  'velocity.join': (inputs, cfg) => {
    const left = inputs.left?.[0] ?? EMPTY_TABLE;
    const right = inputs.right?.[0] ?? EMPTY_TABLE;
    const lk = cfg.leftKey as string;
    const rk = (cfg.rightKey as string) || lk;
    const rIndex = new Map<string, Row[]>();
    for (const r of right.rows) {
      const k = asStr(r[rk] ?? null);
      (rIndex.get(k) ?? rIndex.set(k, []).get(k)!).push(r);
    }
    const joined: Row[] = [];
    const leftOnly: Row[] = [];
    const matchedRight = new Set<Row>();
    const rSchema = right.schema.filter((s) => s.name !== rk);
    for (const l of left.rows) {
      const matches = rIndex.get(asStr(l[lk] ?? null));
      if (matches && matches.length) {
        for (const m of matches) {
          matchedRight.add(m);
          const o: Row = { ...l };
          for (const s of rSchema) o[dedupeKey(o, s.name)] = m[s.name] ?? null;
          joined.push(o);
        }
      } else leftOnly.push(l);
    }
    const rightOnly = right.rows.filter((r) => !matchedRight.has(r));
    const joinSchema: Schema = [...left.schema, ...rSchema.map((s) => ({ ...s }))];
    return {
      left: { schema: left.schema, rows: leftOnly },
      join: { schema: joinSchema, rows: joined },
      right: { schema: right.schema, rows: rightOnly },
    };
  },

  'velocity.union': (inputs, cfg) => {
    const all = Object.values(inputs).flat();
    if (!all.length) return { output: EMPTY_TABLE };
    const byName = cfg.by !== 'position';
    if (byName) {
      const cols: string[] = [];
      for (const tb of all) for (const s of tb.schema) if (!cols.includes(s.name)) cols.push(s.name);
      const rows: Row[] = [];
      for (const tb of all)
        for (const r of tb.rows) {
          const o: Row = {};
          cols.forEach((c) => (o[c] = r[c] ?? null));
          rows.push(o);
        }
      return { output: { schema: cols.map((c) => ({ name: c, type: inferType(rows.find((r) => r[c] !== null)?.[c] ?? null) })), rows } };
    }
    const base = all[0]!;
    const rows: Row[] = [];
    for (const tb of all)
      for (const r of tb.rows) {
        const o: Row = {};
        base.schema.forEach((s, i) => (o[s.name] = r[tb.schema[i]?.name ?? s.name] ?? null));
        rows.push(o);
      }
    return { output: { schema: base.schema, rows } };
  },

  'velocity.summarize': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const groupBy = (cfg.groupBy as string[]) || [];
    const aggs = ((cfg.aggs as AggSpec[]) || []).filter((a) => a.column && a.fn);
    if (!aggs.length) return { output: { schema: [], rows: [] } };
    const groups = new Map<string, Row[]>();
    for (const r of tb.rows) {
      const key = groupBy.map((g) => asStr(r[g] ?? null)).join('');
      (groups.get(key) ?? groups.set(key, []).get(key)!).push(r);
    }
    const rows: Row[] = [];
    for (const [, grp] of groups) {
      const o: Row = {};
      groupBy.forEach((g) => (o[g] = grp[0]![g] ?? null));
      for (const a of aggs) {
        const name = a.as || `${a.fn}_${a.column}`;
        o[name] = applyAgg(a.fn, grp.map((r) => r[a.column] ?? null));
      }
      rows.push(o);
    }
    const schema: Schema = [
      ...groupBy.map((g) => ({ name: g, type: tb.schema.find((s) => s.name === g)?.type ?? ('string' as DType) })),
      ...aggs.map((a) => ({ name: a.as || `${a.fn}_${a.column}`, type: (a.fn === 'concat' || a.fn === 'first' || a.fn === 'last' ? 'string' : 'float') as DType })),
    ];
    return { output: { schema, rows } };
  },

  'velocity.countrecords': (inputs) => {
    const tb = firstInput(inputs);
    return { output: { schema: [{ name: 'Count', type: 'int' }], rows: [{ Count: tb.rows.length }] } };
  },

  'velocity.runningtotal': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const col = cfg.column as string;
    const groupBy = (cfg.groupBy as string[]) || [];
    const acc = new Map<string, number>();
    const out = `RunTot_${col}`;
    const rows = tb.rows.map((r) => {
      const key = groupBy.map((g) => asStr(r[g] ?? null)).join('');
      const nv = (acc.get(key) ?? 0) + num(r[col] ?? 0);
      acc.set(key, nv);
      return { ...r, [out]: round(nv) };
    });
    return { output: { schema: [...tb.schema, { name: out, type: 'float' }], rows } };
  },

  'velocity.grouprank': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const groupBy = (cfg.groupBy as string[]) || [];
    const order = cfg.order as string;
    const desc = cfg.dir !== 'asc';
    const as = (cfg.as as string) || 'Rank';
    const groups = new Map<string, Row[]>();
    tb.rows.forEach((r) => {
      const key = groupBy.map((g) => asStr(r[g] ?? null)).join('');
      (groups.get(key) ?? groups.set(key, []).get(key)!).push(r);
    });
    const outRows: Row[] = [];
    for (const [, grp] of groups) {
      const sorted = [...grp].sort((a, b) => {
        const c = compareCells(a[order] ?? null, b[order] ?? null);
        return desc ? -c : c;
      });
      sorted.forEach((r, i) => outRows.push({ ...r, [as]: i + 1 }));
    }
    return { output: { schema: [...tb.schema, { name: as, type: 'int' }], rows: outRows } };
  },

  'velocity.transpose': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const keys = (cfg.keys as string[]) || [];
    const data = (cfg.data as string[])?.length ? (cfg.data as string[]) : tb.schema.filter((s) => !keys.includes(s.name)).map((s) => s.name);
    const rows: Row[] = [];
    for (const r of tb.rows)
      for (const d of data) {
        const o: Row = {};
        keys.forEach((k) => (o[k] = r[k] ?? null));
        o.Name = d;
        o.Value = r[d] ?? null;
        rows.push(o);
      }
    return { output: { schema: [...keys.map((k) => ({ name: k, type: 'string' as DType })), { name: 'Name', type: 'string' }, { name: 'Value', type: 'string' }], rows } };
  },

  'velocity.texttocols': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const col = cfg.column as string;
    const delim = (cfg.delimiter as string) || ',';
    const toRows = cfg.mode === 'rows';
    if (toRows) {
      const rows: Row[] = [];
      for (const r of tb.rows) for (const part of asStr(r[col] ?? null).split(delim)) rows.push({ ...r, [col]: part.trim() });
      return { output: { schema: tb.schema, rows } };
    }
    let maxParts = 1;
    tb.rows.forEach((r) => (maxParts = Math.max(maxParts, asStr(r[col] ?? null).split(delim).length)));
    const rows = tb.rows.map((r) => {
      const parts = asStr(r[col] ?? null).split(delim);
      const o = { ...r };
      for (let i = 0; i < maxParts; i++) o[`${col}${i + 1}`] = (parts[i] ?? '').trim();
      return o;
    });
    return { output: { schema: schemaFromRows(rows), rows } };
  },

  'velocity.split': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const pct = (Number(cfg.pct) || 80) / 100;
    const rnd = mulberry(Number(cfg.seed) || 42);
    const train: Row[] = [];
    const test: Row[] = [];
    for (const r of tb.rows) (rnd() < pct ? train : test).push(r);
    return { train: { schema: tb.schema, rows: train }, test: { schema: tb.schema, rows: test } };
  },

  'velocity.fieldsummary': (inputs) => {
    const tb = firstInput(inputs);
    const rows: Row[] = tb.schema.map((s) => {
      const vals = tb.rows.map((r) => r[s.name] ?? null);
      const nonNull = vals.filter((v) => v !== null && v !== '');
      const nums = nonNull.map(num).filter((x) => !Number.isNaN(x));
      return {
        Field: s.name,
        Type: s.type,
        Count: vals.length,
        Nulls: vals.length - nonNull.length,
        Distinct: new Set(nonNull.map(asStr)).size,
        Min: nums.length ? minOf(nums) : null,
        Max: nums.length ? maxOf(nums) : null,
        Mean: applyAgg('avg', nonNull),
      };
    });
    return {
      output: {
        schema: [
          { name: 'Field', type: 'string' },
          { name: 'Type', type: 'string' },
          { name: 'Count', type: 'int' },
          { name: 'Nulls', type: 'int' },
          { name: 'Distinct', type: 'int' },
          { name: 'Min', type: 'float' },
          { name: 'Max', type: 'float' },
          { name: 'Mean', type: 'float' },
        ],
        rows,
      },
    };
  },

  'velocity.frequency': (inputs, cfg) => {
    const tb = firstInput(inputs);
    const col = (cfg.column as string) || tb.schema[0]?.name || '';
    const counts = new Map<string, number>();
    for (const r of tb.rows) {
      const k = asStr(r[col] ?? null);
      counts.set(k, (counts.get(k) ?? 0) + 1);
    }
    const total = tb.rows.length || 1;
    const rows = [...counts.entries()]
      .sort((a, b) => b[1] - a[1])
      .map(([value, count]) => ({ [col]: value, Count: count, Percent: round((count / total) * 100) }));
    return { output: { schema: [{ name: col, type: 'string' }, { name: 'Count', type: 'int' }, { name: 'Percent', type: 'float' }], rows } };
  },

  'velocity.chart': (inputs) => ({ output: firstInput(inputs) }),
};

/* --------------------------- support helpers ---------------------------- */

function buildPredicate(cfg: Record<string, unknown>): (r: Row) => boolean {
  if (cfg.mode === 'basic') {
    const col = cfg.column as string;
    const op = (cfg.op as string) || '==';
    const raw = coerce(asStr(cfg.value as Cell));
    return (r: Row) => {
      const v = r[col] ?? null;
      switch (op) {
        case '==':
          return asStr(v) === asStr(raw);
        case '!=':
          return asStr(v) !== asStr(raw);
        case '>':
          return num(v) > num(raw);
        case '>=':
          return num(v) >= num(raw);
        case '<':
          return num(v) < num(raw);
        case '<=':
          return num(v) <= num(raw);
        case 'contains':
          return asStr(v).includes(asStr(raw));
        case 'not contains':
          return !asStr(v).includes(asStr(raw));
        case 'comes before':
          return asStr(v) < asStr(raw);
        case 'comes after':
          return asStr(v) > asStr(raw);
        case 'is empty':
          return v === null || v === '';
        case 'is not empty':
          return v !== null && v !== '';
        case 'is null':
          return v === null;
        case 'not null':
          return v !== null;
        case 'is true':
          return v === true || v === 1 || asStr(v).toLowerCase() === 'true';
        case 'is false':
          return v === false || v === 0 || asStr(v).toLowerCase() === 'false';
        default:
          return false;
      }
    };
  }
  try {
    const fn = compile((cfg.expression as string) || 'TRUE');
    return (r: Row) => {
      const v = fn.eval(r);
      return v === true || v === 1 || (typeof v === 'string' && v !== '' && v !== 'false');
    };
  } catch {
    return () => false;
  }
}

function compareCells(a: Cell, b: Cell): number {
  if (a === null && b === null) return 0;
  if (a === null) return -1;
  if (b === null) return 1;
  if (typeof a === 'number' || typeof b === 'number') {
    const x = num(a);
    const y = num(b);
    return x < y ? -1 : x > y ? 1 : 0;
  }
  return asStr(a) < asStr(b) ? -1 : asStr(a) > asStr(b) ? 1 : 0;
}

function dedupeKey(row: Row, name: string): string {
  if (!(name in row)) return name;
  let i = 2;
  while (`${name}_${i}` in row) i++;
  return `${name}_${i}`;
}

function mode(vals: Cell[]): Cell {
  const c = new Map<string, number>();
  for (const v of vals) c.set(asStr(v), (c.get(asStr(v)) ?? 0) + 1);
  let best: Cell = null;
  let bc = -1;
  for (const [k, n] of c) if (n > bc) ((bc = n), (best = k));
  return best;
}

function parseRanges(spec: string, max: number): Set<number> {
  const keep = new Set<number>();
  for (const part of spec.split(',').map((s) => s.trim()).filter(Boolean)) {
    if (part.endsWith('+')) {
      const start = parseInt(part, 10);
      for (let i = start; i <= max; i++) keep.add(i);
    } else if (part.includes('-')) {
      const [a, b] = part.split('-').map((x) => parseInt(x, 10));
      for (let i = a!; i <= (b ?? a!); i++) keep.add(i);
    } else keep.add(parseInt(part, 10));
  }
  return keep;
}

function mulberry(seed: number) {
  let a = seed >>> 0;
  return () => {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/* ------------------------------- topo sort ------------------------------ */

export function topoSort(wf: Workflow): { order: string[]; cycle: boolean } {
  const indeg = new Map<string, number>();
  const adj = new Map<string, string[]>();
  wf.nodes.forEach((n) => {
    indeg.set(n.id, 0);
    adj.set(n.id, []);
  });
  for (const e of wf.edges) {
    if (!indeg.has(e.source) || !indeg.has(e.target)) continue;
    adj.get(e.source)!.push(e.target);
    indeg.set(e.target, (indeg.get(e.target) ?? 0) + 1);
  }
  const q: string[] = [];
  indeg.forEach((d, id) => d === 0 && q.push(id));
  const order: string[] = [];
  while (q.length) {
    const id = q.shift()!;
    order.push(id);
    for (const nb of adj.get(id) ?? []) {
      indeg.set(nb, indeg.get(nb)! - 1);
      if (indeg.get(nb) === 0) q.push(nb);
    }
  }
  return { order, cycle: order.length !== wf.nodes.length };
}

/* ---------------------------- run one node ------------------------------ */

export function runNode(node: WorkflowNode, inputs: Inputs): NodeResult {
  const t0 = performance.now();
  const tool = getTool(node.toolId);
  const rowsIn = Object.values(inputs).flat().reduce((s, tb) => s + tb.rows.length, 0);
  const transform = TRANSFORMS[node.toolId];
  let outputs: Outputs;
  let warning: string | undefined;
  if (transform) {
    outputs = transform(inputs, node.config, node);
  } else {
    // pass-through for not-yet-implemented tools so the DAG keeps flowing
    const passthrough = firstInput(inputs);
    const outName = tool?.outputs[0]?.name ?? 'output';
    outputs = { [outName]: passthrough };
    if (tool && tool.outputs.length) warning = `${tool.name} runs on the engine; client preview is pass-through.`;
  }
  const rowsOut = Object.values(outputs).reduce((s, tb) => s + tb.rows.length, 0);
  return { outputs, rowsIn, rowsOut, ms: performance.now() - t0, ...(warning ? { warning } : {}) };
}

export const isRunnable = (toolId: string): boolean => toolId in TRANSFORMS;

/* ---------------- lightweight materialization for previews --------------- */
/* Runs the ancestor sub-DAG of `nodeId` (data is small) and returns outputs.
   Used by the config panel (live schemas) and preview grid before a full run. */

const previewCache = new Map<string, Record<string, Outputs>>();

function ancestorsIncl(wf: Workflow, target: string): Set<string> {
  const need = new Set<string>([target]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const e of wf.edges)
      if (need.has(e.target) && !need.has(e.source)) {
        need.add(e.source);
        changed = true;
      }
  }
  return need;
}

/** Execute everything needed to produce `nodeId`'s outputs (capped for speed). */
export function materialize(wf: Workflow, nodeId: string, cap = 5000): Record<string, Outputs> {
  const need = ancestorsIncl(wf, nodeId);
  const sig =
    nodeId +
    '::' +
    wf.nodes
      .filter((n) => need.has(n.id))
      .map((n) => `${n.id}:${n.toolId}:${JSON.stringify(n.config)}`)
      .join('|') +
    '::' +
    wf.edges.filter((e) => need.has(e.target)).map((e) => `${e.source}.${e.sourceAnchor}>${e.target}.${e.targetAnchor}`).join('|');
  const hit = previewCache.get(sig);
  if (hit) return hit;

  const { order, cycle } = topoSort(wf);
  const outputs: Record<string, Outputs> = {};
  if (cycle) return outputs;
  for (const id of order) {
    if (!need.has(id)) continue;
    const node = wf.nodes.find((n) => n.id === id);
    if (!node) continue;
    const inputs: Record<string, Table[]> = {};
    for (const e of wf.edges.filter((x) => x.target === id)) {
      const src = outputs[e.source]?.[e.sourceAnchor];
      if (src) (inputs[e.targetAnchor] ??= []).push(capTable(src, cap));
    }
    try {
      outputs[id] = runNode(node, inputs).outputs;
    } catch {
      outputs[id] = {};
    }
  }
  if (previewCache.size > 40) previewCache.clear();
  previewCache.set(sig, outputs);
  return outputs;
}

function capTable(tb: Table, cap: number): Table {
  return tb.rows.length > cap ? { schema: tb.schema, rows: tb.rows.slice(0, cap) } : tb;
}

/** Best-effort incoming schema for a node's primary input anchor. */
export function incomingSchema(wf: Workflow, nodeId: string): Schema {
  const inEdges = wf.edges.filter((e) => e.target === nodeId);
  if (!inEdges.length) return [];
  const outs = materialize(wf, nodeId);
  for (const e of inEdges) {
    const tb = outs[e.source]?.[e.sourceAnchor];
    if (tb && tb.schema.length) return tb.schema;
  }
  return [];
}

/** Materialize a specific node output as a table (for the preview grid). */
export function previewTable(wf: Workflow, nodeId: string, anchor: string): Table {
  const outs = materialize(wf, nodeId);
  return outs[nodeId]?.[anchor] ?? EMPTY_TABLE;
}
