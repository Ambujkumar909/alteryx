/* Undo / redo and the tool clipboard (Designer's Edit menu).

   The store replaces `workflow` immutably on every edit, so a history entry is
   just the previous object. Edits closer than BURST_MS apart (typing in a config
   field, a cut of several tools) collapse into one step. */
import { nanoid } from 'nanoid';
import { useStore } from './store';
import type { Workflow, WorkflowEdge, WorkflowNode } from './types';

const LIMIT = 32; // Designer keeps 32 undo steps
const BURST_MS = 400;

let past: Workflow[] = [];
let future: Workflow[] = [];
let restoring = false;
let lastAt = 0;

useStore.subscribe((s, prev) => {
  if (restoring || s.workflow === prev.workflow) return;
  if (s.workflow.id !== prev.workflow.id) {
    past = []; // a different workflow was opened
    future = [];
    return;
  }
  const now = Date.now();
  if (now - lastAt > BURST_MS) {
    past.push(prev.workflow);
    if (past.length > LIMIT) past.shift();
  }
  lastAt = now;
  future = [];
});

function restore(w: Workflow) {
  restoring = true;
  const sel = useStore.getState().selectedNodeId;
  useStore.setState({
    workflow: w,
    selectedNodeId: sel && w.nodes.some((n) => n.id === sel) ? sel : null,
  });
  restoring = false;
  lastAt = 0;
}

export function undo() {
  const w = past.pop();
  if (!w) return;
  future.push(useStore.getState().workflow);
  restore(w);
}

export function redo() {
  const w = future.pop();
  if (!w) return;
  past.push(useStore.getState().workflow);
  restore(w);
}

export const canUndo = () => past.length > 0;
export const canRedo = () => future.length > 0;

/* ------------------------------- clipboard ------------------------------- */

let clip: { nodes: WorkflowNode[]; edges: WorkflowEdge[] } | null = null;
let pasteCount = 0;

/** Copy the given tools plus the connections between them. */
export function copyNodes(ids: string[]) {
  const wf = useStore.getState().workflow;
  const set = new Set(ids);
  const nodes = wf.nodes.filter((n) => set.has(n.id));
  if (!nodes.length) return;
  clip = {
    nodes: structuredClone(nodes),
    edges: structuredClone(wf.edges.filter((e) => set.has(e.source) && set.has(e.target))),
  };
  pasteCount = 0;
}

export function cutNodes(ids: string[]) {
  copyNodes(ids);
  const { removeNode } = useStore.getState();
  ids.forEach((id) => removeNode(id));
}

/** Paste as new tools, offset like Designer so repeated pastes cascade. Returns new ids. */
export function paste(): string[] {
  if (!clip) return [];
  pasteCount += 1;
  const off = 30 * pasteCount;
  const map = new Map(clip.nodes.map((n) => [n.id, nanoid(8)]));
  const nodes = clip.nodes.map((n) => ({ ...structuredClone(n), id: map.get(n.id)!, x: n.x + off, y: n.y + off }));
  const edges = clip.edges.map((e) => ({
    ...e,
    id: nanoid(8),
    source: map.get(e.source)!,
    target: map.get(e.target)!,
  }));
  useStore.setState((s) => ({
    workflow: { ...s.workflow, nodes: [...s.workflow.nodes, ...nodes], edges: [...s.workflow.edges, ...edges] },
  }));
  return nodes.map((n) => n.id);
}

export const hasClipboard = () => clip !== null;
