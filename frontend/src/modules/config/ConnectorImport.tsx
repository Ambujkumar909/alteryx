import { useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { importS3, importRest, importDelta, importDirectory, type DatasetInfo } from '../../shared/api';

type Kind = 's3' | 'rest' | 'delta' | 'directory';

export function ConnectorImport({ nodeId, kind }: { nodeId: string; kind: Kind }) {
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const updateConfig = useStore((s) => s.updateConfig);
  const backendReady = useStore((s) => s.backendReady);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [loaded, setLoaded] = useState<DatasetInfo | null>(null);

  // form state seeded from node config
  const cfg = node?.config ?? {};
  const [f, setF] = useState<Record<string, string>>({
    // s3
    endpoint: String(cfg.endpoint ?? 's3.amazonaws.com'),
    region: String(cfg.region ?? 'us-east-1'),
    accessKey: String(cfg.accessKey ?? ''),
    secretKey: '',
    bucket: String(cfg.bucket ?? ''),
    key: String(cfg.key ?? ''),
    useSSL: String(cfg.useSSL ?? 'true'),
    // rest
    url: String(cfg.url ?? ''),
    method: String(cfg.method ?? 'GET'),
    jsonPath: String(cfg.jsonPath ?? ''),
    // delta / directory
    path: String(cfg.path ?? (kind === 'directory' ? '/data' : '')),
    pattern: String(cfg.pattern ?? '*'),
  });
  const set = (k: string, v: string) => setF((p) => ({ ...p, [k]: v }));

  if (!backendReady) return <p className="v-config-hint">This connector needs the engine running.</p>;

  const doImport = async () => {
    setBusy(true);
    setError(null);
    try {
      let ds: DatasetInfo;
      if (kind === 's3') {
        ds = await importS3({ endpoint: f.endpoint, region: f.region, accessKey: f.accessKey, secretKey: f.secretKey, bucket: f.bucket, key: f.key, useSSL: f.useSSL === 'true' });
      } else if (kind === 'rest') {
        ds = await importRest({ url: f.url, method: f.method, jsonPath: f.jsonPath });
      } else if (kind === 'delta') {
        ds = await importDelta({ path: f.path, accessKey: f.accessKey, secretKey: f.secretKey, endpoint: f.endpoint, region: f.region });
      } else {
        ds = await importDirectory({ path: f.path, pattern: f.pattern, recursive: false });
      }
      setLoaded(ds);
      updateConfig(nodeId, { source: ds.id });
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Import failed');
    } finally {
      setBusy(false);
    }
  };

  const inp = (k: string, ph: string, type = 'text') => (
    <input className="v-input sm" type={type} placeholder={ph} value={f[k] ?? ''} onChange={(e) => set(k, e.target.value)} />
  );

  return (
    <div className="v-db-form">
      {kind === 's3' && (
        <>
          <div className="v-db-grid">{inp('bucket', 'Bucket')}{inp('key', 'Object key (path/file.parquet)')}</div>
          <div className="v-db-grid">{inp('endpoint', 'Endpoint (minio:9000 or s3.amazonaws.com)')}{inp('region', 'Region')}</div>
          <div className="v-db-grid">{inp('accessKey', 'Access key')}{inp('secretKey', 'Secret key', 'password')}</div>
          <label className="v-login-remember" style={{ fontSize: 12 }}>
            <input type="checkbox" checked={f.useSSL === 'true'} onChange={(e) => set('useSSL', String(e.target.checked))} />
            <span className="v-login-check">{f.useSSL === 'true' && <Icon name="Check" size={11} />}</span> Use SSL (https)
          </label>
        </>
      )}
      {kind === 'rest' && (
        <>
          {inp('url', 'https://api.example.com/data.json')}
          <div className="v-db-grid">
            <div className="v-select-wrap">
              <select className="v-input sm v-select" value={f.method} onChange={(e) => set('method', e.target.value)}>
                {['GET', 'POST'].map((m) => <option key={m} value={m}>{m}</option>)}
              </select>
              <Icon name="ChevronDown" size={12} className="v-select-caret" />
            </div>
            {inp('jsonPath', 'JSON path to array (e.g. data.results)')}
          </div>
        </>
      )}
      {kind === 'delta' && (
        <>
          {inp('path', 'Delta table path (local or s3://…)')}
          <div className="v-db-grid">{inp('accessKey', 'S3 access key (if s3://)')}{inp('secretKey', 'S3 secret', 'password')}</div>
        </>
      )}
      {kind === 'directory' && (
        <div className="v-db-grid">{inp('path', 'Directory path')}{inp('pattern', 'Glob (*.csv)')}</div>
      )}

      <button className="v-btn sm" onClick={doImport} disabled={busy} style={{ justifyContent: 'center' }}>
        {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Download" size={13} />} Import
      </button>
      {loaded && (
        <div className="v-src-engine" style={{ color: 'var(--v-ok)' }}>
          <Icon name="CircleCheck" size={12} /> Loaded {loaded.rows.toLocaleString()} rows · {loaded.columns.length} cols
        </div>
      )}
      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}
    </div>
  );
}
