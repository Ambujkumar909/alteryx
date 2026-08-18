import { useRef, useState } from 'react';
import { Icon } from '../shared/ui/Icon';
import { useStore } from '../shared/store';
import { uploadDataset, type YxmdImport } from '../shared/api';
import type { Workflow } from '../shared/types';

/**
 * Post-import binding panel.
 *
 * An imported .yxmd still points at the paths it used on the Designer machine
 * (`C:\Users\…\OneDrive\…`), which this app cannot read. Rather than leave the
 * user to hunt down each Input node on the canvas, every unresolved source is
 * listed here with its original file name and its own Browse button — pick the
 * file, it uploads, and the node is bound. The workflow only loads once the user
 * chooses to, so a half-bound import never silently replaces the canvas.
 */
export function ImportAlteryx({ result, onClose }: { result: YxmdImport; onClose: () => void }) {
  const loadWorkflow = useStore((s) => s.loadWorkflow);
  const registerBackendDataset = useStore((s) => s.registerBackendDataset);
  const [bound, setBound] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pickFor = useRef<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const browse = (nodeId: string) => {
    pickFor.current = nodeId;
    fileRef.current?.click();
  };

  const onFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    const nodeId = pickFor.current;
    e.target.value = '';
    if (!file || !nodeId) return;
    setBusy(nodeId);
    setError(null);
    try {
      const info = await uploadDataset(file);
      registerBackendDataset(info.id, info.name, info.rows, info.columns.length);
      setBound((b) => ({ ...b, [nodeId]: info.id }));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not read that file.');
    } finally {
      setBusy(null);
    }
  };

  const open = () => {
    const wf: Workflow = {
      name: result.name,
      nodes: result.nodes.map((n) =>
        bound[n.id] ? { ...n, config: { ...n.config, source: bound[n.id] } } : n,
      ),
      edges: result.edges,
    } as unknown as Workflow;
    loadWorkflow(wf);
    onClose();
  };

  const inputs = result.unresolvedInputs;
  const doneCount = inputs.filter((u) => bound[u.nodeId]).length;

  return (
    <div className="v-modal-back" onClick={onClose}>
      <div className="v-modal" onClick={(e) => e.stopPropagation()}>
        <header className="v-modal-hd">
          <Icon name="FileInput" size={16} />
          <div>
            <h2>{result.name}</h2>
            <p>
              {result.nodes.length} tools · {result.edges.length} connections
              {result.placeholders.length > 0 && ` · ${result.placeholders.length} not translated`}
            </p>
          </div>
          <button className="v-icon-btn" onClick={onClose} aria-label="Close">
            <Icon name="X" size={16} />
          </button>
        </header>

        <div className="v-modal-body">
          {inputs.length > 0 && (
            <section>
              <h3>
                Data sources <span className="v-count">{doneCount}/{inputs.length} bound</span>
              </h3>
              <p className="v-hint">
                These tools read files from the machine the workflow was built on. Pick the
                matching file for each — the rest of the workflow is already wired.
              </p>
              <ul className="v-bindlist">
                {inputs.map((u) => {
                  const base = u.path.split(/[\\/]/).pop() || u.path;
                  return (
                    <li key={u.nodeId}>
                      <div className="v-bindname">
                        <strong>{base || '(folder)'}</strong>
                        {u.sheet && <em> · sheet {u.sheet}</em>}
                        <span className="v-bindpath">{u.path}</span>
                      </div>
                      {bound[u.nodeId] ? (
                        <span className="v-bound">
                          <Icon name="Check" size={13} /> bound
                        </span>
                      ) : (
                        <button
                          className="v-btn"
                          disabled={busy === u.nodeId}
                          onClick={() => browse(u.nodeId)}
                        >
                          <Icon name="FolderOpen" size={13} />
                          {busy === u.nodeId ? 'Loading…' : 'Browse…'}
                        </button>
                      )}
                    </li>
                  );
                })}
              </ul>
            </section>
          )}

          {result.issues.length > 0 && (
            <section>
              <h3>What did not come across</h3>
              <ul className="v-issues">
                {result.issues.map((m, i) => (
                  <li key={i}>{m}</li>
                ))}
              </ul>
            </section>
          )}

          {error && <div className="v-err">{error}</div>}
        </div>

        <footer className="v-modal-ft">
          <button className="v-btn" onClick={onClose}>
            Cancel
          </button>
          <button className="v-btn v-btn-primary" onClick={open}>
            <Icon name="Check" size={14} />
            {doneCount < inputs.length ? 'Open anyway' : 'Open workflow'}
          </button>
        </footer>

        <input
          ref={fileRef}
          type="file"
          accept=".csv,.tsv,.txt,.tab,.psv,.json,.ndjson,.xlsx,.xls,.xlsb,.xlsm,.ods,.parquet"
          style={{ display: 'none' }}
          onChange={onFile}
        />
      </div>
    </div>
  );
}
