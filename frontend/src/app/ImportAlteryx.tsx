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
  const [boundFiles, setBoundFiles] = useState<Record<string, { ids: string[]; names: Record<string, string> }>>({});
  const [boundLogo, setBoundLogo] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pickFor = useRef<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const browse = (nodeId: string) => {
    pickFor.current = nodeId;
    if (fileRef.current) {
      // set before click — a ref change alone would not re-render the accept attr
      fileRef.current.accept = isImage(nodeId)
        ? '.jpg,.jpeg,.png,.gif,.webp,.bmp'
        : '.csv,.tsv,.txt,.tab,.psv,.json,.ndjson,.xlsx,.xls,.xlsb,.xlsm,.ods,.parquet';
      fileRef.current.multiple = isFiles(nodeId);
    }
    fileRef.current?.click();
  };

  const isImage = (nodeId: string) =>
    result.unresolvedInputs.find((u) => u.nodeId === nodeId)?.kind === 'image';
  // A macro that read a folder becomes a Dynamic Input: it binds to MANY files.
  const isFiles = (nodeId: string) =>
    result.unresolvedInputs.find((u) => u.nodeId === nodeId)?.kind === 'files';

  const onFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? []);
    const file = picked[0];
    const nodeId = pickFor.current;
    e.target.value = '';
    if (!file || !nodeId) return;
    setBusy(nodeId);
    setError(null);
    try {
      if (isFiles(nodeId)) {
        // every file becomes a dataset; the tool reads them as one stream
        const ids: string[] = [];
        const names: Record<string, string> = {};
        for (const f of picked) {
          const info = await uploadDataset(f);
          registerBackendDataset(info.id, info.name, info.rows, info.columns.length);
          ids.push(info.id);
          names[info.id] = f.name;
        }
        setBoundFiles((b) => ({ ...b, [nodeId]: { ids, names } }));
        setBusy(null);
        return;
      }
      if (isImage(nodeId)) {
        // A header logo is an IMAGE, not a dataset: it must reach the render
        // engine inline (a browser URL is unreachable from the PDF renderer),
        // so it binds as a data URI straight onto the node's logo config.
        const uri = await new Promise<string>((res, rej) => {
          const r = new FileReader();
          r.onload = () => res(String(r.result));
          r.onerror = () => rej(new Error('Could not read that image.'));
          r.readAsDataURL(file);
        });
        setBoundLogo((b) => ({ ...b, [nodeId]: uri }));
      } else {
        const info = await uploadDataset(file);
        registerBackendDataset(info.id, info.name, info.rows, info.columns.length);
        setBound((b) => ({ ...b, [nodeId]: info.id }));
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not read that file.');
    } finally {
      setBusy(null);
    }
  };

  // One-click bind for the logo Velocity already ships: the D'Decor mark
  // extracted from the reference reports (the same image the workflows use).
  const useBundledLogo = async (nodeId: string) => {
    setBusy(nodeId);
    setError(null);
    try {
      const blob = await fetch('/assets/ddecor-logo.png').then((r) => {
        if (!r.ok) throw new Error('Bundled logo not found.');
        return r.blob();
      });
      const uri = await new Promise<string>((res, rej) => {
        const r = new FileReader();
        r.onload = () => res(String(r.result));
        r.onerror = () => rej(new Error('Could not read the bundled logo.'));
        r.readAsDataURL(blob);
      });
      setBoundLogo((b) => ({ ...b, [nodeId]: uri }));
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not load the bundled logo.');
    } finally {
      setBusy(null);
    }
  };

  const open = () => {
    const wf: Workflow = {
      name: result.name,
      nodes: result.nodes.map((n) => {
        let cfg = n.config;
        if (bound[n.id]) cfg = { ...cfg, source: bound[n.id] };
        if (boundLogo[n.id]) cfg = { ...cfg, logo: boundLogo[n.id] };
        const bf = boundFiles[n.id];
        if (bf) cfg = { ...cfg, sources: bf.ids, names: bf.names };
        return cfg === n.config ? n : { ...n, config: cfg };
      }),
      edges: result.edges,
      settings: result.settings,
    } as unknown as Workflow;
    loadWorkflow(wf);
    onClose();
  };

  const inputs = result.unresolvedInputs;
  const doneCount = inputs.filter((u) => bound[u.nodeId] || boundLogo[u.nodeId] || boundFiles[u.nodeId]).length;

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
                        <strong>{isFiles(u.nodeId) ? 'Folder this macro read' : base || '(folder)'}</strong>
                        {u.sheet && <em> · sheet {u.sheet}</em>}
                        <span className="v-bindpath">{u.path}</span>
                      </div>
                      {bound[u.nodeId] || boundLogo[u.nodeId] || boundFiles[u.nodeId] ? (
                        <span className="v-bound">
                          <Icon name="Check" size={13} />{' '}
                          {boundFiles[u.nodeId] ? `${boundFiles[u.nodeId]!.ids.length} files` : 'bound'}
                        </span>
                      ) : (
                        <span className="v-bindbtns">
                          {u.kind === 'image' && (
                            <button
                              className="v-btn"
                              disabled={busy === u.nodeId}
                              onClick={() => useBundledLogo(u.nodeId)}
                              title="Bind the D'Decor mark Velocity ships (the logo the reference reports use)"
                            >
                              <Icon name="Sparkles" size={13} />
                              Use report logo
                            </button>
                          )}
                          <button
                            className="v-btn"
                            disabled={busy === u.nodeId}
                            onClick={() => browse(u.nodeId)}
                          >
                            <Icon name="FolderOpen" size={13} />
                            {busy === u.nodeId ? 'Loading…' : isFiles(u.nodeId) ? 'Browse files…' : 'Browse…'}
                          </button>
                        </span>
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
