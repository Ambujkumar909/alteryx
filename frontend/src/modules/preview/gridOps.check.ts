/* Self-check for Results window search / sort / filter. Run:
     npx esbuild src/modules/preview/gridOps.check.ts --bundle --platform=node --outfile=node_modules/.cache/gc.cjs --log-level=error && node node_modules/.cache/gc.cjs */
import { toTsv, viewRows } from './gridOps';
import type { Row, Schema } from '../../shared/types';

const eq = (got: unknown, want: unknown, msg: string) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) throw new Error(`${msg}: want ${JSON.stringify(want)} got ${JSON.stringify(got)}`);
};
const schema: Schema = [{ name: 'city', type: 'string' }, { name: 'n', type: 'int' }];
const rows: Row[] = [
  { city: 'Pune', n: 10 },
  { city: 'mumbai', n: 2 },
  { city: null, n: 7 },
  { city: 'Delhi', n: 10 },
];
const cities = (r: Row[]) => r.map((x) => x.city);

eq(cities(viewRows(rows, schema, [], '', { col: 'n', dir: 'asc' })), ['mumbai', null, 'Pune', 'Delhi'], 'numeric sort, stable on ties');
eq(cities(viewRows(rows, schema, [], '', { col: 'city', dir: 'asc' })), [null, 'Delhi', 'mumbai', 'Pune'], 'text sort is case-blind, nulls first');
eq(cities(viewRows(rows, schema, [], 'MUM', null)), ['mumbai'], 'search is case-blind');
eq(cities(viewRows(rows, schema, [{ col: 'n', op: 'gt', value: '5' }], '', null)), ['Pune', null, 'Delhi'], 'gt compares numbers');
eq(cities(viewRows(rows, schema, [{ col: 'city', op: 'null', value: '' }], '', null)), [null], 'is null');
eq(cities(viewRows(rows, schema, [{ col: 'city', op: 'eq', value: 'pune' }], '', null)), ['Pune'], 'equals is case-blind');
eq(toTsv(rows.slice(0, 1), schema), 'city\tn\nPune\t10', 'tsv with header');
console.log('gridOps.check: all assertions passed');
