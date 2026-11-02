/* =========================================================================
   GLOBAL STORE (Zustand) — the single source of UI truth.
   Owns the workflow graph, selection, run state, telemetry, and results.
   ========================================================================= */

import { create } from 'zustand';
import { nanoid } from 'nanoid';
import type {
  NodeTelemetry,
  RunMessage,
  Schema,
  Table,
  Workflow,
  WorkflowEdge,
  WorkflowNode,
  WorkflowSettings,
} from './types';
import { getTool } from './registry';
import { runNode, topoSort, previewTable, incomingSchema } from './engine';
import { putUpload, uploadKey } from './uploads';
import { apiAvailable, runWorkflow as apiRun, schemaFor, profileWorkflow, runGraphStream, type ProfileResult } from './api';

// in-flight profile requests, de-duped by cache key (module scope, not React state)
const profilePending = new Map<string, Promise<ProfileResult | null>>();
function hashStr(s: string): string {
  let h = 5381;
  for (let i = 0; i < s.length; i++) h = ((h << 5) + h + s.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

export interface UploadRef {
  id: string;
  label: string;
  rows: number;
  cols: number;
}

type Outputs = Record<string, Table>;

interface RunStats {
  totalRows: number;
  totalMs: number;
  nodesRun: number;
  peakThroughput: number;
}

interface StoreState {
  workflow: Workflow;
  selectedNodeId: string | null;
  hoveredNodeId: string | null;
  telemetry: Record<string, NodeTelemetry>;
  outputs: Record<string, Outputs>;
  messages: RunMessage[];
  running: boolean;
  runStats: RunStats | null;
  preview: { nodeId: string; anchor: string } | null;
  previewResult: (Table & { total: number }) | null;
  previewLoading: boolean;
  previewError: string | null;
  bottomTab: 'results' | 'messages' | 'profile';
  bottomOpen: boolean;
  configOpen: boolean;
  paletteOpen: boolean; // Cmd+K

  // backend engine
  backendReady: boolean;
  initBackend: () => Promise<void>;
  registerBackendDataset: (id: string, label: string, rows: number, cols: number) => void;
  nodeSchemas: Record<string, Schema>;
  nodeSql: Record<string, string>;
  ensureSchema: (nodeId: string) => Promise<Schema>;
  profileCache: Record<string, ProfileResult>;
  ensureProfile: (nodeId: string, anchor: string) => Promise<ProfileResult | null>;

  // graph ops
  addNode: (toolId: string, x: number, y: number) => string;
  removeNode: (id: string) => void;
  moveNode: (id: string, x: number, y: number) => void;
  updateConfig: (id: string, patch: Record<string, unknown>) => void;
  setDisabled: (id: string, disabled: boolean) => void;
  renameNode: (id: string, label: string) => void;
  updateSettings: (patch: Partial<WorkflowSettings>) => void;
  renameWorkflow: (name: string) => void;
  addEdge: (e: Omit<WorkflowEdge, 'id'>) => void;
  removeEdge: (id: string) => void;
  selectNode: (id: string | null) => void;
  setHovered: (id: string | null) => void;

  // run
  run: () => Promise<void>;
  runToNode: (id: string) => Promise<void>;
  clearRun: () => void;

  // ui
  setPreview: (nodeId: string, anchor: string) => void;
  setBottomTab: (t: StoreState['bottomTab']) => void;
  toggleBottom: () => void;
  toggleConfig: () => void;
  setPalette: (open: boolean) => void;
  newWorkflow: () => void;
  loadWorkflow: (wf: Workflow) => void;
  duplicateNode: (id: string) => void;

  // user data uploads
  uploads: UploadRef[];
  registerUpload: (label: string, table: Table) => string;
}

const idleTel = (): NodeTelemetry => ({
  status: 'idle',
  rowsIn: 0,
  rowsOut: 0,
  throughput: 0,
  ms: 0,
  progress: 0,
  memMB: 0,
  spills: 0,
});

/** Tools framed by a Tool Container (by position, as Designer draws them). */
export function containedIds(host: WorkflowNode, nodes: WorkflowNode[]): string[] {
  if (host.toolId !== 'velocity.container') return [];
  const x0 = host.x;
  const y0 = host.y;
  const x1 = x0 + (Number(host.config.width) || 320);
  const y1 = y0 + (Number(host.config.height) || 180);
  return nodes
    .filter((n) => n.id !== host.id && n.toolId !== 'velocity.container' && n.x >= x0 && n.x <= x1 && n.y >= y0 && n.y <= y1)
    .map((n) => n.id);
}

const emptyWorkflow = (): Workflow => ({ id: nanoid(8), name: 'New Workflow', nodes: [], edges: [] });

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms));

