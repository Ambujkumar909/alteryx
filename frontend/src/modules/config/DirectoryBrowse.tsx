import { useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { uploadDataset } from '../../shared/api';

/**
 * Browser-based Directory input: the user picks a folder ON THEIR MACHINE via the
 * browser folder picker (webkitdirectory). We enumerate the files client-side and
 * build a listing dataset (one row per file) — no server-side filesystem access,
 * so it works from any hosted web app without Docker path issues.
 */
export function DirectoryBrowse({ nodeId }: { nodeId: string }) {
  const updateConfig = useStore((s) => s.updateConfig);
  const registerBackendDataset = useStore((s) => s.registerBackendDataset);
  const backendReady = useStore((s) => s.backendReady);
  const inputRef = useRef<HTMLInputElement | null>(null);
  const [pattern, setPattern] = useState('*');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<{ name: string; rows: number } | null>(null);

  const onPick = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = '';
    if (!files.length) return;
    setBusy(true);
    setError(null);
    try {
      const glob = pattern.trim();
      const re = glob && glob !== '*' ? globToRegex(glob) : null;
      const rows = files
        .filter((file) => !re || re.test(file.name))
        .map((file) => {
          const rel = (file as File & { webkitRelativePath?: string }).webkitRelativePath || file.name;
          const dir = rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/')) : '';
          const ext = file.name.includes('.') ? file.name.slice(file.name.lastIndexOf('.') + 1) : '';
          return {
            FullPath: rel,
            Directory: dir,
            FileName: file.name,
            Extension: ext,
            Size: file.size,
            LastWriteTime: new Date(file.lastModified).toISOString(),
          };
        });
      if (!rows.length) throw new Error('No files matched the pattern.');
      const root = ((files[0] as File & { webkitRelativePath?: string }).webkitRelativePath || 'directory').split('/')[0];
      const csvFile = new File([toCSV(rows)], `${root}-listing.csv`, { type: 'text/csv' });
      if (!backendReady) throw new Error('The engine must be running to load a directory listing.');
      const info = await uploadDataset(csvFile);
      registerBackendDataset(info.id, info.name, info.rows, info.columns.length);
      updateConfig(nodeId, { source: info.id });
      setLoaded({ name: `${root} (${rows.length} files)`, rows: info.rows });
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not read that folder.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="v-src">
      <input
        ref={(el) => {
          inputRef.current = el;
          if (el) {
            el.setAttribute('webkitdirectory', '');
            el.setAttribute('directory', '');
          }
        }}
        type="file"
        multiple
        style={{ display: 'none' }}
        onChange={onPick}
      />
      <div className="v-field">
        <span className="v-field-label">File name filter (glob)</span>
        <input className="v-input" value={pattern} placeholder="*  or  *.csv" onChange={(e) => setPattern(e.target.value)} />
      </div>
      <button className="v-src-drop" onClick={() => inputRef.current?.click()} disabled={busy}>
        {busy ? (
          <>
            <Icon name="LoaderCircle" size={18} className="v-src-spin" /> <span>Reading folder…</span>
          </>
        ) : (
          <>
            <Icon name="FolderTree" size={18} />
            <span>
              <b>Browse a folder</b> — lists files on your machine as rows
            </span>
          </>
        )}
      </button>
      {loaded && (
        <div className="v-src-ok">
          <Icon name="CircleCheck" size={12} /> Loaded {loaded.name}
        </div>
      )}
      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}
      <span className="v-field-help">Reads the folder in your browser — no upload of contents, just the file listing.</span>
    </div>
  );
}

function globToRegex(glob: string): RegExp {
  const esc = glob.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*').replace(/\?/g, '.');
  return new RegExp(`^${esc}$`, 'i');
}

function toCSV(rows: Record<string, string | number>[]): string {
  if (!rows.length) return '';
  const cols = Object.keys(rows[0]!);
  const cell = (v: string | number) => {
    const s = String(v ?? '');
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  return [cols.join(','), ...rows.map((r) => cols.map((c) => cell(r[c]!)).join(','))].join('\n');
}
