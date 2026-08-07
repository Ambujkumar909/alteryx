/* =========================================================================
   USER UPLOADS — turn ANY tabular file into a typed Table, in the browser.
     • Excel .xlsx / .xls / .xlsb / .ods  → SheetJS
     • Delimited .csv / .tsv / .txt        → RFC-4180 parser, delimiter auto-detect
     • .json (array of objects, or {rows})
   Handles: BOM, quoted fields with embedded commas/newlines, Excel serial dates,
   blank leading rows, header not on row 1, empty + duplicate column names.
   ========================================================================= */

import * as XLSX from 'xlsx';
import type { Cell, DType, Row, Schema, Table } from './types';

const TABLES = new Map<string, Table>();

export const uploadKey = (name: string): string => `upload:${name}`;
export const getUpload = (id: string): Table | undefined => TABLES.get(id);
export const putUpload = (id: string, table: Table): void => {
  TABLES.set(id, table);
};

/* --------------------------- value normalisation -------------------------- */

const pad = (n: number) => String(n).padStart(2, '0');
function normalize(v: unknown): Cell {
  if (v === null || v === undefined) return null;
  if (v instanceof Date) {
    if (Number.isNaN(v.getTime())) return null;
    const dateOnly = v.getHours() === 0 && v.getMinutes() === 0 && v.getSeconds() === 0;
    return dateOnly
      ? `${v.getFullYear()}-${pad(v.getMonth() + 1)}-${pad(v.getDate())}`
      : `${v.getFullYear()}-${pad(v.getMonth() + 1)}-${pad(v.getDate())} ${pad(v.getHours())}:${pad(v.getMinutes())}:${pad(v.getSeconds())}`;
  }
  if (typeof v === 'number') return Number.isFinite(v) ? v : null;
  if (typeof v === 'boolean') return v;
  const s = String(v);
  return s;
}

const coerceStr = (raw: string): Cell => {
  const s = raw.trim();
  if (s === '') return null;
  if (s === 'true' || s === 'TRUE') return true;
  if (s === 'false' || s === 'FALSE') return false;
  const money = s.replace(/^[$₹€£]\s?/, '').replace(/,(?=\d{3}(\D|$))/g, '');
  if (/^-?\d{1,15}$/.test(money)) return parseInt(money, 10);
  if (/^-?\d*\.\d+$/.test(money)) return parseFloat(money);
  return raw;
};

const inferType = (v: Cell): DType => {
  if (v === null) return 'string';
  if (typeof v === 'boolean') return 'bool';
  if (typeof v === 'number') return Number.isInteger(v) ? 'int' : 'float';
  if (/^-?\d+$/.test(v)) return 'int';
  if (/^-?\d*\.\d+$/.test(v)) return 'float';
  if (/^\d{4}-\d{2}-\d{2}/.test(v)) return v.length > 10 ? 'datetime' : 'date';
  return 'string';
};

/* ----------------------- header + table construction ---------------------- */

function dedupeNames(raw: (string | null)[]): string[] {
  const seen = new Map<string, number>();
  return raw.map((r, i) => {
    let name = (r ?? '').toString().trim();
    if (!name) name = `Column ${i + 1}`;
    if (seen.has(name)) {
      const n = seen.get(name)! + 1;
      seen.set(name, n);
      return `${name} ${n}`;
    }
    seen.set(name, 1);
    return name;
  });
}

const isFilled = (c: unknown): boolean => c !== null && c !== undefined && String(c).trim() !== '';
const nonEmptyCount = (row: unknown[]): number => row.filter(isFilled).length;

// a "label" is a non-numeric, non-date text cell — headers are made of these
const isLabel = (c: unknown): boolean => {
  if (!isFilled(c) || c instanceof Date || typeof c === 'number' || typeof c === 'boolean') return false;
  const s = String(c).trim();
  return !/^-?[\d.,]+%?$/.test(s);
};

/** Build a typed Table from an array-of-arrays, auto-detecting the header row. */
function aoaToTable(aoa: unknown[][], coerceCells: boolean): Table {
  // drop fully-empty rows
  const rows = aoa.filter((r) => nonEmptyCount(r) > 0);
  if (!rows.length) return { schema: [], rows: [] };

  // header = first row that is mostly text LABELS (headers are words, data is
  // numbers/dates). Falls back to the most-filled row if nothing looks label-y.
  const window = rows.slice(0, 12);
  let headerIdx = -1;
  window.forEach((r, i) => {
    if (headerIdx !== -1) return;
    const ne = nonEmptyCount(r);
    const labels = r.filter(isLabel).length;
    if (ne >= 2 && labels / ne >= 0.6) headerIdx = i;
  });
  if (headerIdx === -1) {
    let best = -1;
    window.forEach((r, i) => {
      const c = nonEmptyCount(r);
      if (c > best) {
        best = c;
        headerIdx = i;
      }
    });
    if (headerIdx === -1) headerIdx = 0;
  }

  let width = 0;
  for (const r of rows) if (r.length > width) width = r.length;
  const headerRow = rows[headerIdx]!;
  const names = dedupeNames(Array.from({ length: width }, (_, i) => (headerRow[i] ?? null) as string | null));

  const dataRows: Row[] = [];
  for (let i = headerIdx + 1; i < rows.length; i++) {
    const src = rows[i]!;
    const row: Row = {};
    for (let c = 0; c < width; c++) {
      const raw = src[c];
      row[names[c]!] = coerceCells && typeof raw === 'string' ? coerceStr(raw) : normalize(raw);
    }
    dataRows.push(row);
  }

  const schema: Schema = names.map((name) => {
    const sample = dataRows.find((r) => r[name] !== null && r[name] !== undefined && r[name] !== '')?.[name] ?? null;
    return { name, type: inferType(sample ?? null) };
  });
  return { schema, rows: dataRows };
}