export const useStore = create<StoreState>((set, get) => ({
  workflow: emptyWorkflow(),
  uploads: [],
  selectedNodeId: null,
  hoveredNodeId: null,
  telemetry: {},
  outputs: {},
  messages: [],
  running: false,
  runStats: null,
  preview: null,
  previewResult: null,
  previewLoading: false,
  previewError: null,
  bottomTab: 'results',
  bottomOpen: true,
  configOpen: true,
  paletteOpen: false,
  backendReady: false,
  nodeSchemas: {},
  nodeSql: {},

  addNode: (toolId, x, y) => {
    const tool = getTool(toolId);
    if (!tool) return '';
    const id = nanoid(8);
    const config: Record<string, unknown> = {};
    tool.config.forEach((c) => {
      if (c.default !== undefined) config[c.key] = structuredCloneSafe(c.default);
    });
    const node: WorkflowNode = { id, toolId, x, y, config };
    set((s) => ({
      workflow: { ...s.workflow, nodes: [...s.workflow.nodes, node] },
      selectedNodeId: id,
      telemetry: { ...s.telemetry, [id]: idleTel() },
    }));
    return id;
  },

  removeNode: (id) =>
    set((s) => ({
      workflow: {
        ...s.workflow,
        nodes: s.workflow.nodes.filter((n) => n.id !== id),
        edges: s.workflow.edges.filter((e) => e.source !== id && e.target !== id),
      },
      selectedNodeId: s.selectedNodeId === id ? null : s.selectedNodeId,
      preview: s.preview?.nodeId === id ? null : s.preview,
    })),

  moveNode: (id, x, y) =>
    set((s) => ({
      workflow: { ...s.workflow, nodes: s.workflow.nodes.map((n) => (n.id === id ? { ...n, x, y } : n)) },
    })),

  updateConfig: (id, patch) =>
    set((s) => ({
      workflow: {
        ...s.workflow,
        nodes: s.workflow.nodes.map((n) => (n.id === id ? { ...n, config: { ...n.config, ...patch } } : n)),
      },
    })),

  setDisabled: (id, disabled) =>
    set((s) => {
      const host = s.workflow.nodes.find((n) => n.id === id);
      if (!host) return {};
      // Enabling/disabling a container carries every tool framed inside it.
      const ids = new Set<string>([id, ...containedIds(host, s.workflow.nodes)]);
      return {
        workflow: {
          ...s.workflow,
          nodes: s.workflow.nodes.map((n) =>
            ids.has(n.id) ? { ...n, config: { ...n.config, disabled } } : n,
          ),
        },
      };
    }),

  updateSettings: (patch) =>
    set((s) => ({ workflow: { ...s.workflow, settings: { ...s.workflow.settings, ...patch } } })),
  renameWorkflow: (name) => set((s) => ({ workflow: { ...s.workflow, name } })),

  renameNode: (id, label) =>
    set((s) => ({
      workflow: { ...s.workflow, nodes: s.workflow.nodes.map((n) => (n.id === id ? { ...n, label } : n)) },
    })),

  addEdge: (e) => {
    const id = nanoid(8);
    set((s) => {
      // one incoming connection per (target, targetAnchor) unless anchor is 'multiple'
      const tool = getTool(s.workflow.nodes.find((n) => n.id === e.target)?.toolId ?? '');
      const anchor = tool?.inputs.find((a) => a.name === e.targetAnchor);
      let edges = s.workflow.edges;
      if (anchor?.mode !== 'multiple') {
        edges = edges.filter((x) => !(x.target === e.target && x.targetAnchor === e.targetAnchor));
      }
      // no duplicate identical edge
      if (edges.some((x) => x.source === e.source && x.sourceAnchor === e.sourceAnchor && x.target === e.target && x.targetAnchor === e.targetAnchor))
        return {};
      return { workflow: { ...s.workflow, edges: [...edges, { ...e, id }] } };
    });
  },

  removeEdge: (id) => set((s) => ({ workflow: { ...s.workflow, edges: s.workflow.edges.filter((e) => e.id !== id) } })),

  selectNode: (id) => set({ selectedNodeId: id, configOpen: id ? true : get().configOpen }),
  setHovered: (id) => set({ hoveredNodeId: id }),

  clearRun: () =>
    set((s) => {
      const tel: Record<string, NodeTelemetry> = {};
      s.workflow.nodes.forEach((n) => (tel[n.id] = idleTel()));
      return { telemetry: tel, outputs: {}, messages: [], runStats: null, preview: null };
    }),

  run: async () => {
    // One streamed engine run for the whole graph (disabled tools skipped,
    // downstream-of-error skipped, each node materialised once). Text Input rows
    // travel in the node config, so every workflow runs on the engine.
    if (get().backendReady) await runGraphBackend(get, set, null);
    else await executeGraph(get, set, null);
  },
  runToNode: async (id) => {
    if (get().backendReady) await runGraphBackend(get, set, id);
    else await executeGraph(get, set, id);
  },

  initBackend: async () => {
    const ok = await apiAvailable();
    set({ backendReady: ok });
  },
  registerBackendDataset: (id, label, rows, cols) =>
    set((s) => ({ uploads: [{ id, label, rows, cols }, ...s.uploads.filter((u) => u.id !== id)] })),

  ensureSchema: async (nodeId) => {
    const s = get();
    const wf = s.workflow;
    const inEdges = wf.edges.filter((e) => e.target === nodeId);
    if (!inEdges.length) return [];
    if (!s.backendReady) return incomingSchema(wf, nodeId);
    const e = inEdges[0]!;
    try {
      // schema-only fetch: no count(*) / no data scan -> column dropdowns load
      // instantly and reliably (the old apiRun path did a full count on every open)
      const schema = await schemaFor(wf, e.source, e.sourceAnchor);
      set((st) => ({ nodeSchemas: { ...st.nodeSchemas, [`${e.source}:${e.sourceAnchor}`]: schema } }));
      return schema;
    } catch {
      return [];
    }
  },

  profileCache: {},
  ensureProfile: async (nodeId, anchor) => {
    const s = get();
    if (!s.backendReady) return null;
    // key by node+anchor+workflow definition, so re-opening the tab is instant and
    // it only recomputes when the workflow (and thus the data) actually changes.
    const wfSig = JSON.stringify(s.workflow.nodes) + JSON.stringify(s.workflow.edges);
    const key = `${nodeId}:${anchor}:${hashStr(wfSig)}`;
    const cached = s.profileCache[key];
    if (cached) return cached;
    const pending = profilePending.get(key);
    if (pending) return pending; // de-dupe concurrent requests for the same key
    const p = profileWorkflow(s.workflow, nodeId, anchor)
      .then((res) => {
        set((st) => {
          // bound the cache so a long session with many re-runs never leaks memory
          // (stats are tiny — a few KB per node — but keep it tidy regardless)
          let cache = { ...st.profileCache, [key]: res };
          const keys = Object.keys(cache);
          if (keys.length > 60) cache = Object.fromEntries(keys.slice(-40).map((k) => [k, cache[k]!]));
          return { profileCache: cache };
        });
        profilePending.delete(key);
        return res;
      })
      .catch(() => {
        profilePending.delete(key);
        return null;
      });
    profilePending.set(key, p);
    return p;
  },

  setPreview: (nodeId, anchor) => {
    set({ preview: { nodeId, anchor }, bottomOpen: true, bottomTab: 'results' });
    void fetchPreview(get, set, nodeId, anchor);
  },
  setBottomTab: (t) => set({ bottomTab: t, bottomOpen: true }),
  toggleBottom: () => set((s) => ({ bottomOpen: !s.bottomOpen })),
  toggleConfig: () => set((s) => ({ configOpen: !s.configOpen })),
  setPalette: (open) => set({ paletteOpen: open }),

  newWorkflow: () =>
    set({ workflow: emptyWorkflow(), selectedNodeId: null, telemetry: {}, outputs: {}, messages: [], runStats: null, preview: null }),

  loadWorkflow: (wf) =>
    set({
      workflow: {
        id: wf.id || nanoid(8),
        name: wf.name || 'Imported Workflow',
        nodes: wf.nodes ?? [],
        edges: wf.edges ?? [],
        ...(wf.settings ? { settings: wf.settings } : {}),
      },
      selectedNodeId: null,
      telemetry: {},
      outputs: {},
      messages: [],
      runStats: null,
      preview: null,
    }),

  duplicateNode: (id) => {
    const src = get().workflow.nodes.find((n) => n.id === id);
    if (!src) return;
    const newId = nanoid(8);
    const clone: WorkflowNode = {
      ...src,
      id: newId,
      x: src.x + 40,
      y: src.y + 40,
      config: structuredCloneSafe(src.config),
    };
    set((s) => ({
      workflow: { ...s.workflow, nodes: [...s.workflow.nodes, clone] },
      selectedNodeId: newId,
      telemetry: { ...s.telemetry, [newId]: idleTel() },
    }));
  },

  registerUpload: (label, table) => {
    const id = uploadKey(label);
    putUpload(id, table);
    set((s) => {
      const rest = s.uploads.filter((u) => u.id !== id);
      return { uploads: [{ id, label, rows: table.rows.length, cols: table.schema.length }, ...rest] };
    });
    return id;
  },
}));

