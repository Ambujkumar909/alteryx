/* Admin panel state + typed client for the security endpoints. */
import { create } from 'zustand';
import { apiBase } from './api';

const BASE = apiBase();

export type AdminPanel = 'users' | 'audit' | 'sessions' | 'password' | null;

export interface AdminUser {
  id: string;
  email: string;
  name: string;
  role: 'admin' | 'user';
  disabled: boolean;
  must_change: boolean;
  failed_attempts: number;
  locked_until: string | null;
  last_login: string | null;
  created_at: string;
}

export interface AuditRow {
  seq: number;
  ts: string;
  actor_email: string;
  event: string;
  detail: Record<string, unknown>;
  ip: string;
  user_agent: string;
}

export interface SessionRow {
  id: string;
  email: string;
  ip: string;
  user_agent: string;
  created_at: string;
  last_seen: string;
  expires_at: string;
  revoked: boolean;
}

interface AdminState {
  panel: AdminPanel;
  openAdmin: (p: AdminPanel) => void;
  close: () => void;
}

export const useAdmin = create<AdminState>((set) => ({
  panel: null,
  openAdmin: (p) => set({ panel: p }),
  close: () => set({ panel: null }),
}));

// The global fetch interceptor (net.ts) attaches auth + credentials.
async function j<T>(method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(BASE + path, {
    method,
    headers: body !== undefined ? { 'Content-Type': 'application/json' } : {},
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error((data as { detail?: string }).detail || `Error ${res.status}`);
  return data as T;
}

export const adminApi = {
  listUsers: () => j<AdminUser[]>('GET', '/api/auth/users'),
  createUser: (email: string, name: string, role: string, password: string) =>
    j<{ id: string; email: string; tempPassword?: string }>(
      'POST', '/api/auth/users', { email, name, role, password }),
  patchUser: (id: string, patch: Partial<Pick<AdminUser, 'name' | 'role' | 'disabled'>>) =>
    j<{ ok: boolean }>('PATCH', `/api/auth/users/${id}`, patch),
  resetPassword: (id: string) =>
    j<{ tempPassword: string }>('POST', `/api/auth/users/${id}/reset-password`, {}),
  setPassword: (id: string, password: string) =>
    j<{ ok: boolean }>('POST', `/api/auth/users/${id}/set-password`, { password }),
  deleteUser: (id: string) =>
    j<{ ok: boolean }>('DELETE', `/api/auth/users/${id}`),
  listAudit: (params: { event?: string; actor?: string; before?: number } = {}) => {
    const q = new URLSearchParams();
    if (params.event) q.set('event', params.event);
    if (params.actor) q.set('actor', params.actor);
    if (params.before) q.set('before', String(params.before));
    q.set('limit', '200');
    return j<AuditRow[]>('GET', `/api/auth/audit?${q.toString()}`);
  },
  verifyAudit: () => j<{ ok: boolean; entries: number; brokenAt?: number }>(
    'GET', '/api/auth/audit/verify'),
  listSessions: () => j<SessionRow[]>('GET', '/api/auth/sessions'),
  revokeSession: (id: string) =>
    j<{ ok: boolean }>('POST', `/api/auth/sessions/${id}/revoke`, {}),
};
