/* Find and Replace across a workflow (Designer: Edit > Find / Replace).
   Searches tool labels and every text value inside tool configurations. */
import type { Workflow } from './types';

export interface FindOpts {
  matchCase?: boolean;
  wholeWord?: boolean;
}
export interface FindHit {
  nodeId: string;
  path: string; // "label" or a config path like "formulas.0.expression"
  text: string; // the full matching value
}

function pattern(query: string, o: FindOpts): RegExp {
  const esc = query.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  return new RegExp(o.wholeWord ? `\\b${esc}\\b` : esc, o.matchCase ? 'g' : 'gi');
}

function walk(v: unknown, path: string, visit: (path: string, s: string) => void) {
  if (typeof v === 'string') visit(path, v);
  else if (Array.isArray(v)) v.forEach((x, i) => walk(x, path ? `${path}.${i}` : String(i), visit));
  else if (v && typeof v === 'object')
    for (const [k, x] of Object.entries(v)) walk(x, path ? `${path}.${k}` : k, visit);
}

export function findInWorkflow(wf: Workflow, query: string, o: FindOpts = {}): FindHit[] {
  if (!query) return [];
  const re = pattern(query, o);
  const hits: FindHit[] = [];
  for (const n of wf.nodes) {
    const test = (path: string, s: string) => {
      re.lastIndex = 0;
      if (re.test(s)) hits.push({ nodeId: n.id, path, text: s });
    };
    if (n.label) test('label', n.label);
    walk(n.config, '', test);
  }
  return hits;
}

function replaceDeep(v: unknown, re: RegExp, repl: string): unknown {
  if (typeof v === 'string') return v.replace(re, () => repl);
  if (Array.isArray(v)) return v.map((x) => replaceDeep(x, re, repl));
  if (v && typeof v === 'object')
    return Object.fromEntries(Object.entries(v).map(([k, x]) => [k, replaceDeep(x, re, repl)]));
  return v;
}

/** Replace in the given tools (all tools when `only` is omitted). Returns a new workflow. */
export function replaceInWorkflow(wf: Workflow, query: string, repl: string, o: FindOpts = {}, only?: Set<string>): Workflow {
  if (!query) return wf;
  const re = pattern(query, o);
  return {
    ...wf,
    nodes: wf.nodes.map((n) =>
      only && !only.has(n.id)
        ? n
        : {
            ...n,
            ...(n.label ? { label: n.label.replace(re, () => repl) } : {}),
            config: replaceDeep(n.config, re, repl) as Record<string, unknown>,
          },
    ),
  };
}