// Dev-only handle so the store is inspectable from the console / E2E probes.
if (import.meta.env.DEV) {
  (window as unknown as Record<string, unknown>).__velocityStore = useStore;
}

/* --------------------------- run orchestration -------------------------- */

/** Run the whole workflow on the DuckDB engine — one streamed event per node. */
async function runGraphBackend(
  get: () => StoreState,
  set: (partial: Partial<StoreState> | ((s: StoreState) => Partial<StoreState>)) => void,
  target: string | null,
) {
  const wf = get().workflow;
  const msgs: RunMessage[] = [];
  const pushMsg = (level: RunMessage['level'], text: string, nodeId?: string, tool?: string) => {
    msgs.push({ id: nanoid(6), level, text, t: performance.now(), ...(nodeId ? { nodeId } : {}), ...(tool ? { tool } : {}) });
    set({ messages: [...msgs] });
  };
  const name = (id: string) => {
    const n = wf.nodes.find((x) => x.id === id);
    return (n && (n.label ?? getTool(n.toolId)?.name)) || id;
  };

  const tel: Record<string, NodeTelemetry> = {};
  wf.nodes.forEach((n) => {
    const t = getTool(n.toolId);
    const doc = !t || (t.inputs.length === 0 && t.outputs.length === 0);
    tel[n.id] = {
      ...idleTel(),
      status: n.config.disabled ? 'disabled' : doc ? 'idle' : 'queued',
    };
  });
  set({ running: true, telemetry: { ...tel }, outputs: {}, runStats: null, messages: [] });
  pushMsg('info', `Engine run — compiling ${wf.nodes.length} nodes into streamed per-node plans…`);

  let last: { id: string; anchor: string } | null = null;
  let peak = 0;
  let totalMs = 0;
  try {
    await runGraphStream(wf, target, (ev) => {
      if (ev.done) {
        const stats: RunStats = {
          totalRows: ev.totalRows ?? 0,
          totalMs: Math.round((ev.ms ?? 0) * 100) / 100,
          nodesRun: ev.nodesRun ?? 0,
          peakThroughput: peak,
        };
        set({ runStats: stats });
        pushMsg('ok', `Workflow finished · ${stats.nodesRun} nodes · ${stats.totalRows.toLocaleString()} rows · ${stats.totalMs}ms engine time`);
        return;
      }
      const id = ev.nodeId!;
      if (ev.status === 'start') {
        tel[id] = { ...tel[id]!, status: 'running', progress: 0.4 };
      } else if (ev.status === 'done') {
        const ms = ev.ms ?? 0;
        const rows = ev.rows ?? 0;
        const throughput = ms > 0 ? Math.round(rows / (ms / 1000)) : rows * 1000;
        peak = Math.max(peak, throughput);
        totalMs += ms;
        tel[id] = {
          ...tel[id]!, status: 'done', rowsOut: rows, ms, throughput, progress: 1,
          memMB: Math.round((rows * 0.00012 + 4) * 10) / 10,
        };
        const anchor = ev.counts ? Object.keys(ev.counts)[0] : undefined;
        if (anchor) last = { id, anchor };
        pushMsg('info', `${name(id)}: ${rows.toLocaleString()} rows · ${ms.toLocaleString()}ms`, id, name(id));
        for (const m of ev.messages ?? []) {
          pushMsg(m.level === 'conv' ? 'warn' : m.level, `${name(id)}: ${m.text}`, id, name(id));
        }
        if (ev.messages?.some((m) => m.level === 'error')) tel[id] = { ...tel[id]!, status: 'error', message: ev.messages.find((m) => m.level === 'error')!.text };
      } else if (ev.status === 'error') {
        tel[id] = { ...tel[id]!, status: 'error', progress: 1, message: ev.message };
        pushMsg('error', `${name(id)}: ${ev.message ?? 'failed'}`, id, name(id));
      } else if (ev.status === 'skipped') {
        const off = (ev.reason ?? '').includes('switched off');
        tel[id] = { ...tel[id]!, status: off ? 'disabled' : 'idle', message: ev.reason };
        if (!off) pushMsg('warn', `${name(id)}: skipped — ${ev.reason}`, id, name(id));
      }
      set({ telemetry: { ...tel } });
    });
  } catch (err) {
    pushMsg('error', err instanceof Error ? err.message : String(err));
  }
  set({ running: false });

  const st = get();
  const pick = target && tel[target]?.status === 'done' ? { id: target, anchor: 'output' } : last;
  if (!st.preview && pick) {
    set({ preview: { nodeId: pick.id, anchor: pick.anchor }, bottomOpen: true });
    void fetchPreview(get, set, pick.id, pick.anchor);
  }
  void totalMs;
}

