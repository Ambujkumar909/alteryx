import { useEffect } from 'react';
import { App } from './App';
import { LoginPage } from './LoginPage';
import { useAuth } from '../shared/auth';
import { useStore } from '../shared/store';
import { loadBundledDatasets } from '../shared/datasets';

export function Root() {
  const user = useAuth((s) => s.user);
  const initBackend = useStore((s) => s.initBackend);

  useEffect(() => {
    // Probe the DuckDB engine; fall back to the in-browser engine if it's down.
    void initBackend();
    // Preload bundled datasets for the client-side fallback path.
    void loadBundledDatasets();
  }, [initBackend]);

  return user ? <App /> : <LoginPage />;
}
