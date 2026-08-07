/* =========================================================================
   VELOCITY EXPRESSION LANGUAGE (VEL)
   A superset of Alteryx's formula language. Tokenizer -> Pratt parser -> eval.
   Supports: [Column] refs, bare idents, arithmetic, comparison, boolean,
   string concat, IF/THEN/ELSEIF/ELSE/ENDIF, IIF, and a 60+ function library.
   ========================================================================= */

import type { Cell, Row } from './types';

export interface EvalError {
  message: string;
  pos?: number;
}
export class VelError extends Error {}

/* ---------------------------------- lexer -------------------------------- */

type TokType =
  | 'num'
  | 'str'
  | 'col'
  | 'ident'
  | 'op'
  | 'lparen'
  | 'rparen'
  | 'comma'
  | 'kw'
  | 'eof';

interface Tok {
  t: TokType;
  v: string;
  pos: number;
}

const KEYWORDS = new Set([
  'IF',
  'THEN',
  'ELSEIF',
  'ELSE',
  'ENDIF',
  'AND',
  'OR',
  'NOT',
  'IN',
  'NULL',
  'TRUE',
  'FALSE',
]);

function lex(src: string): Tok[] {
  const toks: Tok[] = [];
  let i = 0;
  const n = src.length;
  while (i < n) {
    const c = src[i]!;
    if (c === ' ' || c === '\t' || c === '\n' || c === '\r') {
      i++;
      continue;
    }
    // comments
    if (c === '/' && src[i + 1] === '/') {
      while (i < n && src[i] !== '\n') i++;
      continue;
    }
    if (c === '/' && src[i + 1] === '*') {
      i += 2;
      while (i + 1 < n && !(src[i] === '*' && src[i + 1] === '/')) i++;
      i += 2;
      continue;
    }
    const start = i;
    // [Column reference]
    if (c === '[') {
      i++;
      let name = '';
      while (i < n && src[i] !== ']') name += src[i++];
      if (src[i] !== ']') throw new VelError('Unclosed [column] reference');
      i++;
      toks.push({ t: 'col', v: name, pos: start });
      continue;
    }
    // string literals
    if (c === '"' || c === "'") {
      const q = c;
      i++;
      let s = '';
      while (i < n && src[i] !== q) {
        if (src[i] === '\\' && i + 1 < n) {
          const nx = src[++i]!;
          s += nx === 'n' ? '\n' : nx === 't' ? '\t' : nx;
          i++;
        } else {
          s += src[i++];
        }
      }
      if (src[i] !== q) throw new VelError('Unterminated string literal');
      i++;
      toks.push({ t: 'str', v: s, pos: start });
      continue;
    }
    // numbers
    if (/[0-9]/.test(c) || (c === '.' && /[0-9]/.test(src[i + 1] ?? ''))) {
      let num = '';
      while (i < n && /[0-9._]/.test(src[i]!)) num += src[i++];
      toks.push({ t: 'num', v: num.replace(/_/g, ''), pos: start });
      continue;
    }
    // identifiers / keywords / function names
    if (/[A-Za-z_]/.test(c)) {
      let id = '';
      while (i < n && /[A-Za-z0-9_]/.test(src[i]!)) id += src[i++];
      const up = id.toUpperCase();
      if (KEYWORDS.has(up)) toks.push({ t: 'kw', v: up, pos: start });
      else toks.push({ t: 'ident', v: id, pos: start });
      continue;
    }
    // multi-char operators
    const two = src.slice(i, i + 2);
    if (['==', '!=', '<>', '<=', '>=', '&&', '||'].includes(two)) {
      toks.push({ t: 'op', v: two, pos: start });
      i += 2;
      continue;
    }
    if ('+-*/%<>=!'.includes(c)) {
      toks.push({ t: 'op', v: c, pos: start });
      i++;
      continue;
    }
    if (c === '(') {
      toks.push({ t: 'lparen', v: c, pos: start });
      i++;
      continue;
    }
    if (c === ')') {
      toks.push({ t: 'rparen', v: c, pos: start });
      i++;
      continue;
    }
    if (c === ',') {
      toks.push({ t: 'comma', v: c, pos: start });
      i++;
      continue;
    }
    throw new VelError(`Unexpected character '${c}' at ${i}`);
  }
  toks.push({ t: 'eof', v: '', pos: n });
  return toks;
}