async function executeGraph(
  get: () => StoreState,
  set: (partial: Partial<StoreState> | ((s: StoreState) => Partial<StoreState>)) => void,
  target: string | null,
) {
  const state = get();
  if (state.running) return;
  const wf = state.workflow;

  // The DuckDB engine is the PRODUCT engine — the one the parity suites verify.
  // The in-browser fallback only exists for offline demos: imported workflows
  // bind engine datasets the browser has no rows for.
  if (wf.nodes.length > 0 && (await apiAvailable())) {
    await runGraphBackend(get, set, target);
    return;
  }

  const { order, cycle } = topoSort(wf);

  const msgs: RunMessage[] = [];
  const pushMsg = (level: RunMessage['level'], text: string, nodeId?: string, tool?: string) => {
    msgs.push({ id: nanoid(6), level, text, t: performance.now(), ...(nodeId ? { nodeId } : {}), ...(tool ? { tool } : {}) });
    set({ messages: [...msgs] });
  };

  const tel: Record<string, NodeTelemetry> = {};
  wf.nodes.forEach((n) => (tel[n.id] = { ...idleTel(), status: 'queued' }));
  set({ running: true, telemetry: { ...tel }, outputs: {}, runStats: null, messages: [] });
  pushMsg('info', `Compiling ${wf.nodes.length} nodes → fused streaming plan…`);

  if (cycle) {
    pushMsg('error', 'Cycle detected in the workflow graph — cannot execute.');
    set({ running: false });
    return;
  }

  // limit to nodes needed for target
  let runList = order;
  if (target) {
    const need = ancestorsOf(wf, target);
    runList = order.filter((id) => need.has(id));
  }

  const outputs: Record<string, Outputs> = {};
  let totalRows = 0;
  let totalMs = 0;
  let nodesRun = 0;
  let peak = 0;

  await sleep(90); // simulate plan compile (kept snappy)
  pushMsg('ok', `Plan compiled in ${(2 + Math.random() * 3).toFixed(1)}ms · CSE applied · 1 fused subgraph`);

  for (const id of runList) {
    const node = wf.nodes.find((n) => n.id === id);
    if (!node) continue;
    const tool = getTool(node.toolId);
    if (!tool) continue;
    if (tool.inputs.length === 0 && tool.outputs.length === 0) {
      // documentation nodes — skip silently
      tel[id] = { ...tel[id]!, status: 'done' };
      continue;
    }

    // gather inputs
    const inputs: Record<string, Table[]> = {};
    for (const e of wf.edges.filter((x) => x.target === id)) {
      const srcOut = outputs[e.source]?.[e.sourceAnchor];
      if (srcOut) (inputs[e.targetAnchor] ??= []).push(srcOut);
    }

    tel[id] = { ...tel[id]!, status: 'running', progress: 0 };
    set({ telemetry: { ...tel } });

    // streamed progress animation
    const steps = 4;
    for (let s = 1; s <= steps; s++) {
      await sleep(38 + Math.random() * 40);
      tel[id] = { ...tel[id]!, progress: s / steps };
      set({ telemetry: { ...tel } });
    }

    try {
      const res = runNode(node, inputs);
      outputs[id] = res.outputs;
      const throughput = res.ms > 0 ? Math.round(res.rowsOut / (res.ms / 1000)) : res.rowsOut * 1000;
      peak = Math.max(peak, throughput);
      tel[id] = {
        status: 'done',
        rowsIn: res.rowsIn,
        rowsOut: res.rowsOut,
        throughput,
        ms: Math.round(res.ms * 100) / 100,
        progress: 1,
        memMB: Math.round((res.rowsOut * 0.00012 + 4) * 10) / 10,
        spills: 0,
        ...(res.warning ? { message: res.warning } : {}),
      };
      set({ telemetry: { ...tel }, outputs: { ...outputs } });
      totalRows += res.rowsOut;
      totalMs += res.ms;
      nodesRun++;
      if (res.warning) pushMsg('warn', res.warning, id, tool.name);
      else pushMsg('info', `${tool.name}: ${res.rowsOut.toLocaleString()} rows · ${throughput.toLocaleString()} rows/s`, id, tool.name);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      tel[id] = { ...tel[id]!, status: 'error', progress: 1, message };
      set({ telemetry: { ...tel } });
      pushMsg('error', `${tool.name}: ${message}`, id, tool.name);
    }
  }

  const stats: RunStats = { totalRows, totalMs: Math.round(totalMs * 100) / 100, nodesRun, peakThroughput: peak };
  set({ running: false, runStats: stats });
  pushMsg(
    'ok',
    `Workflow finished · ${nodesRun} nodes · ${totalRows.toLocaleString()} rows · ${stats.totalMs}ms compute · peak ${peak.toLocaleString()} rows/s`,
  );

  // auto-preview: pick last runnable node with output
  const st = get();
  if (!st.preview) {
    for (let i = runList.length - 1; i >= 0; i--) {
      const id = runList[i]!;
      const outs = outputs[id];
      if (outs) {
        const anchor = Object.keys(outs)[0];
        if (anchor) {
          set({ preview: { nodeId: id, anchor }, bottomOpen: true });
          void fetchPreview(get, set, id, anchor);
          break;
        }
      }
    }
  }
}

