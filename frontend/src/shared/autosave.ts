/* AutoRecover + Templates (Designer: File > Open AutoRecovered Files, Templates).
   Kept in this browser's storage, like Designer keeps them on the user's machine.
   shortcut: per-browser; move to a server workflow store when scheduling lands. */
import { nanoid } from 'nanoid';
import { useStore } from './store';
import type { Workflow } from './types';

export interface Saved {
  key: string;
  name: string;
  savedAt: number;
  workflow: Workflow;
}

const AUTO = 'velocity.autorecover';
const TPL = 'velocity.templates';
const KEEP = 10;
const PAUSE_MS = 3000;

function load(k: string): Saved[] {
  try {
    return JSON.parse(localStorage.getItem(k) || '[]') as Saved[];
  } catch {
    return [];
  }
}
function store(k: string, v: Saved[]) {
  try {
    localStorage.setItem(k, JSON.stringify(v));
  } catch {
    /* storage full or blocked: AutoRecover is best-effort */
  }
}

let timer: ReturnType<typeof setTimeout> | undefined;
useStore.subscribe((s, prev) => {
  if (s.workflow === prev.workflow || s.workflow.nodes.length === 0) return;
  clearTimeout(timer);
  timer = setTimeout(() => {
    const wf = useStore.getState().workflow;
    // one entry per workflow id, newest first
    const rest = load(AUTO).filter((x) => x.workflow.id !== wf.id);
    store(AUTO, [{ key: wf.id, name: wf.name, savedAt: Date.now(), workflow: wf }, ...rest].slice(0, KEEP));
  }, PAUSE_MS);
});

export const autoRecovered = () => load(AUTO);

export const templates = () => load(TPL);

export function saveAsTemplate(name: string) {
  const wf = useStore.getState().workflow;
  store(TPL, [{ key: nanoid(8), name, savedAt: Date.now(), workflow: structuredClone(wf) }, ...templates()]);
}

export function deleteTemplate(key: string) {
  store(TPL, templates().filter((t) => t.key !== key));
}

/** Open a saved copy as a NEW workflow (a template must never be edited in place). */
export function openCopy(s: Saved, asNew: boolean) {
  const wf = structuredClone(s.workflow);
  useStore.getState().loadWorkflow(asNew ? { ...wf, id: nanoid(8), name: s.name } : wf);
}
