/* =========================================================================
   Backend engine client — talks to the DuckDB/Parquet API (FastAPI).
   Falls back gracefully: callers check `apiAvailable()` and use the in-browser
   engine when the backend isn't running.
   ========================================================================= */

import type { Schema, Table } from './types';
import { currentToken, refreshToken } from './net';

const BASE = (import.meta.env.VITE_API_URL as string | undefined) ?? 'http://localhost:8000';

export interface DatasetInfo {
  id: string;
  name: string;
  rows: number;
  columns: { name: string; type: string }[];
  kind?: string; // "excel" | "tabular" | ""
  sheets?: string[]; // workbook sheet names (Excel only)
  opts?: { sheet?: string | null; firstRowHeader?: boolean | null; startLine?: number | null };
}

export interface ReparseOpts {
  sheet?: string | null;
  firstRowHeader?: boolean | null;
  startLine?: number | null;
}

/** Re-read the original uploaded file with new read options (Excel sheet, header,
 *  start line) and refresh the dataset in place. Returns the updated dataset. */
export async function reparseDataset(id: string, opts: ReparseOpts): Promise<DatasetInfo> {
  const res = await fetch(`${BASE}/api/datasets/${id}/reparse`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(opts),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Re-parse failed (${res.status})`);
  return res.json();
}

export interface QueryResult {
  schema: Schema;
  rows: Table['rows'];
  total: number;
  sql?: string;
}

let available: boolean | null = null;

export async function apiAvailable(): Promise<boolean> {
  if (available !== null) return available;
  try {
    const res = await fetch(`${BASE}/health`, { signal: AbortSignal.timeout(1500) });
    available = res.ok;
  } catch {
    available = false;
  }
  return available;
}

/* ---- whole-workflow run: one streamed NDJSON event per node ------------- */

export interface GraphRunEvent {
  nodeId?: string;
  status?: 'start' | 'done' | 'error' | 'skipped';
  rows?: number;
  counts?: Record<string, number>;
  ms?: number;
  message?: string;
  /** Results-window messages a tool wrote (Message, Test, Expect Equal, Dynamic Replace). */
  messages?: { level: 'info' | 'warn' | 'conv' | 'error'; text: string }[];
  reason?: string;
  done?: boolean;
  nodesRun?: number;
  totalRows?: number;
}

/** Run the whole workflow on the engine; onEvent fires per streamed line. */
export async function runGraphStream(
  workflow: unknown,
  target: string | null,
  onEvent: (ev: GraphRunEvent) => void,
): Promise<void> {
  const res = await fetch(`${BASE}/api/run/graph`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, target }),
  });
  if (!res.ok || !res.body) {
    throw new Error((await res.text().catch(() => '')) || `Engine error ${res.status}`);
  }
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    let nl = buf.indexOf('\n');
    while (nl >= 0) {
      const line = buf.slice(0, nl).trim();
      buf = buf.slice(nl + 1);
      if (line) onEvent(JSON.parse(line) as GraphRunEvent);
      nl = buf.indexOf('\n');
    }
  }
  if (buf.trim()) onEvent(JSON.parse(buf) as GraphRunEvent);
}

export function apiBase(): string {
  return BASE;
}

export interface UploadProgress {
  /** 'uploading' = bytes in flight (pct is real); 'processing' = server is
   *  parsing + converting to Parquet (indeterminate, pct = -1). */
  stage: 'uploading' | 'processing';
  pct: number;
  sentMB: number;
  totalMB: number;
}

export const UPLOAD_CANCELLED = 'Upload cancelled.';

/** Upload with real progress events (fetch cannot report upload progress, so XHR).
 *  Optional AbortSignal cancels the transfer.
 *
 *  Access tokens are short-lived (15 min) and XHR does not go through the
 *  patched fetch, so this path does its own refresh-and-retry: without it a
 *  token that lapsed while the user was picking a file fails the upload
 *  outright, where every fetch-based call would have refreshed silently. */
export function uploadDataset(
  file: File,
  onProgress?: (p: UploadProgress) => void,
  signal?: AbortSignal,
): Promise<DatasetInfo> {
  const attempt = (token: string | null, mayRetry: boolean): Promise<DatasetInfo> =>
    new Promise<DatasetInfo>((resolve, reject) => {
      const xhr = new XMLHttpRequest();
      xhr.open('POST', `${BASE}/api/datasets`);
      xhr.responseType = 'json';
      // The fetch interceptor doesn't cover XHR — authenticate the upload
      // explicitly: send the session cookie and the in-memory bearer token.
      xhr.withCredentials = true;
      if (token) xhr.setRequestHeader('Authorization', `Bearer ${token}`);
      const totalMB = file.size / 1e6;
      if (signal) signal.addEventListener('abort', () => xhr.abort(), { once: true });
      xhr.upload.onprogress = (e) => {
        if (!e.lengthComputable) return;
        const pct = Math.min(99, Math.round((e.loaded / e.total) * 100));
        onProgress?.({ stage: 'uploading', pct, sentMB: e.loaded / 1e6, totalMB });
      };
      // all bytes are on the server -> ingest (parse + Parquet) is what remains
      xhr.upload.onload = () => onProgress?.({ stage: 'processing', pct: -1, sentMB: totalMB, totalMB });
      xhr.onload = () => {
        if (xhr.status >= 200 && xhr.status < 300) {
          resolve(xhr.response as DatasetInfo);
          return;
        }
        if (xhr.status === 401 && mayRetry) {
          refreshToken().then(
            (fresh) => {
              if (!fresh) {
                reject(new Error('Session expired — please sign in again.'));
                return;
              }
              attempt(fresh, false).then(resolve, reject);
            },
            () => reject(new Error('Session expired — please sign in again.')),
          );
          return;
        }
        const detail = (xhr.response as { detail?: string } | null)?.detail;
        reject(new Error(detail ?? `Upload failed (${xhr.status})`));
      };
      xhr.onerror = () => reject(new Error('Upload failed — is the engine running?'));
      xhr.onabort = () => reject(new Error(UPLOAD_CANCELLED));
      const form = new FormData();
      form.append('file', file);
      xhr.send(form);
    });

  return attempt(currentToken(), true);
}

export async function listDatasets(): Promise<DatasetInfo[]> {
  const res = await fetch(`${BASE}/api/datasets`);
  if (!res.ok) throw new Error(`List failed (${res.status})`);
  return res.json();
}

export async function previewDataset(id: string, offset = 0, limit = 200): Promise<QueryResult> {
  const res = await fetch(`${BASE}/api/datasets/${id}/preview?offset=${offset}&limit=${limit}`);
  if (!res.ok) throw new Error(`Preview failed (${res.status})`);
  return res.json();
}

/* ------------------------------ connections ----------------------------- */
export interface ConnInfo {
  id: string;
  name: string;
  type: string;
  host: string;
  database: string;
}
export interface ConnRequest {
  name: string;
  type: string;
  host: string;
  port?: number;
  database: string;
  user: string;
  password: string;
}

export async function listConnections(): Promise<ConnInfo[]> {
  const res = await fetch(`${BASE}/api/connections`);
  if (!res.ok) throw new Error(`List failed (${res.status})`);
  return res.json();
}
export async function testConnection(
  req: ConnRequest,
): Promise<{ ok: boolean; message: string; tables: { schema: string; table: string }[] }> {
  const res = await fetch(`${BASE}/api/connections/test`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Connection failed (${res.status})`);
  return res.json();
}

