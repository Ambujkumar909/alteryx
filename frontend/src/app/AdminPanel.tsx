import { useCallback, useEffect, useState } from 'react';
import { Icon } from '../shared/ui/Icon';
import { useAuth } from '../shared/auth';
import {
  useAdmin, adminApi,
  type AdminUser, type AuditRow, type SessionRow,
} from '../shared/admin';

/** Root: renders the active admin/self-service panel as a modal. */
export function AdminPanel() {
  const panel = useAdmin((s) => s.panel);
  const close = useAdmin((s) => s.close);
  if (!panel) return null;
  const title = { users: 'User management', audit: 'Audit log',
    sessions: 'Active sessions', password: 'Change password' }[panel];
  return (
    <div className="v-modal-back" onClick={close}>
      <div className="v-modal v-admin" onClick={(e) => e.stopPropagation()}>
        <header className="v-modal-hd">
          <Icon name={panel === 'users' ? 'Users' : panel === 'audit' ? 'ScrollText'
            : panel === 'sessions' ? 'MonitorSmartphone' : 'KeyRound'} size={16} />
          <div><h2>{title}</h2></div>
          <button className="v-icon-btn" onClick={close} aria-label="Close">
            <Icon name="X" size={16} />
          </button>
        </header>
        <div className="v-modal-body">
          {panel === 'users' && <Users />}
          {panel === 'audit' && <Audit />}
          {panel === 'sessions' && <Sessions />}
          {panel === 'password' && <ChangePassword />}
        </div>
      </div>
    </div>
  );
}

function useAsync<T>(fn: () => Promise<T>, deps: unknown[]): {
  data: T | null; err: string | null; loading: boolean; reload: () => void;
} {
  const [data, setData] = useState<T | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);
  const run = useCallback(fn, deps);              // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    let live = true;
    setLoading(true);
    run().then((d) => { if (live) { setData(d); setErr(null); } })
      .catch((e) => { if (live) setErr(String(e.message || e)); })
      .finally(() => { if (live) setLoading(false); });
    return () => { live = false; };
  }, [run, nonce]);
  return { data, err, loading, reload: () => setNonce((n) => n + 1) };
}