/* ---------------------------------- AST ---------------------------------- */

type Node =
  | { k: 'num'; v: number }
  | { k: 'str'; v: string }
  | { k: 'bool'; v: boolean }
  | { k: 'null' }
  | { k: 'col'; name: string }
  | { k: 'unary'; op: string; e: Node }
  | { k: 'bin'; op: string; l: Node; r: Node }
  | { k: 'call'; name: string; args: Node[] }
  | { k: 'if'; branches: { cond: Node; then: Node }[]; else: Node | null };

/* --------------------------------- parser -------------------------------- */

class Parser {
  private p = 0;
  constructor(private toks: Tok[]) {}
  private peek(): Tok {
    return this.toks[this.p]!;
  }
  private next(): Tok {
    return this.toks[this.p++]!;
  }
  private expect(t: TokType, v?: string): Tok {
    const tk = this.next();
    if (tk.t !== t || (v !== undefined && tk.v !== v))
      throw new VelError(`Expected ${v ?? t} but got '${tk.v || tk.t}'`);
    return tk;
  }

  parse(): Node {
    const e = this.parseExpr(0);
    if (this.peek().t !== 'eof')
      throw new VelError(`Unexpected '${this.peek().v}'`);
    return e;
  }

  // precedence-climbing
  private buildIn(left: Node, negate: boolean): Node {
    this.expect('lparen');
    const items: Node[] = [];
    if (this.peek().t !== 'rparen') {
      items.push(this.parseExpr(0));
      while (this.peek().t === 'comma') {
        this.next();
        items.push(this.parseExpr(0));
      }
    }
    this.expect('rparen');
    let chain: Node | null = null;
    for (const it of items) {
      const eq: Node = { k: 'bin', op: '==', l: left, r: it };
      chain = chain ? { k: 'bin', op: 'OR', l: chain, r: eq } : eq;
    }
    if (!chain) chain = { k: 'bool', v: false };
    return negate ? { k: 'unary', op: '!', e: chain } : chain;
  }

  private parseExpr(minBp: number): Node {
    let left = this.parseUnary();
    for (;;) {
      const tk = this.peek();
      if (tk.t === 'kw' && tk.v === 'IN' && minBp <= 5) {
        this.next();
        left = this.buildIn(left, false);
        continue;
      }
      if (tk.t === 'kw' && tk.v === 'NOT' && minBp <= 5 && this.toks[this.p + 1]?.v === 'IN') {
        this.next();
        this.next();
        left = this.buildIn(left, true);
        continue;
      }
      const op = tk.t === 'op' ? tk.v : tk.t === 'kw' && (tk.v === 'AND' || tk.v === 'OR') ? tk.v : null;
      if (!op) break;
      const bp = BINDING[op];
      if (bp === undefined || bp.left < minBp) break;
      this.next();
      const right = this.parseExpr(bp.right);
      left = { k: 'bin', op, l: left, r: right };
    }
    return left;
  }

  private parseUnary(): Node {
    const tk = this.peek();
    if (tk.t === 'op' && (tk.v === '-' || tk.v === '+' || tk.v === '!')) {
      this.next();
      return { k: 'unary', op: tk.v, e: this.parseUnary() };
    }
    if (tk.t === 'kw' && tk.v === 'NOT') {
      this.next();
      return { k: 'unary', op: '!', e: this.parseUnary() };
    }
    return this.parsePrimary();
  }

