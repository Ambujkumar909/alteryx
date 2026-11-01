import { useEffect, useRef, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { parseFile } from '../../shared/uploads';
import { uploadDataset, UPLOAD_CANCELLED, type UploadProgress } from '../../shared/api';
import { SOURCES } from '../../shared/datasets';
import { DatabaseConnect } from './DatabaseConnect';

interface Props {
  value: string;
  onChange: (v: string) => void;
}

const fmtMB = (mb: number) => (mb >= 100 ? Math.round(mb).toString() : mb.toFixed(1));

export function InputSourcePicker({ value, onChange }: Props) {
  const uploads = useStore((s) => s.uploads);
  const registerUpload = useStore((s) => s.registerUpload);
  const registerBackendDataset = useStore((s) => s.registerBackendDataset);
  const backendReady = useStore((s) => s.backendReady);
  const fileRef = useRef<HTMLInputElement>(null);
  const abortRef = useRef<AbortController | null>(null);
  const [busy, setBusy] = useState(false);
  const [prog, setProg] = useState<UploadProgress | null>(null);
  const [fileName, setFileName] = useState('');
  const [elapsed, setElapsed] = useState(0);
  const [error, setError] = useState<string | null>(null);

  // elapsed-seconds ticker for the server-side processing stage
  useEffect(() => {
    if (prog?.stage !== 'processing') {
      setElapsed(0);
      return;
    }
    const t0 = Date.now();
    const iv = setInterval(() => setElapsed(Math.floor((Date.now() - t0) / 1000)), 500);
    return () => clearInterval(iv);
  }, [prog?.stage]);

  const onFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = ''; // allow re-uploading same name
    if (!file) return;
    setBusy(true);
    setError(null);
    setFileName(file.name);
    try {
      if (backendReady) {
        // Server-side ingest → Parquet (handles 100M+ rows, any format).
        abortRef.current = new AbortController();
        setProg({ stage: 'uploading', pct: 0, sentMB: 0, totalMB: file.size / 1e6 });
        const info = await uploadDataset(file, setProg, abortRef.current.signal);
        registerBackendDataset(info.id, info.name, info.rows, info.columns.length);
        onChange(info.id);
      } else {
        const table = await parseFile(file);
        if (!table.schema.length) throw new Error('No columns detected in file.');
        const id = registerUpload(file.name, table);
        onChange(id);
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : 'Could not read that file.';
      if (msg !== UPLOAD_CANCELLED) setError(msg); // user cancel is not an error
    } finally {
      setBusy(false);
      setProg(null);
      abortRef.current = null;
    }
  };

  return (
    <div className="v-src">
      <input
        ref={fileRef}
        type="file"
        accept=".csv,.tsv,.txt,.tab,.psv,.json,.ndjson,.xlsx,.xls,.xlsb,.xlsm,.ods,.yxdb,.zip,.gz"
        style={{ display: 'none' }}
        onChange={onFile}
      />

      {prog ? (
        <div className="v-src-progress">
          <div className="v-src-prog-top">
            <Icon
              name={prog.stage === 'uploading' ? 'Upload' : 'LoaderCircle'}
              size={15}
              className={prog.stage === 'processing' ? 'v-src-spin' : undefined}
            />
            <span className="v-src-prog-lbl">
              {prog.stage === 'uploading' ? 'Uploading ' : 'Processing '}
              <b title={fileName}>{fileName}</b>
            </span>
            {prog.stage === 'uploading' && (
              <button
                className="v-src-cancel"
                onClick={() => abortRef.current?.abort()}
                title="Cancel this upload"
              >
                Cancel
              </button>
            )}
          </div>
          <div className={`v-src-bar ${prog.stage === 'processing' ? 'indet' : ''}`}>
            <div
              className="v-src-bar-fill"
              style={prog.stage === 'uploading' ? { width: `${prog.pct}%` } : undefined}
            />
          </div>
          <div className="v-src-prog-meta">
            {prog.stage === 'uploading'
              ? `${fmtMB(prog.sentMB)} / ${fmtMB(prog.totalMB)} MB · ${prog.pct}%`
              : `Upload done (${fmtMB(prog.totalMB)} MB) · parsing & converting to Parquet on the engine · ${elapsed}s`}
          </div>
        </div>
      ) : (
        <button className="v-src-drop" onClick={() => fileRef.current?.click()} disabled={busy}>
          {busy ? (
            <>
              <Icon name="LoaderCircle" size={18} className="v-src-spin" />
              <span>Reading file…</span>
            </>
          ) : (
            <>
              <Icon name="Upload" size={18} />
              <span>
                <b>Upload a file</b> — CSV, Excel, TSV, JSON, NDJSON
              </span>
            </>
          )}
        </button>
      )}
      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}

      {uploads.length > 0 && (
        <div className="v-src-group">
          <span className="v-src-grouplbl">Your uploads</span>
          {uploads.map((u) => (
            <SourceRow
              key={u.id}
              icon="FileSpreadsheet"
              label={u.label}
              meta={`${u.rows.toLocaleString()} rows · ${u.cols} cols`}
              active={value === u.id}
              onClick={() => onChange(u.id)}
            />
          ))}
        </div>
      )}

      {!backendReady && (
        <div className="v-src-group">
          <span className="v-src-grouplbl">Bundled datasets</span>
          {SOURCES.map((s) => (
            <SourceRow
              key={s.id}
              icon="Database"
              label={s.label}
              meta={`${s.rows} rows`}
              active={value === s.id}
              onClick={() => onChange(s.id)}
            />
          ))}
        </div>
      )}
      {backendReady && (
        <>
          <DatabaseConnect onImported={(id) => onChange(id)} />
          <div className="v-src-engine">
            <Icon name="Zap" size={11} /> DuckDB engine connected · handles 100M+ rows
          </div>
        </>
      )}
    </div>
  );
}

function SourceRow({
  icon,
  label,
  meta,
  active,
  onClick,
}: {
  icon: string;
  label: string;
  meta: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button className={`v-src-row ${active ? 'active' : ''}`} onClick={onClick}>
      <Icon name={icon} size={15} className="v-src-row-ico" />
      <span className="v-src-row-lbl" title={label}>
        {label}
      </span>
      <span className="v-src-row-meta">{meta}</span>
      {active && <Icon name="Check" size={14} className="v-src-row-tick" />}
    </button>
  );
}
