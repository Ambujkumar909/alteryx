import { useEffect, useState } from 'react';
import { Icon } from '../../shared/ui/Icon';
import {
  listConnections,
  createConnection,
  deleteConnection,
  testConnection,
  importEphemeral,
  connectionTables,
  importFromConnection,
  type ConnInfo,
} from '../../shared/api';

interface Props {
  onImported: (datasetId: string) => void;
}

const TYPES = [
  { value: 'postgres', label: 'PostgreSQL', port: 5432 },
  { value: 'mysql', label: 'MySQL', port: 3306 },
  { value: 'mssql', label: 'SQL Server', port: 1433 },
];

export function DatabaseConnect({ onImported }: Props) {
  const [conns, setConns] = useState<ConnInfo[]>([]);
  const [openForm, setOpenForm] = useState(false);
  const [active, setActive] = useState<string | null>(null);
  const [tables, setTables] = useState<{ schema: string; table: string }[]>([]);
  const [picked, setPicked] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [ok, setOk] = useState<string | null>(null);

  const [form, setForm] = useState({ name: '', type: 'postgres', host: 'localhost', port: 5432, database: '', user: 'postgres', password: '' });
  // creds of a connected-but-UNSAVED connection (Connect button). Never persisted.
  const [ephemeral, setEphemeral] = useState<typeof form | null>(null);

  const testOnly = async () => {
    setBusy(true);
    setError(null);
    setOk(null);
    setPicked(null);
    const creds = { ...form, name: form.name || `${form.type}@${form.host}` };
    try {
      const r = await testConnection(creds);
      setOk(r.message);
      setActive(null); // ephemeral: not a saved connection
      setEphemeral(creds);
      setTables(r.tables);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Connection failed');
      setEphemeral(null);
      setTables([]);
    } finally {
      setBusy(false);
    }
  };

  const refresh = () => listConnections().then(setConns).catch(() => setConns([]));
  useEffect(() => {
    void refresh();
  }, []);

  const save = async () => {
    setBusy(true);
    setError(null);
    setOk(null);
    try {
      const info = await createConnection({ ...form, name: form.name || `${form.type}@${form.host}` });
      setOpenForm(false);
      setForm((f) => ({ ...f, password: '' }));
      await refresh();
      void selectConn(info.id);
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Connection failed');
    } finally {
      setBusy(false);
    }
  };

  const selectConn = async (id: string) => {
    setActive(id);
    setEphemeral(null);
    setOk(null);
    setTables([]);
    setPicked(null);
    setError(null);
    setBusy(true);
    try {
      setTables(await connectionTables(id));
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not list tables');
    } finally {
      setBusy(false);
    }
  };

  const removeConn = async (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    setError(null);
    try {
      await deleteConnection(id);
      if (active === id) {
        setActive(null);
        setTables([]);
        setPicked(null);
      }
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not remove connection');
    }
  };

  const importTable = async (t: { schema: string; table: string }) => {
    if (!active && !ephemeral) return;
    const key = `${t.schema}.${t.table}`;
    setPicked(key);
    setBusy(true);
    setError(null);
    try {
      const ds = active
        ? await importFromConnection(active, { schema_name: t.schema, table: t.table })
        : await importEphemeral({ ...ephemeral!, schema_name: t.schema, table: t.table });
      onImported(ds.id);
    } catch (e) {
      setPicked(null);
      setError(e instanceof Error ? e.message : 'Import failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="v-db">
      <div className="v-src-group">
        <span className="v-src-grouplbl">Databases</span>
        {conns.map((c) => (
          <div
            key={c.id}
            className={`v-src-row v-conn-row ${active === c.id ? 'active' : ''}`}
            role="button"
            tabIndex={0}
            onClick={() => selectConn(c.id)}
            onKeyDown={(e) => (e.key === 'Enter' || e.key === ' ') && selectConn(c.id)}
          >
            <Icon name="Database" size={15} className="v-src-row-ico" />
            <span className="v-src-row-lbl">{c.name}</span>
            <span className="v-src-row-meta">{c.type}</span>
            <button
              className="v-conn-del"
              title={`Remove ${c.name}`}
              aria-label={`Remove ${c.name}`}
              onClick={(e) => removeConn(c.id, e)}
            >
              <Icon name="Trash2" size={13} />
            </button>
          </div>
        ))}
        <button className="v-btn sm" onClick={() => setOpenForm((o) => !o)}>
          <Icon name="Plus" size={13} /> Connect a database
        </button>
      </div>

      {openForm && (
        <div className="v-db-form">
          <div className="v-select-wrap">
            <select
              className="v-input sm v-select"
              value={form.type}
              onChange={(e) => {
                const t = TYPES.find((x) => x.value === e.target.value)!;
                setForm((f) => ({ ...f, type: t.value, port: t.port }));
              }}
            >
              {TYPES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
            <Icon name="ChevronDown" size={12} className="v-select-caret" />
          </div>
          <div className="v-db-grid">
            <input className="v-input sm" placeholder="Host" value={form.host} onChange={(e) => setForm({ ...form, host: e.target.value })} />
            <input className="v-input sm num" placeholder="Port" value={form.port} onChange={(e) => setForm({ ...form, port: Number(e.target.value) })} />
          </div>
          <input className="v-input sm" placeholder="Database" value={form.database} onChange={(e) => setForm({ ...form, database: e.target.value })} />
          <div className="v-db-grid">
            <input className="v-input sm" placeholder="User" value={form.user} onChange={(e) => setForm({ ...form, user: e.target.value })} />
            <input className="v-input sm" type="password" placeholder="Password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
          </div>
          <div className="v-db-btns">
            <button className="v-btn sm ghost" onClick={testOnly} disabled={busy} style={{ justifyContent: 'center' }}>
              {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Plug" size={13} />} Connect
            </button>
            <button className="v-btn sm" onClick={save} disabled={busy} style={{ justifyContent: 'center' }}>
              {busy ? <Icon name="LoaderCircle" size={13} className="spin" /> : <Icon name="Save" size={13} />} Connect &amp; save
            </button>
          </div>
          <span className="v-field-help">Connect = test only · Connect &amp; save = test then keep it.</span>
        </div>
      )}

      {ok && (
        <div className="v-src-ok">
          <Icon name="CircleCheck" size={12} /> {ok}
        </div>
      )}
      {error && (
        <div className="v-src-err">
          <Icon name="CircleAlert" size={12} /> {error}
        </div>
      )}

      {(active || ephemeral) && tables.length > 0 && (
        <div className="v-src-group">
          <span className="v-src-grouplbl">
            Tables — click to import{ephemeral ? ' (not saved)' : ''}{picked && !busy ? ` · selected: ${picked}` : ''}
          </span>
          <div className="v-db-tables">
            {tables.map((t) => {
              const key = `${t.schema}.${t.table}`;
              const sel = picked === key;
              return (
                <button
                  key={key}
                  className={`v-src-row ${sel ? 'active' : ''}`}
                  onClick={() => importTable(t)}
                  disabled={busy}
                  aria-pressed={sel}
                >
                  <Icon name="Table2" size={14} className="v-src-row-ico" />
                  <span className="v-src-row-lbl">{t.schema ? key : t.table}</span>
                  {sel && busy && <Icon name="LoaderCircle" size={13} className="v-src-row-tick v-src-spin" />}
                  {sel && !busy && <Icon name="Check" size={14} className="v-src-row-tick" />}
                </button>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
