/* =========================================================================
   VELOCITY — core domain types (frontend mirror of the workflow contract)
   ========================================================================= */

export type DType =
  | 'string'
  | 'int'
  | 'float'
  | 'float32'   // Alteryx 'Float': 4-byte single, kept so sums round like Designer's
  | 'decimal'
  | 'bool'
  | 'date'
  | 'datetime';

export interface Field {
  name: string;
  type: DType;
}

export type Schema = Field[];

/** A single cell value. Decimal is carried as number here for preview;
 *  the real engine uses Decimal128 — the UI marks decimal columns distinctly. */
export type Cell = string | number | boolean | null;
export type Row = Record<string, Cell>;

export interface Table {
  schema: Schema;
  rows: Row[];
}

export const EMPTY_TABLE: Table = { schema: [], rows: [] };

/* --- Anchors: how tools connect --- */
export type AnchorMode = 'required' | 'optional' | 'multiple';
export interface Anchor {
  name: string; // "input" | "left" | "right" | "true" | "false" | "output" | "d" | "u" | ...
  label: string;
  mode: AnchorMode;
  side: 'in' | 'out';
  /** semantic accent for the port dot (defaults to category color) */
  tone?: 'default' | 'true' | 'false' | 'error' | 'left' | 'right';
}

/* --- Tool categories (mirror Alteryx ribbon, refined) --- */
export type CategoryId =
  | 'favorites'
  | 'inout'
  | 'prep'
  | 'join'
  | 'parse'
  | 'transform'
  | 'dataquality'
  | 'indb'
  | 'reporting'
  | 'documentation'
  | 'spatial'
  | 'interface'
  | 'investigation'
  | 'predictive'
  | 'abtesting'
  | 'timeseries'
  | 'ai'
  | 'developer';

export interface Category {
  id: CategoryId;
  label: string;
  colorVar: string; // css var name, e.g. --cat-inout
}

/* --- Config field descriptors: drive the auto-rendered config panel --- */
export type ConfigFieldType =
  | 'text'
  | 'number'
  | 'bool'
  | 'select'
  | 'multiselect'
  | 'column'          // pick one column from incoming schema
  | 'columns'         // pick many columns
  | 'expression'      // Velocity Expression Language (Monaco-lite)
  | 'textarea'
  | 'code'            // sql / python
  | 'aggList'         // summarize aggregation builder
  | 'joinKeys'        // join key mapper
  | 'source'          // Input Data source picker (upload + datasets)
  | 'selectGrid'      // Select tool: keep/rename/retype/reorder grid
  | 'formulaList'     // Formula tool: multiple expressions
  | 'sortList'        // Sort tool: multiple sort keys
  | 'image';          // picture picked from disk, stored inline as a data URL (report logo)

export interface ConfigField {
  key: string;
  label: string;
  type: ConfigFieldType;
  help?: string;
  placeholder?: string;
  default?: unknown;
  options?: { value: string; label: string }[];
  /** show this field only when predicate over current config is true */
  visibleWhen?: (cfg: Record<string, unknown>) => boolean;
  group?: string;
  min?: number;
  max?: number;
  step?: number;
}

export type Capability = 'SQL_PUSHDOWN' | 'STREAMING' | 'REQUIRES_MATERIALIZATION';

export interface ToolMeta {
  toolId: string;         // "velocity.filter"
  name: string;           // "Filter"
  category: CategoryId;
  icon: string;           // lucide icon name
  blurb: string;          // one-liner
  inputs: Anchor[];
  outputs: Anchor[];
  config: ConfigField[];
  capabilities: Capability[];
  favorite?: boolean;
  /** true when a real client-side transform is implemented for this tool */
  runnable?: boolean;
}

/* --- Workflow graph --- */
export type NodeStatus =
  | 'idle'
  | 'queued'
  | 'running'
  | 'done'
  | 'error'
  | 'disabled';

export interface WorkflowNode {
  id: string;
  toolId: string;
  x: number;
  y: number;
  config: Record<string, unknown>;
  label?: string;
}

export interface WorkflowEdge {
  id: string;
  source: string;
  sourceAnchor: string;
  target: string;
  targetAnchor: string;
  wireless?: boolean; // Designer: drawn as stubs until either end is selected
}

/* Designer's Workflow Configuration (Runtime, Constants, Meta Info). */
export interface WorkflowConstant {
  name: string; // "User.Region"
  value: string;
  numeric?: boolean;
}
export interface WorkflowSettings {
  recordLimit?: number;
  disableBrowse?: boolean;
  disableOutput?: boolean;
  cancelOnError?: boolean;
  constants?: WorkflowConstant[];
  meta?: { description?: string; author?: string; company?: string; copyright?: string };
}

export interface Workflow {
  id: string;
  name: string;
  nodes: WorkflowNode[];
  edges: WorkflowEdge[];
  settings?: WorkflowSettings;
}

/* --- Runtime telemetry per node --- */
export interface NodeTelemetry {
  status: NodeStatus;
  rowsIn: number;
  rowsOut: number;
  throughput: number; // rows/sec
  ms: number;
  progress: number;   // 0..1
  memMB: number;
  spills: number;
  message?: string;
}

export interface RunMessage {
  id: string;
  level: 'info' | 'warn' | 'error' | 'ok';
  nodeId?: string;
  tool?: string;
  text: string;
  t: number;
}