  private parsePrimary(): Node {
    const tk = this.next();
    switch (tk.t) {
      case 'num':
        return { k: 'num', v: Number(tk.v) };
      case 'str':
        return { k: 'str', v: tk.v };
      case 'col':
        return { k: 'col', name: tk.v };
      case 'lparen': {
        const e = this.parseExpr(0);
        this.expect('rparen');
        return e;
      }
      case 'kw':
        if (tk.v === 'TRUE') return { k: 'bool', v: true };
        if (tk.v === 'FALSE') return { k: 'bool', v: false };
        if (tk.v === 'NULL') return { k: 'null' };
        if (tk.v === 'IF') return this.parseIf();
        throw new VelError(`Unexpected keyword ${tk.v}`);
      case 'ident': {
        if (this.peek().t === 'lparen') {
          this.next();
          const args: Node[] = [];
          if (this.peek().t !== 'rparen') {
            args.push(this.parseExpr(0));
            while (this.peek().t === 'comma') {
              this.next();
              args.push(this.parseExpr(0));
            }
          }
          this.expect('rparen');
          return { k: 'call', name: tk.v.toUpperCase(), args };
        }
        // bare identifier => treat as column
        return { k: 'col', name: tk.v };
      }
      default:
        throw new VelError(`Unexpected token '${tk.v || tk.t}'`);
    }
  }

  private parseIf(): Node {
    const branches: { cond: Node; then: Node }[] = [];
    let cond = this.parseExpr(0);
    this.expect('kw', 'THEN');
    let then = this.parseExpr(0);
    branches.push({ cond, then });
    let els: Node | null = null;
    for (;;) {
      const tk = this.peek();
      if (tk.t === 'kw' && tk.v === 'ELSEIF') {
        this.next();
        cond = this.parseExpr(0);
        this.expect('kw', 'THEN');
        then = this.parseExpr(0);
        branches.push({ cond, then });
      } else if (tk.t === 'kw' && tk.v === 'ELSE') {
        this.next();
        els = this.parseExpr(0);
        this.expect('kw', 'ENDIF');
        break;
      } else if (tk.t === 'kw' && tk.v === 'ENDIF') {
        this.next();
        break;
      } else {
        throw new VelError('Expected ELSEIF, ELSE or ENDIF');
      }
    }
    return { k: 'if', branches, else: els };
  }
}

const BINDING: Record<string, { left: number; right: number }> = {
  OR: { left: 1, right: 2 },
  '||': { left: 1, right: 2 },
  AND: { left: 3, right: 4 },
  '&&': { left: 3, right: 4 },
  '==': { left: 5, right: 6 },
  '!=': { left: 5, right: 6 },
  '<>': { left: 5, right: 6 },
  '<': { left: 5, right: 6 },
  '<=': { left: 5, right: 6 },
  '>': { left: 5, right: 6 },
  '>=': { left: 5, right: 6 },
  '+': { left: 7, right: 8 },
  '-': { left: 7, right: 8 },
  '*': { left: 9, right: 10 },
  '/': { left: 9, right: 10 },
  '%': { left: 9, right: 10 },
};

/* ------------------------------- evaluator ------------------------------- */

const toNum = (v: Cell): number => {
  if (v === null || v === '') return NaN;
  if (typeof v === 'boolean') return v ? 1 : 0;
  const n = typeof v === 'number' ? v : Number(v);
  return n;
};
const toStr = (v: Cell): string => (v === null ? '' : String(v));
const truthy = (v: Cell): boolean => {
  if (v === null) return false;
  if (typeof v === 'boolean') return v;
  if (typeof v === 'number') return v !== 0 && !Number.isNaN(v);
  return v !== '' && v !== '0' && v.toLowerCase() !== 'false';
};

type Fn = (args: Cell[]) => Cell;