/* ------------------------------------------------------------- USERS ----- */
function Users() {
  const me = useAuth((s) => s.user);
  const { data, err, loading, reload } = useAsync(() => adminApi.listUsers(), []);
  const [creating, setCreating] = useState(false);
  const [temp, setTemp] = useState<{ email: string; pw: string } | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  const act = async (p: Promise<unknown>, msg?: string) => {
    try { await p; if (msg) setBanner(msg); reload(); }
    catch (e) { setBanner(String((e as Error).message)); }
  };

  return (
    <section>
      {banner && <div className="v-hint">{banner}</div>}
      {temp && (
        <div className="v-temp-pw">
          <Icon name="KeyRound" size={14} />
          <span>Temp password for <b>{temp.email}</b>:</span>
          <code>{temp.pw}</code>
          <span className="v-hint-inline">— share it securely; they must change it at first login.</span>
          <button className="v-btn" onClick={() => setTemp(null)}>Done</button>
        </div>
      )}
      <div className="v-admin-actions">
        <button className="v-btn v-btn-primary" onClick={() => setCreating(true)}>
          <Icon name="UserPlus" size={14} /> New user
        </button>
        <button className="v-btn" onClick={reload}><Icon name="RefreshCw" size={13} /> Refresh</button>
      </div>
      {creating && (
        <CreateUser onDone={(t) => { setCreating(false); if (t) { setTemp(t); reload(); } }} />
      )}
      {err && <div className="v-err">{err}</div>}
      {loading ? <div className="v-hint">Loading…</div> : (
        <table className="v-admin-table">
          <thead><tr>
            <th>User</th><th>Role</th><th>Status</th><th>Last login</th><th></th>
          </tr></thead>
          <tbody>
            {(data ?? []).map((u) => (
              <UserRow key={u.id} u={u} isSelf={u.id === me?.id}
                onReset={() => act(adminApi.resetPassword(u.id).then((r) =>
                  setTemp({ email: u.email, pw: r.tempPassword })))}
                onToggle={() => act(adminApi.patchUser(u.id, { disabled: !u.disabled }),
                  `${u.email} ${u.disabled ? 'enabled' : 'disabled'}`)}
                onRole={() => act(adminApi.patchUser(u.id,
                  { role: u.role === 'admin' ? 'user' : 'admin' }),
                  `${u.email} is now ${u.role === 'admin' ? 'user' : 'admin'}`)} />
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

function UserRow({ u, isSelf, onReset, onToggle, onRole }: {
  u: AdminUser; isSelf: boolean;
  onReset: () => void; onToggle: () => void; onRole: () => void;
}) {
  return (
    <tr className={u.disabled ? 'off' : ''}>
      <td>
        <div className="v-admin-name">{u.name || u.email.split('@')[0]}{isSelf && <em> (you)</em>}</div>
        <div className="v-admin-sub">{u.email}</div>
      </td>
      <td><span className={`v-usermenu-badge${u.role === 'admin' ? ' admin' : ''}`}>{u.role}</span></td>
      <td>
        {u.disabled ? <span className="v-tag off">disabled</span>
          : u.must_change ? <span className="v-tag warn">must change pw</span>
          : <span className="v-tag ok">active</span>}
      </td>
      <td className="v-admin-sub">{u.last_login ? new Date(u.last_login).toLocaleString() : '—'}</td>
      <td className="v-admin-row-actions">
        <button className="v-btn sm" onClick={onReset} title="Reset password">
          <Icon name="KeyRound" size={13} />
        </button>
        {!isSelf && (
          <>
            <button className="v-btn sm" onClick={onRole} title="Toggle admin">
              <Icon name="ShieldCheck" size={13} />
            </button>
            <button className={`v-btn sm ${u.disabled ? '' : 'danger'}`} onClick={onToggle}
              title={u.disabled ? 'Enable' : 'Disable'}>
              <Icon name={u.disabled ? 'UserCheck' : 'UserX'} size={13} />
            </button>
          </>
        )}
      </td>
    </tr>
  );
}

function CreateUser({ onDone }: { onDone: (t: { email: string; pw: string } | null) => void }) {
  const [email, setEmail] = useState('');
  const [name, setName] = useState('');
  const [role, setRole] = useState('user');
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const submit = async () => {
    setBusy(true); setErr(null);
    try {
      const r = await adminApi.createUser(email.trim(), name.trim(), role);
      onDone({ email: r.email, pw: r.tempPassword });
    } catch (e) { setErr(String((e as Error).message)); setBusy(false); }
  };
  return (
    <div className="v-create-user">
      <div className="v-field">
        <label>Work email</label>
        <input value={email} onChange={(e) => setEmail(e.target.value)}
          placeholder="name@ddecor.com" autoFocus />
      </div>
      <div className="v-field">
        <label>Name</label>
        <input value={name} onChange={(e) => setName(e.target.value)} placeholder="Full name" />
      </div>
      <div className="v-field">
        <label>Role</label>
        <select value={role} onChange={(e) => setRole(e.target.value)}>
          <option value="user">User</option>
          <option value="admin">Administrator</option>
        </select>
      </div>
      {err && <div className="v-err">{err}</div>}
      <div className="v-admin-actions">
        <button className="v-btn v-btn-primary" disabled={busy || !email} onClick={submit}>
          {busy ? 'Creating…' : 'Create user'}
        </button>
        <button className="v-btn" onClick={() => onDone(null)}>Cancel</button>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------- AUDIT ----- */
function Audit() {
  const [event, setEvent] = useState('');
  const [actor, setActor] = useState('');
  const { data, err, loading, reload } = useAsync(
    () => adminApi.listAudit({ event: event || undefined, actor: actor || undefined }),
    [event, actor]);
  const verify = useAsync(() => adminApi.verifyAudit(), []);
  return (
    <section>
      <div className="v-admin-actions">
        <select value={event} onChange={(e) => setEvent(e.target.value)}>
          <option value="">All events</option>
          <option value="auth.login">Logins</option>
          <option value="auth.login.failed">Failed logins</option>
          <option value="user.">User admin</option>
          <option value="workflow.run">Workflow runs</option>
          <option value="dataset.">Datasets</option>
          <option value="session.">Sessions</option>
        </select>
        <input placeholder="Filter by actor email" value={actor}
          onChange={(e) => setActor(e.target.value)} />
        <button className="v-btn" onClick={reload}><Icon name="RefreshCw" size={13} /> Refresh</button>
        <span className={`v-chain ${verify.data?.ok ? 'ok' : verify.data ? 'bad' : ''}`}>
          <Icon name={verify.data?.ok ? 'ShieldCheck' : 'ShieldAlert'} size={13} />
          {verify.loading ? 'verifying…'
            : verify.data?.ok ? `chain intact · ${verify.data.entries} entries`
            : verify.data ? `TAMPERED at #${verify.data.brokenAt}` : ''}
        </span>
      </div>
      {err && <div className="v-err">{err}</div>}
      {loading ? <div className="v-hint">Loading…</div> : (
        <table className="v-admin-table v-audit">
          <thead><tr><th>#</th><th>When</th><th>Actor</th><th>Event</th><th>Detail</th><th>IP</th></tr></thead>
          <tbody>
            {(data ?? []).map((r: AuditRow) => (
              <tr key={r.seq}>
                <td className="v-admin-sub">{r.seq}</td>
                <td className="v-admin-sub">{new Date(r.ts).toLocaleString()}</td>
                <td>{r.actor_email || '—'}</td>
                <td><code className="v-event">{r.event}</code></td>
                <td className="v-admin-sub v-detail">{JSON.stringify(r.detail)}</td>
                <td className="v-admin-sub">{r.ip || '—'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/* ---------------------------------------------------------- SESSIONS ----- */
function Sessions() {
  const { data, err, loading, reload } = useAsync(() => adminApi.listSessions(), []);
  const [banner, setBanner] = useState<string | null>(null);
  const revoke = async (id: string) => {
    try { await adminApi.revokeSession(id); setBanner('Session revoked'); reload(); }
    catch (e) { setBanner(String((e as Error).message)); }
  };
  return (
    <section>
      {banner && <div className="v-hint">{banner}</div>}
      <div className="v-admin-actions">
        <button className="v-btn" onClick={reload}><Icon name="RefreshCw" size={13} /> Refresh</button>
      </div>
      {err && <div className="v-err">{err}</div>}
      {loading ? <div className="v-hint">Loading…</div> : (
        <table className="v-admin-table">
          <thead><tr><th>User</th><th>IP</th><th>Last seen</th><th>Status</th><th></th></tr></thead>
          <tbody>
            {(data ?? []).map((s: SessionRow) => (
              <tr key={s.id} className={s.revoked ? 'off' : ''}>
                <td>{s.email}</td>
                <td className="v-admin-sub">{s.ip || '—'}</td>
                <td className="v-admin-sub">{new Date(s.last_seen).toLocaleString()}</td>
                <td>{s.revoked ? <span className="v-tag off">revoked</span>
                  : <span className="v-tag ok">active</span>}</td>
                <td className="v-admin-row-actions">
                  {!s.revoked && (
                    <button className="v-btn sm danger" onClick={() => revoke(s.id)}>
                      Revoke
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}

/* ----------------------------------------------------- CHANGE PASSWORD --- */
export function ChangePassword() {
  const changePassword = useAuth((s) => s.changePassword);
  const [cur, setCur] = useState('');
  const [nw, setNw] = useState('');
  const [confirm, setConfirm] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const [ok, setOk] = useState(false);
  const close = useAdmin((s) => s.close);
  const submit = async () => {
    setMsg(null);
    if (nw.length < 10) { setMsg('New password must be at least 10 characters.'); return; }
    if (nw !== confirm) { setMsg('New passwords do not match.'); return; }
    const err = await changePassword(cur, nw);
    if (err) { setMsg(err); return; }
    setOk(true);
    setTimeout(close, 900);
  };
  return (
    <section className="v-changepw">
      {ok ? <div className="v-hint"><Icon name="Check" size={14} /> Password changed.</div> : (
        <>
          <div className="v-field"><label>Current password</label>
            <input type="password" value={cur} onChange={(e) => setCur(e.target.value)} autoFocus /></div>
          <div className="v-field"><label>New password</label>
            <input type="password" value={nw} onChange={(e) => setNw(e.target.value)} /></div>
          <div className="v-field"><label>Confirm new password</label>
            <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} /></div>
          {msg && <div className="v-err">{msg}</div>}
          <div className="v-admin-actions">
            <button className="v-btn v-btn-primary" disabled={!cur || !nw} onClick={submit}>
              Update password
            </button>
          </div>
        </>
      )}
    </section>
  );
}
