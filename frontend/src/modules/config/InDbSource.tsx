import { useEffect, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import { useStore } from '../../shared/store';
import { listConnections, connectionTables, type ConnInfo } from '../../shared/api';

/**
 * In-DB Connect source picker: choose a saved connection + table. Unlike the
 * Input tool's importer this does NOT pull any data — it just points the in-DB
 * chain at a remote table; all downstream tools push SQL to the database.
 */
export function InDbSource({ nodeId, connOnly = false }: { nodeId: string; connOnly?: boolean }) {
  const node = useStore((s) => s.workflow.nodes.find((n) => n.id === nodeId));
  const updateConfig = useStore((s) => s.updateConfig);
  const [conns, setConns] = useState<ConnInfo[]>([]);
  const [tables, setTables] = useState<{ schema: string; table: string }[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const cfg = node?.config ?? {};
  const connId = String(cfg.connId ?? '');
  const picked = cfg.table ? `${cfg.schema ? cfg.schema + '.' : ''}${cfg.table}` : '';

  useEffect(() => {
    void listConnections().then(setConns).catch(() => setConns([]));
  }, []);

  useEffect(() => {
    if (!connId || connOnly) {
      setTables([]);
      return;
    }
    let cancelled = false;
    setBusy(true);
    setError(null);
    connectionTables(connId)
      .then((t) => {
        if (!cancelled) setTables(t);
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : 'Could not list tables');
      })
      .finally(() => {
        if (!cancelled) setBusy(false);
      });
    return () => {
      cancelled = true;
    };
  }, [connId]);

  return (
    <div className="v-db">
      <div className="v-src-group">
        <span className="v-src-grouplbl">Database connection</span>
        {conns.map((c) => (
          <button
            key={c.id}
            className={`v-src-row ${connId === c.id ? 'active' : ''}`}
            onClick={() => updateConfig(nodeId, { connId: c.id, schema: '', table: '' })}
          >
            <Icon name="Database" size={15} className="v-src-row-ico" />
            <span className="v-src-row-lbl">{c.name}</span>
            <span className="v-src-row-meta">{c.type}</span>
            {connId === c.id && <Icon name="Check" size={14} className="v-src-row-tick" />}
          </button>
        ))}
        {conns.length === 0 && <p className="v-config-hint">No saved connections — add one via Input Data → Connect a database.</p>}
      </div>

      {connId && !connOnly && (
        <div className="v-src-group">
          <span className="v-src-grouplbl">
            Table (stays in the database){picked && !busy ? ` · selected: ${picked}` : ''}
          </span>
          {busy && (
            <p className="v-config-hint">
              <Icon name="LoaderCircle" size={12} className="v-src-spin" /> Listing tables…
            </p>
          )}
          <div className="v-db-tables">
            {tables.map((t) => {
              const key = t.schema ? `${t.schema}.${t.table}` : t.table;
              const sel = picked === key;
              return (
                <button
                  key={key}
                  className={`v-src-row ${sel ? 'active' : ''}`}
                  onClick={() => updateConfig(nodeId, { connId, schema: t.schema, table: t.table })}
                >
                  <Icon name="Table2" size={14} className="v-src-row-ico" />
                  <span className="v-src-row-lbl">{key}</span>
                  {sel && <Icon name="Check" size={14} className="v-src-row-tick" />}
                </button>
              );
            })}
          </div>
        </div>
      )}

      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}
      <span className="v-field-help">Queries execute on the database (SQL pushdown) — no data is imported.</span>
    </div>
  );
}
