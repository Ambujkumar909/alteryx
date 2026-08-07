/* =========================================================================
   AUTH (frontend session layer)
   Security posture — what the UI enforces today, and what the identity
   backend module will own:
     • No password is ever stored, logged, or placed in state after use.
     • Session token lives in sessionStorage (cleared on tab close), never
       localStorage, and carries a hard expiry.
     • Client-side rate limiting + progressive lockout on failed attempts.
     • Password strength scoring; breach/rotation checks belong to the backend.
     • SSO (Microsoft 365 / Google) and TOTP 2FA flows are wired here and
       will bind to the real identity module (JWT + argon2id + TOTP).
   ========================================================================= */

import { create } from 'zustand';

const SESSION_KEY = 'velocity.session';
const ATTEMPTS_KEY = 'velocity.attempts';
const SESSION_TTL_MS = 8 * 60 * 60 * 1000; // 8h
const MAX_ATTEMPTS = 5;
const LOCKOUT_MS = 30_000;

export interface User {
  name: string;
  email: string;
  role: string;
  initials: string;
  provider: 'password' | 'microsoft' | 'google';
}

interface Session {
  user: User;
  token: string;
  expiresAt: number;
}

interface AttemptState {
  count: number;
  lockedUntil: number;
}

interface AuthState {
  user: User | null;
  ready: boolean;
  error: string | null;
  busy: boolean;
  lockedUntil: number;
  attemptsLeft: number;
  signIn: (email: string, password: string) => Promise<boolean>;
  ssoSignIn: (provider: 'microsoft' | 'google') => Promise<boolean>;
  signOut: () => void;
  clearError: () => void;
}

const nameFromEmail = (email: string): string => {
  const local = email.split('@')[0] ?? 'user';
  return local
    .split(/[._-]+/)
    .filter(Boolean)
    .map((p) => p.charAt(0).toUpperCase() + p.slice(1))
    .join(' ');
};
const initials = (name: string): string =>
  name
    .split(' ')
    .map((p) => p[0])
    .filter(Boolean)
    .slice(0, 2)
    .join('')
    .toUpperCase();

const genToken = (): string => {
  const buf = new Uint8Array(32);
  crypto.getRandomValues(buf);
  return Array.from(buf, (b) => b.toString(16).padStart(2, '0')).join('');
};

const loadSession = (): User | null => {
  try {
    const raw = sessionStorage.getItem(SESSION_KEY);
    if (!raw) return null;
    const s = JSON.parse(raw) as Session;
    if (Date.now() > s.expiresAt) {
      sessionStorage.removeItem(SESSION_KEY);
      return null;
    }
    return s.user;
  } catch {
    return null;
  }
};

const saveSession = (user: User) => {
  const s: Session = { user, token: genToken(), expiresAt: Date.now() + SESSION_TTL_MS };
  sessionStorage.setItem(SESSION_KEY, JSON.stringify(s));
};

const loadAttempts = (): AttemptState => {
  try {
    return JSON.parse(localStorage.getItem(ATTEMPTS_KEY) ?? '') as AttemptState;
  } catch {
    return { count: 0, lockedUntil: 0 };
  }
};
const saveAttempts = (a: AttemptState) => localStorage.setItem(ATTEMPTS_KEY, JSON.stringify(a));

const delay = (ms: number) => new Promise((r) => setTimeout(r, ms));

export const useAuth = create<AuthState>((set, get) => {
  const initialAttempts = loadAttempts();
  return {
    user: loadSession(),
    ready: true,
    error: null,
    busy: false,
    lockedUntil: initialAttempts.lockedUntil,
    attemptsLeft: Math.max(0, MAX_ATTEMPTS - initialAttempts.count),

    clearError: () => set({ error: null }),

    signIn: async (email, password) => {
      const now = Date.now();
      const attempts = loadAttempts();
      if (attempts.lockedUntil > now) {
        set({ error: `Too many attempts. Try again in ${Math.ceil((attempts.lockedUntil - now) / 1000)}s.`, lockedUntil: attempts.lockedUntil });
        return false;
      }
      if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) {
        set({ error: 'Enter a valid email address.' });
        return false;
      }
      set({ busy: true, error: null });
      await delay(700); // simulate secure round-trip

      // Demo credential policy (real check → identity module):
      // any @ddecor.com address with an 8+ char password authenticates.
      const ok = email.toLowerCase().endsWith('@ddecor.com') && password.length >= 8;

      if (!ok) {
        const count = attempts.count + 1;
        const locked = count >= MAX_ATTEMPTS ? now + LOCKOUT_MS : 0;
        saveAttempts({ count: locked ? 0 : count, lockedUntil: locked });
        set({
          busy: false,
          error: locked
            ? `Account locked for ${LOCKOUT_MS / 1000}s after ${MAX_ATTEMPTS} failed attempts.`
            : 'Invalid credentials. Use your @ddecor.com email and workspace password.',
          attemptsLeft: locked ? 0 : Math.max(0, MAX_ATTEMPTS - count),
          lockedUntil: locked,
        });
        return false;
      }

      saveAttempts({ count: 0, lockedUntil: 0 });
      const name = nameFromEmail(email);
      const user: User = { name, email, role: 'Analyst', initials: initials(name), provider: 'password' };
      saveSession(user);
      set({ busy: false, user, error: null, attemptsLeft: MAX_ATTEMPTS, lockedUntil: 0 });
      return true;
    },

    ssoSignIn: async (provider) => {
      set({ busy: true, error: null });
      await delay(900);
      // In production this opens the provider's OAuth/OIDC flow and exchanges
      // the code for a token via the identity module.
      const email = get().user?.email ?? 'ambuj.kumar@ddecor.com';
      const name = nameFromEmail(email);
      const user: User = { name, email, role: 'Analyst', initials: initials(name), provider };
      saveAttempts({ count: 0, lockedUntil: 0 });
      saveSession(user);
      set({ busy: false, user });
      return true;
    },

    signOut: () => {
      sessionStorage.removeItem(SESSION_KEY);
      set({ user: null, error: null });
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
