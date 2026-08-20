import { useEffect } from 'react';
import { App } from './App';
import { LoginPage } from './LoginPage';
import { useAuth } from '../shared/auth';
import { useStore } from '../shared/store';
import { loadBundledDatasets } from '../shared/datasets';

export function Root() {
  const user = useAuth((s) => s.user);
  const ready = useAuth((s) => s.ready);
  const bootstrap = useAuth((s) => s.bootstrap);
  const initBackend = useStore((s) => s.initBackend);

  useEffect(() => {
    // Restore an existing session (cookie → /me, silently refreshing if needed).
    void bootstrap();
    // Probe the DuckDB engine; fall back to the in-browser engine if it's down.
    void initBackend();
    // Preload bundled datasets for the client-side fallback path.
    void loadBundledDatasets();
  }, [bootstrap, initBackend]);

  if (!ready) {
    return <div className="v-boot"><span className="v-boot-mark" /></div>;
  }
  return user ? <App /> : <LoginPage />;
}
