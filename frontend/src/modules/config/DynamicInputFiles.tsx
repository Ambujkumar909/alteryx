import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { uploadDataset } from '../../shared/api';

/**
 * File list for the Dynamic Input tool.
 *
 * Alteryx reads a folder through a Dynamic Input, or through a batch macro fed by
 * a Directory tool. A .yxmd carries neither the folder nor the macro, so the files
 * are picked here once: each is uploaded and its dataset id kept on the node, and
 * the engine reads them as a single stream.
 */
export function DynamicInputFiles({ nodeId }: { nodeId: string }) {
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const updateConfig = useStore((s) => s.updateConfig);
  const registerBackendDataset = useStore((s) => s.registerBackendDataset);
  const uploads = useStore((s) => s.uploads);
  const filesRef = useRef<HTMLInputElement>(null);
  const folderRef = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const sources: string[] = Array.isArray(node?.config.sources) ? (node!.config.sources as string[]) : [];
  const names: Record<string, string> =
    (node?.config.names as Record<string, string> | undefined) ?? {};

  // A dataset deleted elsewhere must not linger as a silent, unreadable source.
  useEffect(() => {
    if (!sources.length || !uploads.length) return;
    const known = new Set(uploads.map((u) => u.id));
    const live = sources.filter((s) => known.has(s.replace('upload:', '')));
    if (live.length !== sources.length) updateConfig(nodeId, { sources: live });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [uploads.length]);

  const add = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (!picked.length) return;
    setError(null);
    const next = [...sources];
    const nextNames = { ...names };
    try {
      for (let i = 0; i < picked.length; i++) {
        const file = picked[i]!;
        setBusy(`Reading ${i + 1} / ${picked.length} — ${file.name}`);
        const info = await uploadDataset(file);
        registerBackendDataset(info.id, info.name, info.rows, info.columns.length);
        if (!next.includes(info.id)) next.push(info.id);
        nextNames[info.id] = file.name;
      }
      updateConfig(nodeId, { sources: next, names: nextNames });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not read those files.');
    } finally {
      setBusy(null);
    }
  };

  const remove = (id: string) => {
    const nextNames = { ...names };
    delete nextNames[id];
    updateConfig(nodeId, { sources: sources.filter((s) => s !== id), names: nextNames });
  };

  const rowsOf = (id: string) => uploads.find((u) => u.id === id)?.rows;
  const total = sources.reduce((n, id) => n + (rowsOf(id) ?? 0), 0);

  return (
    <div className="v-src">
      <div className="v-field-label">Files read as one stream</div>
      {sources.length === 0 && (
        <span className="v-field-help">
          Add the folder of files this tool should read — every one is unioned into a single input.
        </span>
      )}
      {sources.length > 0 && (
        <>
          <div className="v-dynlist">
            {sources.map((id, i) => (
              <div key={id} className="v-dynrow">
                <span className="v-dynno">{i + 1}</span>
                <span className="v-dynname" title={names[id] ?? id}>{names[id] ?? id}</span>
                <span className="v-dynrows">{rowsOf(id)?.toLocaleString() ?? '—'}</span>
                <button className="v-btn icon ghost" title="Remove this file" onClick={() => remove(id)}>
                  <Icon name="X" size={12} />
                </button>
              </div>
            ))}
          </div>
          <div className="v-dyntotal">
            {sources.length} file{sources.length === 1 ? '' : 's'} · {total.toLocaleString()} rows
          </div>
        </>
      )}
      <div className="v-db-btns">
        <button className="v-btn sm ghost" disabled={!!busy} onClick={() => filesRef.current?.click()}
          style={{ justifyContent: 'center' }}>
          <Icon name="FilePlus" size={13} /> Add files…
        </button>
        <button className="v-btn sm ghost" disabled={!!busy} onClick={() => folderRef.current?.click()}
          style={{ justifyContent: 'center' }}>
          <Icon name="FolderOpen" size={13} /> Add folder…
        </button>
      </div>
      {busy && (
        <div className="v-src-ok"><Icon name="LoaderCircle" size={12} className="spin" /> {busy}</div>
      )}
      {error && (
        <div className="v-src-err"><Icon name="CircleAlert" size={12} /> {error}</div>
      )}
      <input ref={filesRef} type="file" multiple style={{ display: 'none' }} onChange={add}
        accept=".csv,.tsv,.txt,.tab,.psv,.json,.ndjson,.xlsx,.xls,.xlsb,.xlsm,.ods,.parquet,.yxdb,.zip,.gz" />
      <input ref={folderRef} type="file" multiple style={{ display: 'none' }} onChange={add}
        {...({ webkitdirectory: '', directory: '' } as Record<string, string>)} />
    </div>
  );
}
