import { useEffect, useRef, useState } from 'react';
import { Icon } from '../shared/ui/Icon';
import { useStore } from '../shared/store';
import { useAuth } from '../shared/auth';
import { useAdmin, type AdminPanel } from '../shared/admin';
import { useTheme } from '../shared/theme';
import { MenuBar } from './MenuBar';

export function TopBar() {
  const wfName = useStore((s) => s.workflow.name);
  const running = useStore((s) => s.running);
  const run = useStore((s) => s.run);
  const clearRun = useStore((s) => s.clearRun);
  const setPalette = useStore((s) => s.setPalette);
  const nodeCount = useStore((s) => s.workflow.nodes.length);

  return (
    <header className="v-topbar">
      <div className="v-brand" title="Velocity Designer">
        <span className="v-brand-mark">
          <Icon name="Zap" size={15} strokeWidth={2.4} />
        </span>
        <span className="v-brand-name">
          <b>Velocity</b> Designer
        </span>
      </div>

      <MenuBar />

      <div className="v-wf-name">
        <span className="dot" />
        <span>
          <b>{wfName}</b> · {nodeCount} tools
        </span>
      </div>

      <button className="v-search" onClick={() => setPalette(true)}>
        <Icon name="Search" size={14} />
        <span>Search tools, actions…</span>
        <kbd>⌘K</kbd>
      </button>

      <div className="v-topbar-actions">
        <button className="v-btn icon ghost" title="Undo">
          <Icon name="Undo2" size={16} />
        </button>
        <button className="v-btn icon ghost" title="Redo">
          <Icon name="Redo2" size={16} />
        </button>
        <button className="v-btn icon ghost" title="Reset run" onClick={clearRun}>
          <Icon name="RotateCcw" size={15} />
        </button>
        <ThemeToggle />
        <button className="v-btn-run" onClick={() => void run()} disabled={running}>
          {running ? (
            <>
              <Icon name="LoaderCircle" size={15} className="spin" />
              Running…
            </>
          ) : (
            <>
              <Icon name="Play" size={14} strokeWidth={2.6} fill="currentColor" />
              Run
              <span style={{ opacity: 0.7, fontWeight: 400, fontSize: 11 }}>⌘↵</span>
            </>
          )}
        </button>
        <UserMenu />
      </div>
    </header>
  );
}

function ThemeToggle() {
  const theme = useTheme((s) => s.theme);
  const toggle = useTheme((s) => s.toggle);
  return (
    <button
      className="v-theme-toggle"
      onClick={toggle}
      title={theme === 'dark' ? 'Switch to light' : 'Switch to dark'}
      aria-label="Toggle theme"
    >
      <span className={`v-theme-track ${theme}`}>
        <span className="v-theme-thumb">
          <Icon name={theme === 'dark' ? 'Moon' : 'Sun'} size={12} />
        </span>
      </span>
    </button>
  );
}

function UserMenu() {
  const user = useAuth((s) => s.user);
  const signOut = useAuth((s) => s.signOut);
  const openAdmin = useAdmin((s) => s.openAdmin);
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const timer = useRef<number | undefined>(undefined);

  useEffect(() => {
    if (!open) return;
    const onDoc = (e: MouseEvent) => {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener('mousedown', onDoc);
    return () => document.removeEventListener('mousedown', onDoc);
  }, [open]);

  useEffect(() => () => window.clearTimeout(timer.current), []);

  const openNow = () => {
    window.clearTimeout(timer.current);
    setOpen(true);
  };
  const closeSoon = () => {
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setOpen(false), 220);
  };

  if (!user) return null;
  const isAdmin = user.role === 'admin';
  const go = (panel: AdminPanel) => { setOpen(false); openAdmin(panel); };

  return (
    <div className="v-usermenu" ref={ref} onMouseEnter={openNow} onMouseLeave={closeSoon}>
      <button className="v-avatar" onClick={() => setOpen((o) => !o)} title={user.name}>
        {user.initials}
      </button>
      {open && (
        <div className="v-usermenu-pop">
          <div className="v-usermenu-head">
            <span className="v-avatar lg">{user.initials}</span>
            <div>
              <div className="v-usermenu-name">{user.name}</div>
              <div className="v-usermenu-email">{user.email}</div>
            </div>
          </div>
          <div className="v-usermenu-meta">
            <span className={`v-usermenu-badge${isAdmin ? ' admin' : ''}`}>
              <Icon name={isAdmin ? 'ShieldCheck' : 'User'} size={12} />
              {isAdmin ? 'Administrator' : 'User'}
            </span>
          </div>
          <div className="v-usermenu-sep" />
          <button className="v-usermenu-item" onClick={() => go('password')}>
            <Icon name="KeyRound" size={15} /> Change password
          </button>
          {isAdmin && (
            <>
              <div className="v-usermenu-sep" />
              <div className="v-usermenu-label">Administration</div>
              <button className="v-usermenu-item" onClick={() => go('users')}>
                <Icon name="Users" size={15} /> User management
              </button>
              <button className="v-usermenu-item" onClick={() => go('audit')}>
                <Icon name="ScrollText" size={15} /> Audit log
              </button>
              <button className="v-usermenu-item" onClick={() => go('sessions')}>
                <Icon name="MonitorSmartphone" size={15} /> Active sessions
              </button>
            </>
          )}
          <div className="v-usermenu-sep" />
          <button className="v-usermenu-item danger" onClick={signOut}>
            <Icon name="LogOut" size={15} /> Sign out
          </button>
        </div>
      )}
    </div>
  );
}