const FUNCS: Record<string, Fn> = {
  // --- string ---
  UPPERCASE: (a) => toStr(a[0] ?? null).toUpperCase(),
  LOWERCASE: (a) => toStr(a[0] ?? null).toLowerCase(),
  TRIM: (a) => toStr(a[0] ?? null).trim(),
  TRIMLEFT: (a) => toStr(a[0] ?? null).replace(/^\s+/, ''),
  TRIMRIGHT: (a) => toStr(a[0] ?? null).replace(/\s+$/, ''),
  LENGTH: (a) => toStr(a[0] ?? null).length,
  LEFT: (a) => toStr(a[0] ?? null).slice(0, toNum(a[1] ?? 0)),
  RIGHT: (a) => {
    const s = toStr(a[0] ?? null);
    const k = toNum(a[1] ?? 0);
    return k <= 0 ? '' : s.slice(-k);
  },
  SUBSTRING: (a) => {
    const s = toStr(a[0] ?? null);
    const start = toNum(a[1] ?? 0);
    const len = a[2] === undefined ? undefined : toNum(a[2]);
    return len === undefined ? s.slice(start) : s.slice(start, start + len);
  },
  CONTAINS: (a) => toStr(a[0] ?? null).includes(toStr(a[1] ?? null)),
  STARTSWITH: (a) => toStr(a[0] ?? null).startsWith(toStr(a[1] ?? null)),
  ENDSWITH: (a) => toStr(a[0] ?? null).endsWith(toStr(a[1] ?? null)),
  REPLACE: (a) =>
    toStr(a[0] ?? null).split(toStr(a[1] ?? null)).join(toStr(a[2] ?? null)),
  REGEX_REPLACE: (a) =>
    toStr(a[0] ?? null).replace(new RegExp(toStr(a[1] ?? null), 'g'), toStr(a[2] ?? null)),
  REGEX_MATCH: (a) => new RegExp(toStr(a[1] ?? null)).test(toStr(a[0] ?? null)),
  PADLEFT: (a) => toStr(a[0] ?? null).padStart(toNum(a[1] ?? 0), toStr(a[2] ?? ' ') || ' '),
  PADRIGHT: (a) => toStr(a[0] ?? null).padEnd(toNum(a[1] ?? 0), toStr(a[2] ?? ' ') || ' '),
  FINDSTRING: (a) => toStr(a[0] ?? null).indexOf(toStr(a[1] ?? null)),
  REVERSESTRING: (a) => toStr(a[0] ?? null).split('').reverse().join(''),
  TITLECASE: (a) =>
    toStr(a[0] ?? null).replace(/\w\S*/g, (t) => t[0]!.toUpperCase() + t.slice(1).toLowerCase()),
  CONCAT: (a) => a.map(toStr).join(''),
  // --- math ---
  ABS: (a) => Math.abs(toNum(a[0] ?? null)),
  ROUND: (a) => {
    const x = toNum(a[0] ?? null);
    const d = a[1] === undefined ? 0 : toNum(a[1]);
    const f = 10 ** d;
    return Math.round(x * f) / f;
  },
  FLOOR: (a) => Math.floor(toNum(a[0] ?? null)),
  CEIL: (a) => Math.ceil(toNum(a[0] ?? null)),
  CEILING: (a) => Math.ceil(toNum(a[0] ?? null)),
  SQRT: (a) => Math.sqrt(toNum(a[0] ?? null)),
  POW: (a) => Math.pow(toNum(a[0] ?? null), toNum(a[1] ?? null)),
  EXP: (a) => Math.exp(toNum(a[0] ?? null)),
  LOG: (a) => Math.log(toNum(a[0] ?? null)),
  LOG10: (a) => Math.log10(toNum(a[0] ?? null)),
  MOD: (a) => toNum(a[0] ?? null) % toNum(a[1] ?? null),
  MIN: (a) => Math.min(...a.map(toNum)),
  MAX: (a) => Math.max(...a.map(toNum)),
  AVERAGE: (a) => a.reduce((s: number, x) => s + toNum(x), 0) / (a.length || 1),
  SUM: (a) => a.reduce((s: number, x) => s + toNum(x), 0),
  SIGN: (a) => Math.sign(toNum(a[0] ?? null)),
  RAND: () => Math.random(),
  PI: () => Math.PI,
  // --- conversion ---
  TONUMBER: (a) => {
    const n = toNum(a[0] ?? null);
    return Number.isNaN(n) ? null : n;
  },
  TOSTRING: (a) => toStr(a[0] ?? null),
  INT: (a) => Math.trunc(toNum(a[0] ?? null)),
  // --- conditional / null ---
  IIF: (a) => (truthy(a[0] ?? null) ? (a[1] ?? null) : (a[2] ?? null)),
  ISNULL: (a) => a[0] === null || a[0] === undefined,
  ISEMPTY: (a) => a[0] === null || a[0] === undefined || a[0] === '',
  COALESCE: (a) => {
    for (const x of a) if (x !== null && x !== undefined && x !== '') return x;
    return null;
  },
  IFNULL: (a) => (a[0] === null || a[0] === undefined ? (a[1] ?? null) : (a[0] ?? null)),
  ISNUMBER: (a) => !Number.isNaN(toNum(a[0] ?? null)),
  // --- date/time (ISO string based) ---
  NOW: () => new Date().toISOString(),
  TODAY: () => new Date().toISOString().slice(0, 10),
  YEAR: (a) => new Date(toStr(a[0] ?? null)).getFullYear(),
  MONTH: (a) => new Date(toStr(a[0] ?? null)).getMonth() + 1,
  DAY: (a) => new Date(toStr(a[0] ?? null)).getDate(),
  DATEADD: (a) => {
    const d = new Date(toStr(a[0] ?? null));
    d.setDate(d.getDate() + toNum(a[1] ?? 0));
    return d.toISOString().slice(0, 10);
  },
  DATEDIFF: (a) => {
    const d1 = new Date(toStr(a[0] ?? null)).getTime();
    const d2 = new Date(toStr(a[1] ?? null)).getTime();
    return Math.round((d1 - d2) / 86_400_000);
  },

  // --- Alteryx-parity additions ---
  SWITCH: (a) => {
    const val = a[0] ?? null;
    const def = a[1] ?? null;
    for (let i = 2; i + 1 < a.length; i += 2) if (eq(val, a[i] ?? null)) return a[i + 1] ?? null;
    return def;
  },
  GETLEFT: (a) => {
    const s = toStr(a[0] ?? null);
    const i = s.indexOf(toStr(a[1] ?? null));
    return i < 0 ? s : s.slice(0, i);
  },
  GETRIGHT: (a) => {
    const s = toStr(a[0] ?? null);
    const d = toStr(a[1] ?? null);
    const i = s.indexOf(d);
    return i < 0 ? '' : s.slice(i + d.length);
  },
  GETWORD: (a) => {
    const w = toStr(a[0] ?? null).trim().split(/\s+/);
    return w[toNum(a[1] ?? 0)] ?? '';
  },
  GETPART: (a) => {
    const p = toStr(a[0] ?? null).split(toStr(a[1] ?? null));
    return p[toNum(a[2] ?? 0)] ?? '';
  },
  COUNTWORDS: (a) => {
    const s = toStr(a[0] ?? null).trim();
    return s ? s.split(/\s+/).length : 0;
  },
  FINDNTH: (a) => {
    const s = toStr(a[0] ?? null);
    const t = toStr(a[1] ?? null);
    const inst = toNum(a[2] ?? 1);
    let idx = -1;
    for (let k = 0; k < inst; k++) {
      idx = s.indexOf(t, idx + 1);
      if (idx < 0) return -1;
    }
    return idx;
  },
  REPLACEFIRST: (a) => {
    const s = toStr(a[0] ?? null);
    const t = toStr(a[1] ?? null);
    const i = s.indexOf(t);
    return i < 0 ? s : s.slice(0, i) + toStr(a[2] ?? null) + s.slice(i + t.length);
  },
  REPLACECHAR: (a) => toStr(a[0] ?? null).split(toStr(a[1] ?? null)).join(toStr(a[2] ?? null)),
  STRIPQUOTES: (a) => {
    const s = toStr(a[0] ?? null);
    return (s.startsWith('"') && s.endsWith('"')) || (s.startsWith("'") && s.endsWith("'")) ? s.slice(1, -1) : s;
  },
  REGEX_COUNTMATCHES: (a) => {
    const m = toStr(a[0] ?? null).match(new RegExp(toStr(a[1] ?? null), 'g'));
    return m ? m.length : 0;
  },
  UUIDCREATE: () => (typeof crypto !== 'undefined' && crypto.randomUUID ? crypto.randomUUID() : String(Math.random())),
  CHARFROMINT: (a) => String.fromCharCode(toNum(a[0] ?? null)),
  CHARTOINT: (a) => toStr(a[0] ?? null).charCodeAt(0) || 0,
  TODEGREES: (a) => (toNum(a[0] ?? null) * 180) / Math.PI,
  TORADIANS: (a) => (toNum(a[0] ?? null) * Math.PI) / 180,
  SIN: (a) => Math.sin(toNum(a[0] ?? null)),
  COS: (a) => Math.cos(toNum(a[0] ?? null)),
  TAN: (a) => Math.tan(toNum(a[0] ?? null)),
  ASIN: (a) => Math.asin(toNum(a[0] ?? null)),
  ACOS: (a) => Math.acos(toNum(a[0] ?? null)),
  ATAN: (a) => Math.atan(toNum(a[0] ?? null)),
  ATAN2: (a) => Math.atan2(toNum(a[0] ?? null), toNum(a[1] ?? null)),
  SINH: (a) => Math.sinh(toNum(a[0] ?? null)),
  COSH: (a) => Math.cosh(toNum(a[0] ?? null)),
  TANH: (a) => Math.tanh(toNum(a[0] ?? null)),
  FACTORIAL: (a) => {
    const nn = Math.trunc(toNum(a[0] ?? null));
    let r = 1;
    for (let k = 2; k <= nn; k++) r *= k;
    return r;
  },
  MEDIAN: (a) => {
    const nums = a.map(toNum).filter((x) => !Number.isNaN(x)).sort((x, y) => x - y);
    if (!nums.length) return null;
    const m = Math.floor(nums.length / 2);
    return nums.length % 2 ? nums[m]! : (nums[m - 1]! + nums[m]!) / 2;
  },
  AVERAGENONNULL: (a) => {
    const nums = a.map(toNum).filter((x) => !Number.isNaN(x));
    return nums.length ? nums.reduce((s: number, x) => s + x, 0) / nums.length : null;
  },
  RANDINT: (a) => Math.floor(Math.random() * (toNum(a[0] ?? 0) + 1)),
  // datetime aliases
  DATETIMEYEAR: (a) => new Date(toStr(a[0] ?? null)).getFullYear(),
  DATETIMEMONTH: (a) => new Date(toStr(a[0] ?? null)).getMonth() + 1,
  DATETIMEDAY: (a) => new Date(toStr(a[0] ?? null)).getDate(),
  DATETIMEHOUR: (a) => new Date(toStr(a[0] ?? null)).getHours(),
  DATETIMENOW: () => new Date().toISOString(),
  DATETIMETODAY: () => new Date().toISOString().slice(0, 10),
  TODATE: (a) => toStr(a[0] ?? null).slice(0, 10),
  TODATETIME: (a) => toStr(a[0] ?? null),
  DATETIMEADD: (a) => {
    const d = new Date(toStr(a[0] ?? null));
    const i = toNum(a[1] ?? 0);
    const u = toStr(a[2] ?? 'days').toLowerCase();
    if (u.startsWith('year')) d.setFullYear(d.getFullYear() + i);
    else if (u.startsWith('month')) d.setMonth(d.getMonth() + i);
    else if (u.startsWith('hour')) d.setHours(d.getHours() + i);
    else if (u.startsWith('minute')) d.setMinutes(d.getMinutes() + i);
    else if (u.startsWith('second')) d.setSeconds(d.getSeconds() + i);
    else d.setDate(d.getDate() + i);
    return d.toISOString();
  },
  DATETIMEDIFF: (a) => {
    const d1 = new Date(toStr(a[0] ?? null)).getTime();
    const d2 = new Date(toStr(a[1] ?? null)).getTime();
    const u = toStr(a[2] ?? 'days').toLowerCase();
    const ms = d1 - d2;
    if (u.startsWith('day')) return Math.round(ms / 86_400_000);
    if (u.startsWith('hour')) return Math.round(ms / 3_600_000);
    if (u.startsWith('minute')) return Math.round(ms / 60_000);
    if (u.startsWith('second')) return Math.round(ms / 1000);
    return Math.round(ms / 86_400_000);
  },
};

