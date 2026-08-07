import { useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { exportS3, exportDelta } from '../../shared/api';

export function ConnectorExport({ nodeId, kind }: { nodeId: string; kind: 's3' | 'delta' }) {
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const workflow = useStore((s) => s.workflow);
  const backendReady = useStore((s) => s.backendReady);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);
  const cfg = node?.config ?? {};
  const [f, setF] = useState<Record<string, string>>({
    endpoint: String(cfg.endpoint ?? 's3.amazonaws.com'),
    region: String(cfg.region ?? 'us-east-1'),
    accessKey: String(cfg.accessKey ?? ''),
    secretKey: '',
    bucket: String(cfg.bucket ?? ''),
    key: String(cfg.key ?? 'output.parquet'),
    format: String(cfg.format ?? 'parquet'),
    useSSL: String(cfg.useSSL ?? 'true'),
    path: String(cfg.path ?? ''),
    mode: String(cfg.mode ?? 'overwrite'),
  });
  const set = (k: string, v: string) => setF((p) => ({ ...p, [k]: v }));
  const inp = (k: string, ph: string, type = 'text') => (
    <input className="v-input sm" type={type} placeholder={ph} value={f[k] ?? ''} onChange={(e) => set(k, e.target.value)} />
  );

  if (!backendReady) return <p className="v-config-hint">This writer needs the engine running.</p>;

  const doWrite = async () => {
    setBusy(true);
    setMsg(null);
    try {
      const res =
        kind === 's3'
          ? await exportS3({ workflow, nodeId, endpoint: f.endpoint, region: f.region, accessKey: f.accessKey, secretKey: f.secretKey, bucket: f.bucket, key: f.key, format: f.format, useSSL: f.useSSL === 'true' })
          : await exportDelta({ workflow, nodeId, path: f.path, mode: f.mode, accessKey: f.accessKey, secretKey: f.secretKey, endpoint: f.endpoint, region: f.region });
      setMsg({ ok: true, text: `Wrote ${res.rows.toLocaleString()} rows to ${res.path}.` });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : 'Write failed' });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="v-db-form">
      {kind === 's3' ? (
        <>
          <div className="v-db-grid">{inp('bucket', 'Bucket')}{inp('key', 'Object key (out.parquet)')}</div>
          <div className="v-db-grid">{inp('endpoint', 'Endpoint (minio:9000 / s3.amazonaws.com)')}{inp('region', 'Region')}</div>
          <div className="v-db-grid">{inp('accessKey', 'Access key')}{inp('secretKey', 'Secret key', 'password')}</div>
          <div className="v-db-grid">
            <div className="v-select-wrap">
              <select className="v-input sm v-select" value={f.format} onChange={(e) => set('format', e.target.value)}>
                {['parquet', 'csv', 'json'].map((x) => <option key={x} value={x}>{x}</option>)}
              </select>
              <Icon name="ChevronDown" size={12} className="v-select-caret" />
            </div>
            <label className="v-login-remember" style={{ fontSize: 12 }}>
              <input type="checkbox" checked={f.useSSL === 'true'} onChange={(e) => set('useSSL', String(e.target.checked))} />
              <span className="v-login-check">{f.useSSL === 'true' && <Icon name="Check" size={11} />}</span> SSL
            </label>
          </div>
        </>
      ) : (
        <>
          {inp('path', 'Delta path (local or s3://…)')}
          <div className="v-db-grid">
            <div className="v-select-wrap">
              <select className="v-input sm v-select" value={f.mode} onChange={(e) => set('mode', e.target.value)}>
                <option value="overwrite">Overwrite</option>
                <option value="append">Append</option>
              </select>
              <Icon name="ChevronDown" size={12} className="v-select-caret" />
            </div>
            {inp('accessKey', 'S3 key (if s3://)')}
          </div>
          {(f.path ?? '').startsWith('s3://') && <div className="v-db-grid">{inp('secretKey', 'S3 secret', 'password')}{inp('endpoint', 'Endpoint')}</div>}
        </>
      )}
      <button className="v-btn sm" onClick={doWrite} disabled={busy} style={{ justifyContent: 'center' }}>
        {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Upload" size={13} />} Write
      </button>
      {msg && (
        <div className={msg.ok ? 'v-src-engine' : 'v-src-err'} style={msg.ok ? { color: 'var(--v-ok)' } : undefined}>
          <Icon name={msg.ok ? 'CircleCheck' : 'CircleAlert'} size={12} /> {msg.text}
        </div>
      )}
    </div>
  );
}
