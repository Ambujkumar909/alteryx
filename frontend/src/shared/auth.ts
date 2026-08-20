/* =========================================================================
   AUTH (frontend session layer) — talks to the real identity backend.

   • Login/refresh/logout go to /api/auth/*. The server sets httpOnly cookies
     (access + rotating refresh) AND returns the access token, which we keep
     in memory only (never localStorage) and send as a Bearer header so the
     token is not exposed to JS persistence.
   • On boot we call /api/auth/me (cookie-based) to restore a session; a 401
     silently transparently attempts /api/auth/refresh first.
   • Password argon2id, JWT signing, RBAC, RLS, lockout and the audit log all
     live server-side (see backend/app/security.py). The UI only reflects them.
   ========================================================================= */

import { create } from 'zustand';
import { apiBase } from './api';
import { configureAuth, installAuthFetch } from './net';

const BASE = apiBase();

export interface User {
  id: string;
  name: string;
  email: string;
  role: 'admin' | 'user' | string;
  initials: string;
  mustChange: boolean;
}

interface AuthState {
  user: User | null;
  token: string | null;      // in-memory access token (Bearer)
  ready: boolean;            // boot session-restore finished
  error: string | null;
  busy: boolean;
  attemptsLeft: number;      // reflected from the login response when locking
  bootstrap: () => Promise<void>;
  signIn: (email: string, password: string) => Promise<boolean>;
  ssoSignIn: (provider: 'microsoft' | 'google') => Promise<boolean>;
  changePassword: (current: string, next: string) => Promise<string | null>;
  signOut: () => void;
  clearError: () => void;
}

const initials = (name: string, email: string): string => {
  const base = (name || email.split('@')[0] || 'U').trim();
  const parts = base.split(/[.\s_-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? 'U') + (parts[1]?.[0] ?? '')).toUpperCase();
};

const toUser = (u: any): User => ({
  id: u.id,
  email: u.email,
  name: u.name || u.email.split('@')[0],
  role: u.role,
  initials: initials(u.name, u.email),
  mustChange: !!u.mustChange,
});

async function jpost(path: string, body: unknown, token?: string | null) {
  const res = await fetch(BASE + path, {
    method: 'POST',
    credentials: 'include',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, data };
}

// The engine client reads this so EVERY /api call carries the Bearer token.
let _token: string | null = null;
export const authToken = (): string | null => _token;

export const useAuth = create<AuthState>((set, get) => {
  // Install the global fetch interceptor exactly once, wired to this store.
  configureAuth({
    base: BASE,
    getToken: () => _token,
    refresh: async () => {
      const r = await jpost('/api/auth/refresh', {});
      if (!r.ok) return null;
      _token = r.data.accessToken;
      set({ token: _token, user: toUser(r.data.user) });
      return _token;
    },
    onLogout: () => { _token = null; set({ user: null, token: null }); },
  });
  installAuthFetch();
  return {
  user: null,
  token: null,
  ready: false,
  error: null,
  busy: false,
  attemptsLeft: 5,

  clearError: () => set({ error: null }),

  bootstrap: async () => {
    // try to restore via the access cookie; if it expired, rotate the refresh
    try {
      let res = await fetch(BASE + '/api/auth/me', { credentials: 'include' });
      if (res.status === 401) {
        const r = await jpost('/api/auth/refresh', {});
        if (r.ok) {
          _token = r.data.accessToken;
          set({ token: _token, user: toUser(r.data.user) });
          set({ ready: true });
          return;
        }
      }
      if (res.ok) {
        const data = await res.json();
        set({ user: toUser(data.user) });
      }
    } catch {
      /* backend down — land on the login screen */
    } finally {
      set({ ready: true });
    }
  },

  signIn: async (email, password) => {
    set({ busy: true, error: null });
    const { ok, status, data } = await jpost('/api/auth/login', { email, password });
    if (!ok) {
      set({
        busy: false,
        error: status === 429
          ? (data.detail || 'Too many attempts — wait a minute.')
          : (data.detail || 'Wrong email or password.'),
      });
      return false;
    }
    _token = data.accessToken;
    set({ busy: false, token: _token, user: toUser(data.user), error: null });
    return true;
  },

  ssoSignIn: async (provider) => {
    if (provider === 'microsoft') {
      window.location.href = BASE + '/api/auth/oidc/microsoft/login';
      return true;
    }
    set({ error: 'Google sign-in is not configured. Use Microsoft 365 or email.' });
    return false;
  },

  changePassword: async (current, next) => {
    const { ok, data } = await jpost('/api/auth/change-password',
      { current, new: next }, get().token);
    if (!ok) return data.detail || 'Could not change password.';
    // clear the must-change flag locally
    const u = get().user;
    if (u) set({ user: { ...u, mustChange: false } });
    return null;
  },

  signOut: () => {
    void jpost('/api/auth/logout', {}, get().token);
    _token = null;
    set({ user: null, token: null, error: null });
  },
  };
});

/* --------------------- password strength (no deps) ---------------------- */

export interface Strength {
  score: 0 | 1 | 2 | 3 | 4;
  label: string;
  suggestions: string[];
}

export function scorePassword(pw: string): Strength {
  if (!pw) return { score: 0, label: 'Empty', suggestions: [] };
  let score = 0;
  const suggestions: string[] = [];
  if (pw.length >= 8) score++;
  else suggestions.push('Use at least 8 characters');
  if (pw.length >= 12) score++;
  if (/[a-z]/.test(pw) && /[A-Z]/.test(pw)) score++;
  else suggestions.push('Mix upper and lower case');
  if (/\d/.test(pw) && /[^A-Za-z0-9]/.test(pw)) score++;
  else suggestions.push('Add a number and a symbol');
  // penalise obvious patterns
  if (/^(?:password|123456|qwerty|admin|welcome)/i.test(pw)) score = Math.min(score, 1);
  const clamped = Math.max(0, Math.min(4, score)) as Strength['score'];
  const labels = ['Very weak', 'Weak', 'Fair', 'Strong', 'Excellent'];
  return { score: clamped, label: labels[clamped]!, suggestions: suggestions.slice(0, 2) };
}