export const FUNCTION_NAMES = Object.keys(FUNCS).sort();

function evalNode(node: Node, row: Row): Cell {
  switch (node.k) {
    case 'num':
      return node.v;
    case 'str':
      return node.v;
    case 'bool':
      return node.v;
    case 'null':
      return null;
    case 'col': {
      const v = row[node.name];
      return v === undefined ? null : v;
    }
    case 'unary': {
      const e = evalNode(node.e, row);
      if (node.op === '-') return -toNum(e);
      if (node.op === '+') return toNum(e);
      return !truthy(e);
    }
    case 'call': {
      const fn = FUNCS[node.name];
      if (!fn) throw new VelError(`Unknown function ${node.name}()`);
      return fn(node.args.map((a) => evalNode(a, row)));
    }
    case 'if': {
      for (const b of node.branches) if (truthy(evalNode(b.cond, row))) return evalNode(b.then, row);
      return node.else ? evalNode(node.else, row) : null;
    }
    case 'bin': {
      const op = node.op;
      // boolean short-circuit
      if (op === 'AND' || op === '&&') return truthy(evalNode(node.l, row)) && truthy(evalNode(node.r, row));
      if (op === 'OR' || op === '||') return truthy(evalNode(node.l, row)) || truthy(evalNode(node.r, row));
      const l = evalNode(node.l, row);
      const r = evalNode(node.r, row);
      switch (op) {
        case '+':
          if (typeof l === 'string' || typeof r === 'string') return toStr(l) + toStr(r);
          return toNum(l) + toNum(r);
        case '-':
          return toNum(l) - toNum(r);
        case '*':
          return toNum(l) * toNum(r);
        case '/': {
          const d = toNum(r);
          return d === 0 ? null : toNum(l) / d;
        }
        case '%':
          return toNum(l) % toNum(r);
        case '==':
          return eq(l, r);
        case '!=':
        case '<>':
          return !eq(l, r);
        case '<':
          return cmp(l, r) < 0;
        case '<=':
          return cmp(l, r) <= 0;
        case '>':
          return cmp(l, r) > 0;
        case '>=':
          return cmp(l, r) >= 0;
        default:
          throw new VelError(`Unknown operator ${op}`);
      }
    }
  }
}

function eq(l: Cell, r: Cell): boolean {
  if (l === null || r === null) return l === r;
  if (typeof l === 'number' || typeof r === 'number') return toNum(l) === toNum(r);
  return String(l) === String(r);
}
function cmp(l: Cell, r: Cell): number {
  if (typeof l === 'number' || typeof r === 'number') {
    const a = toNum(l);
    const b = toNum(r);
    return a < b ? -1 : a > b ? 1 : 0;
  }
  const a = toStr(l);
  const b = toStr(r);
  return a < b ? -1 : a > b ? 1 : 0;
}

export interface CompiledExpr {
  eval: (row: Row) => Cell;
}

/** Compile a VEL expression once, evaluate per row. Throws VelError on parse. */
export function compile(src: string): CompiledExpr {
  const ast = new Parser(lex(src)).parse();
  return { eval: (row: Row) => evalNode(ast, row) };
}

/** Validate an expression; returns error message or null. */
export function validate(src: string): string | null {
  try {
    new Parser(lex(src)).parse();
    return null;
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}