/** Import a table from an UNSAVED connection — credentials are passed each time,
 *  nothing is persisted to the connection list. */
export async function importEphemeral(
  req: ConnRequest & { schema_name?: string; table?: string; query?: string; limit?: number },
): Promise<DatasetInfo> {
  const res = await fetch(`${BASE}/api/connections/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Import failed (${res.status})`);
  return res.json();
}
export async function createConnection(req: ConnRequest): Promise<ConnInfo> {
  const res = await fetch(`${BASE}/api/connections`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(req),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Connect failed (${res.status})`);
  return res.json();
}
export async function deleteConnection(id: string): Promise<void> {
  await fetch(`${BASE}/api/connections/${id}`, { method: 'DELETE' });
}
export async function connectionTables(id: string): Promise<{ schema: string; table: string }[]> {
  const res = await fetch(`${BASE}/api/connections/${id}/tables`);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Tables failed (${res.status})`);
  return res.json();
}
export async function importFromConnection(
  id: string,
  body: { schema_name?: string; table?: string; query?: string; limit?: number },
): Promise<DatasetInfo> {
  const res = await fetch(`${BASE}/api/connections/${id}/import`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Import failed (${res.status})`);
  return res.json();
}

async function importPost(path: string, body: unknown): Promise<DatasetInfo> {
  const res = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Import failed (${res.status})`);
  return res.json();
}
async function exportPost(path: string, body: unknown): Promise<{ ok: boolean; rows: number; path: string }> {
  const res = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Write failed (${res.status})`);
  return res.json();
}
export const exportS3 = (b: Record<string, unknown>) => exportPost('/api/export/s3', b);
export const exportDelta = (b: Record<string, unknown>) => exportPost('/api/export/delta', b);

export const importS3 = (b: Record<string, unknown>) => importPost('/api/import/s3', b);
export const importRest = (b: Record<string, unknown>) => importPost('/api/import/rest', b);
export const importDelta = (b: Record<string, unknown>) => importPost('/api/import/delta', b);
export const importDirectory = (b: Record<string, unknown>) => importPost('/api/import/directory', b);

export async function writeToConnection(
  connectionId: string,
  body: { workflow: unknown; nodeId: string; table: string; mode: string },
): Promise<{ ok: boolean; rows: number; table: string }> {
  const res = await fetch(`${BASE}/api/connections/${connectionId}/write`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...body, connectionId, anchor: 'input' }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Write failed (${res.status})`);
  return res.json();
}

