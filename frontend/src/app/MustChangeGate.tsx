import { useState } from 'react';
import { Icon } from '../shared/ui/Icon';
import { useAuth } from '../shared/auth';

/**
 * A forced, non-dismissible password change. A newly-created account and any
 * admin-reset account is flagged must-change server-side (the API blocks every
 * other endpoint with 403 until it is cleared), so we present this over the app
 * with no way out but to set a new password or sign out.
 */
export function MustChangeGate() {
  const user = useAuth((s) => s.user);
  const changePassword = useAuth((s) => s.changePassword);
  const signOut = useAuth((s) => s.signOut);
  const [cur, setCur] = useState('');
  const [nw, setNw] = useState('');
  const [confirm, setConfirm] = useState('');
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!user?.mustChange) return null;

  const submit = async () => {
    setMsg(null);
    if (nw.length < 10) { setMsg('New password must be at least 10 characters.'); return; }
    if (nw !== confirm) { setMsg('New passwords do not match.'); return; }
    setBusy(true);
    const err = await changePassword(cur, nw);
    setBusy(false);
    if (err) setMsg(err);
  };

  return (
    <div className="v-modal-back v-gate-back">
      <div className="v-modal v-gate" onClick={(e) => e.stopPropagation()}>
        <header className="v-modal-hd">
          <Icon name="ShieldAlert" size={16} />
          <div>
            <h2>Set a new password</h2>
            <p>Your account uses a temporary password. Choose a new one to continue.</p>
          </div>
        </header>
        <div className="v-modal-body v-changepw">
          <div className="v-field"><label>Temporary password</label>
            <input type="password" value={cur} onChange={(e) => setCur(e.target.value)} autoFocus /></div>
          <div className="v-field"><label>New password</label>
            <input type="password" value={nw} onChange={(e) => setNw(e.target.value)} /></div>
          <div className="v-field"><label>Confirm new password</label>
            <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && submit()} /></div>
          {msg && <div className="v-err">{msg}</div>}
        </div>
        <footer className="v-modal-ft">
          <button className="v-btn" onClick={signOut}>Sign out</button>
          <button className="v-btn v-btn-primary" disabled={busy || !cur || !nw} onClick={submit}>
            {busy ? 'Updating…' : 'Set password & continue'}
          </button>
        </footer>
      </div>
    </div>
  );
}
