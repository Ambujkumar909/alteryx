/* Self-check for Find and Replace. Run:
     npx esbuild src/shared/findReplace.check.ts --bundle --platform=node --outfile=node_modules/.cache/fr.cjs --log-level=error && node node_modules/.cache/fr.cjs */
import { findInWorkflow, replaceInWorkflow } from './findReplace';
import type { Workflow } from './types';

const eq = (got: unknown, want: unknown, msg: string) => {
  if (JSON.stringify(got) !== JSON.stringify(want)) throw new Error(`${msg}: want ${JSON.stringify(want)} got ${JSON.stringify(got)}`);
};
const wf: Workflow = {
  id: 'w', name: 'w', edges: [],
  nodes: [
    { id: 'a', toolId: 'velocity.formula', x: 0, y: 0, label: 'Region calc',
      config: { formulas: [{ target: 'R', expression: '[Region] + "-" + [region_code]' }] } },
    { id: 'b', toolId: 'velocity.filter', x: 0, y: 0, config: { expression: '[Sales] > 10' } },
  ],
};
eq(findInWorkflow(wf, 'region').map((h) => [h.nodeId, h.path]), [['a', 'label'], ['a', 'formulas.0.expression']], 'case-blind find in label + nested config');
eq(findInWorkflow(wf, 'Region', { matchCase: true }).length, 2, 'match case');
eq(findInWorkflow(wf, 'region', { wholeWord: true, matchCase: true }).length, 0, 'whole word: region_code is not "region"');
const r = replaceInWorkflow(wf, '[Region]', '[Zone]');
eq((r.nodes[0]!.config.formulas as { expression: string }[])[0]!.expression, '[Zone] + "-" + [region_code]', 'replace is literal, not regex');
eq(replaceInWorkflow(wf, 'Sales', 'Revenue', {}, new Set(['a'])).nodes[1]!.config.expression, '[Sales] > 10', 'replace only in selected tools');
console.log('findReplace.check: all assertions passed');