export interface ColProfile {
  name: string;
  type: string;
  count: number;
  nonNull: number;
  nulls: number;
  empties: number;
  distinct: number;
  min: number | null;
  max: number | null;
  mean: number | null;
  top: { value: string; count: number }[];
  hist: number[];
}
export interface ProfileResult {
  total: number;
  columns: ColProfile[];
}

/** Full-dataset per-column stats (real distinct/null/top/min-max over the whole
 *  result, not a preview sample). */
export async function profileWorkflow(workflow: unknown, nodeId: string, anchor = 'output'): Promise<ProfileResult> {
  const res = await fetch(`${BASE}/api/profile`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, anchor }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Profile failed (${res.status})`);
  return res.json();
}

/** In-DB Write: CREATE TABLE AS on the remote database (zero data movement). */
export async function indbWrite(
  workflow: unknown,
  nodeId: string,
  table: string,
  mode: string,
): Promise<{ ok: boolean; table: string; rows: number }> {
  const res = await fetch(`${BASE}/api/indb/write`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, table, mode }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Write failed (${res.status})`);
  return res.json();
}

/** Render the reporting chain into a self-contained HTML report. */
export interface RenderResult {
  html?: string;
  title: string;
  groupBy?: string;
  /** Total groups in a grouped render — `documents` may hold only the first (preview). */
  groupCount?: number;
  documents?: { group: string; name: string; html: string }[];
}

/** `limitDocs`: for a grouped report, build only the first N documents (preview
 *  wants one — composing all 700 dealer letters to show the first was the delay). */
export async function renderReport(
  workflow: unknown,
  nodeId: string,
  title: string,
  opts: { limitDocs?: number } = {},
): Promise<RenderResult> {
  const res = await fetch(`${BASE}/api/render`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, title, limitDocs: opts.limitDocs ?? 0 }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Render failed (${res.status})`);
  return res.json();
}

/** Output tool formats only the engine can write (.yxdb, real Parquet). */
export async function exportFile(workflow: unknown, nodeId: string, format: 'yxdb' | 'parquet', name: string): Promise<Blob> {
  const res = await fetch(`${BASE}/api/export/file`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, format, name }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Export failed (${res.status})`);
  return res.blob();
}

/** Binary render download: 'zip' (grouped HTML), or 'pdf' (single PDF; grouped -> zip of PDFs). */
export async function renderReportBinary(workflow: unknown, nodeId: string, title: string, format: 'zip' | 'pdf'): Promise<Blob> {
  const res = await fetch(`${BASE}/api/render`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, title, format }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Render failed (${res.status})`);
  return res.blob();
}

/** Render a Chart node to SVG (same server engine as reports). */
export async function chartSvg(workflow: unknown, nodeId: string): Promise<{ svg: string; points: number }> {
  const res = await fetch(`${BASE}/api/chart`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, title: '' }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Chart failed (${res.status})`);
  return res.json();
}

/** Email the rendered report via the Email tool's SMTP settings. */
export interface EmailResult {
  ok: boolean;
  dryRun?: boolean;
  emailDisabled?: boolean;
  wouldSend?: number;
  sent?: number;
  recipients?: { group: string; to: string; subject: string; attachment?: string }[];
  skipped?: { group: string; reason: string }[];
  errors?: { group: string; to: string; error: string }[];
  // 'attachment from a column' mode: per-record status for the preview
  attachMode?: 'column';
  bundle?: BundleInfo;
  counts?: { records: number; ready: number; missing: number; invalid: number };
  records?: { row: number; to: string; subject: string; attachment: string; status: 'ready' | 'missing' | 'invalid' }[];
  missing?: { row: number; to: string; attachment: string }[];
  bodyPreview?: string;
}

/** A letters bundle: a folder of ready-made files the Email tool attaches by name. */
export interface BundleInfo {
  id: string;
  name: string;
  files: number;
  bytes: number;
  sample?: string[];
}