/* ------------------------------ CSV / TSV -------------------------------- */

function detectDelimiter(sample: string): string {
  const candidates = [',', ';', '\t', '|'];
  const lines = sample.split('\n').slice(0, 20).filter((l) => l.trim());
  let best = ',';
  let bestScore = -1;
  for (const d of candidates) {
    const counts = lines.map((l) => splitDelimited(l, d).length);
    if (!counts.length) continue;
    const mode = counts.sort((a, b) => a - b)[Math.floor(counts.length / 2)]!;
    if (mode < 2) continue;
    const consistent = counts.filter((c) => c === mode).length / counts.length;
    const score = mode * consistent;
    if (score > bestScore) {
      bestScore = score;
      best = d;
    }
  }
  return best;
}

// single-line splitter (used only for delimiter sniffing)
function splitDelimited(line: string, delim: string): string[] {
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
    else if (c === delim) {
      out.push(cur);
      cur = '';
    } else cur += c;
  }
  out.push(cur);
  return out;
}

/** Full RFC-4180 parser: handles quoted fields with embedded delimiters & newlines. */
function parseDelimitedToAoa(text: string, delim: string): unknown[][] {
  const rows: string[][] = [];
  let row: string[] = [];
  let cur = '';
  let q = false;
  const n = text.length;
  for (let i = 0; i < n; i++) {
    const c = text[i]!;
    if (q) {
      if (c === '"') {
        if (text[i + 1] === '"') {
          cur += '"';
          i++;
        } else q = false;
      } else cur += c;
    } else if (c === '"') {
      q = true;
    } else if (c === delim) {
      row.push(cur);
      cur = '';
    } else if (c === '\n') {
      row.push(cur);
      rows.push(row);
      row = [];
      cur = '';
    } else if (c === '\r') {
      // swallow; \n handles the row break
    } else {
      cur += c;
    }
  }
  if (cur !== '' || row.length) {
    row.push(cur);
    rows.push(row);
  }
  return rows;
}

export function parseDelimitedText(text: string): Table {
  const clean = text.replace(/^﻿/, ''); // strip BOM
  if (!clean.trim()) return { schema: [], rows: [] };
  const delim = detectDelimiter(clean);
  const aoa = parseDelimitedToAoa(clean, delim);
  return aoaToTable(aoa, true);
}

/* -------------------------------- JSON ---------------------------------- */

export function parseJsonText(text: string): Table {
  const data = JSON.parse(text.replace(/^﻿/, ''));
  const arr: Row[] = Array.isArray(data) ? data : Array.isArray(data?.rows) ? data.rows : [data];
  const names: string[] = [];
  for (const r of arr) for (const k of Object.keys(r ?? {})) if (!names.includes(k)) names.push(k);
  const rows = arr.map((r) => {
    const o: Row = {};
    names.forEach((k) => (o[k] = normalize((r as Row)?.[k])));
    return o;
  });
  const schema: Schema = names.map((name) => {
    const sample = rows.find((r) => r[name] !== null && r[name] !== '')?.[name] ?? null;
    return { name, type: inferType(sample ?? null) };
  });
  return { schema, rows };
}

/* ------------------------------- Excel ---------------------------------- */

function parseExcel(buf: ArrayBuffer): Table {
  const wb = XLSX.read(buf, { type: 'array', cellDates: true, dense: false });
  // pick the first sheet that actually has data
  let bestSheet = wb.SheetNames[0]!;
  let bestRows = -1;
  for (const name of wb.SheetNames) {
    const ws = wb.Sheets[name];
    if (!ws || !ws['!ref']) continue;
    const range = XLSX.utils.decode_range(ws['!ref']);
    const count = range.e.r - range.s.r;
    if (count > bestRows) {
      bestRows = count;
      bestSheet = name;
    }
  }
  const ws = wb.Sheets[bestSheet]!;
  const aoa = XLSX.utils.sheet_to_json<unknown[]>(ws, { header: 1, defval: null, blankrows: false, raw: true });
  return aoaToTable(aoa, false);
}

/* ------------------------------ dispatch -------------------------------- */

const ext = (name: string): string => name.toLowerCase().split('.').pop() ?? '';

/** Read a File and turn it into a typed Table. Handles CSV/TSV/TXT/JSON/Excel. */
export async function parseFile(file: File): Promise<Table> {
  const e = ext(file.name);
  if (['xlsx', 'xls', 'xlsb', 'xlsm', 'ods'].includes(e)) {
    const buf = await file.arrayBuffer();
    return parseExcel(buf);
  }
  if (e === 'json') return parseJsonText(await file.text());
  if (e === 'ndjson' || e === 'jsonl') {
    const rowsText = (await file.text()).replace(/^﻿/, '').split('\n').filter((l) => l.trim());
    return parseJsonText(`[${rowsText.join(',')}]`);
  }
  // sniff: if a non-.csv file is actually a zip (xlsx), route to Excel
  const buf = await file.arrayBuffer();
  const head = new Uint8Array(buf.slice(0, 4));
  if (head[0] === 0x50 && head[1] === 0x4b) return parseExcel(buf); // "PK" zip → xlsx
  if (head[0] === 0xd0 && head[1] === 0xcf) return parseExcel(buf); // OLE2 → legacy .xls
  const text = new TextDecoder('utf-8').decode(buf);
  return parseDelimitedText(text);
}