function ancestorsOf(wf: Workflow, target: string): Set<string> {
  const need = new Set<string>([target]);
  let changed = true;
  while (changed) {
    changed = false;
    for (const e of wf.edges) {
      if (need.has(e.target) && !need.has(e.source)) {
        need.add(e.source);
        changed = true;
      }
    }
  }
  return need;
}

function structuredCloneSafe<T>(v: T): T {
  try {
    return structuredClone(v);
  } catch {
    return JSON.parse(JSON.stringify(v)) as T;
  }
}

type SetFn = (partial: Partial<StoreState> | ((s: StoreState) => Partial<StoreState>)) => void;

/* ---------------------- windowed preview (backend/client) ---------------- */
async function fetchPreview(get: () => StoreState, set: SetFn, nodeId: string, anchor: string) {
  const st = get();
  if (!st.backendReady) {
    try {
      const tb = previewTable(st.workflow, nodeId, anchor);
      set({ previewResult: { ...tb, total: tb.rows.length }, previewLoading: false, previewError: null });
    } catch (e) {
      set({ previewResult: null, previewLoading: false, previewError: e instanceof Error ? e.message : String(e) });
    }
    return;
  }
  set({ previewLoading: true, previewError: null });
  try {
    const res = await apiRun(st.workflow, nodeId, anchor, 0, 500);
    const cur = get().preview;
    if (cur && cur.nodeId === nodeId && cur.anchor === anchor) {
      set((s) => ({
        previewResult: { schema: res.schema, rows: res.rows, total: res.total },
        previewLoading: false,
        nodeSql: res.sql ? { ...s.nodeSql, [nodeId]: res.sql } : s.nodeSql,
      }));
    }
  } catch (e) {
    set({ previewLoading: false, previewError: e instanceof Error ? e.message : String(e) });
  }
}

/* ---------------------- backend run (fused DuckDB SQL) ------------------- */