export async function listBundles(): Promise<BundleInfo[]> {
  const res = await fetch(`${BASE}/api/bundles`);
  if (!res.ok) throw new Error(`Could not list letter folders (${res.status})`);
  return res.json();
}

export async function getBundle(id: string): Promise<BundleInfo> {
  const res = await fetch(`${BASE}/api/bundles/${encodeURIComponent(id)}`);
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Bundle not found (${res.status})`);
  return res.json();
}

/** Upload a folder of letters (or a .zip). Large folders go up in chunks of
 *  files, all landing in the same bundle; progress reports files done / total. */
export async function uploadBundle(
  files: File[],
  onProgress?: (done: number, total: number) => void,
  name?: string,
): Promise<BundleInfo> {
  const CHUNK_BYTES = 64 * 1024 * 1024;
  const CHUNK_FILES = 200;
  let bid = '';
  let info: BundleInfo | null = null;
  let done = 0;
  let i = 0;
  while (i < files.length) {
    const part: File[] = [];
    let bytes = 0;
    while (i < files.length && part.length < CHUNK_FILES && (part.length === 0 || bytes + files[i]!.size <= CHUNK_BYTES)) {
      bytes += files[i]!.size;
      part.push(files[i]!);
      i++;
    }
    const fd = new FormData();
    for (const f of part) fd.append('files', f, f.name);
    if (bid) fd.append('bid', bid);
    if (name) fd.append('name', name);
    const res = await fetch(`${BASE}/api/bundles`, { method: 'POST', body: fd });
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Upload failed (${res.status})`);
    info = (await res.json()) as BundleInfo;
    bid = info.id;
    done += part.length;
    onProgress?.(done, files.length);
  }
  if (!info) throw new Error('No files selected.');
  return info;
}

/** Build a letters bundle from this workflow's Render tool (one PDF per group). */
export async function bundleFromRender(workflow: unknown, nodeId: string, title: string, name?: string): Promise<BundleInfo> {
  const res = await fetch(`${BASE}/api/bundles/from-render`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, title, name: name ?? '' }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Render failed (${res.status})`);
  return res.json();
}

export async function emailReport(workflow: unknown, nodeId: string, dryRun = false): Promise<EmailResult> {
  const res = await fetch(`${BASE}/api/report/email`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, dryRun }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Email failed (${res.status})`);
  return res.json();
}

/** Fast column-schema fetch for pickers (no count / no data scan). */
export async function schemaFor(workflow: unknown, nodeId: string, anchor = 'output'): Promise<Schema> {
  const res = await fetch(`${BASE}/api/schema`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, anchor }),
  });
  if (!res.ok) return [];
  return (await res.json()).schema ?? [];
}

export async function runWorkflow(
  workflow: unknown,
  nodeId: string,
  anchor = 'output',
  offset = 0,
  limit = 200,
): Promise<QueryResult> {
  const res = await fetch(`${BASE}/api/run`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ workflow, nodeId, anchor, offset, limit }),
  });
  if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail ?? `Run failed (${res.status})`);
  return res.json();
}

/* ---------------------------- Alteryx import ---------------------------- */

export interface YxmdIssue {
  nodeId: string;
  originalTool: string;
}
export interface YxmdUnresolved {
  nodeId: string;
  path: string;
  sheet: string;
  kind?: 'image' | 'dataset' | 'files';   // 'files': a Dynamic Input reads a whole folder
}
export interface YxmdImport {
  name: string;
  nodes: { id: string; toolId: string; config: Record<string, unknown>; position?: { x: number; y: number } }[];
  edges: { source: string; target: string; sourceAnchor: string; targetAnchor: string }[];
  issues: string[];
  placeholders: YxmdIssue[];
  unresolvedInputs: YxmdUnresolved[];
  settings?: import('./types').WorkflowSettings;
}

/**
 * Import an Alteryx Designer workflow (.yxmd) and translate it to a Velocity graph.
 *
 * A .yxmd stores only a macro's NAME, never its body, so any .yxmc the workflow
 * calls has to be supplied alongside it to be inlined.
 */
export async function importYxmd(file: File, macroFiles: File[] = []): Promise<YxmdImport> {
  const fd = new FormData();
  fd.append('file', file);
  for (const m of macroFiles) fd.append('macros', m);
  const res = await fetch(`${BASE}/api/import/yxmd`, { method: 'POST', body: fd });
  if (!res.ok) {
    throw new Error((await res.json().catch(() => ({}))).detail ?? `Import failed (${res.status})`);
  }
  return res.json();
}
