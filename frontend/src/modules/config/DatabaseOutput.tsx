import { useEffect, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { listConnections, writeToConnection, type ConnInfo } from '../../shared/api';

const MODES = [
  { value: 'append', label: 'Append to existing' },
  { value: 'overwrite', label: 'Overwrite table (drop & recreate)' },
  { value: 'create', label: 'Create new (error if exists)' },
];

export function DatabaseOutput({ nodeId }: { nodeId: string }) {
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const workflow = useStore((s) => s.workflow);
  const updateConfig = useStore((s) => s.updateConfig);
  const backendReady = useStore((s) => s.backendReady);
  const [conns, setConns] = useState<ConnInfo[]>([]);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<{ ok: boolean; text: string } | null>(null);

  useEffect(() => {
    if (backendReady) listConnections().then(setConns).catch(() => setConns([]));
  }, [backendReady]);

  if (!node) return null;
  const cfg = node.config;
  const connId = String(cfg.connectionId ?? '');
  const table = String(cfg.table ?? '');
  const mode = String(cfg.mode ?? 'append');

  const write = async () => {
    if (!connId || !table) {
      setMsg({ ok: false, text: 'Pick a connection and enter a table name.' });
      return;
    }
    setBusy(true);
    setMsg(null);
    try {
      const res = await writeToConnection(connId, { workflow, nodeId, table, mode });
      setMsg({ ok: true, text: `Wrote ${res.rows.toLocaleString()} rows to ${res.table}.` });
    } catch (e) {
      setMsg({ ok: false, text: e instanceof Error ? e.message : 'Write failed' });
    } finally {
      setBusy(false);
    }
  };

  if (!backendReady) return <p className="v-config-hint">Database write needs the engine running.</p>;

  return (
    <div className="v-field" style={{ gap: 10 }}>
      <div className="v-field">
        <span className="v-field-label">Connection</span>
        <div className="v-select-wrap">
          <select className="v-input v-select" value={connId} onChange={(e) => updateConfig(nodeId, { connectionId: e.target.value })}>
            <option value="">Choose a database connection…</option>
            {conns.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name} ({c.type})
              </option>
            ))}
          </select>
          <Icon name="ChevronDown" size={14} className="v-select-caret" />
        </div>
        {conns.length === 0 && <span className="v-field-help">No connections yet — add one via a Database Input tool.</span>}
      </div>
      <div className="v-field">
        <span className="v-field-label">Target table</span>
        <input className="v-input" value={table} placeholder="schema.table or table" onChange={(e) => updateConfig(nodeId, { table: e.target.value })} />
      </div>
      <div className="v-field">
        <span className="v-field-label">Write mode</span>
        <div className="v-select-wrap">
          <select className="v-input v-select" value={mode} onChange={(e) => updateConfig(nodeId, { mode: e.target.value })}>
            {MODES.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
          <Icon name="ChevronDown" size={14} className="v-select-caret" />
        </div>
      </div>
      <button className="v-btn" style={{ justifyContent: 'center' }} onClick={write} disabled={busy}>
        {busy ? <Icon name="LoaderCircle" size={14} className="spin" /> : <Icon name="DatabaseZap" size={14} />} Write to database
      </button>
      {msg && (
        <div className={msg.ok ? 'v-login-warn' : 'v-src-err'} style={msg.ok ? { color: 'var(--v-ok)', background: 'var(--v-ok-dim)' } : undefined}>
          <Icon name={msg.ok ? 'CircleCheck' : 'CircleAlert'} size={13} /> {msg.text}
        </div>
      )}
    </div>
  );
}
