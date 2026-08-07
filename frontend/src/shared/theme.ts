/* Theme store — persists to localStorage, applies data-theme to <html>. */
import { create } from 'zustand';

export type Theme = 'dark' | 'light';
const KEY = 'velocity.theme';

const initial: Theme = (() => {
  try {
    const saved = localStorage.getItem(KEY) as Theme | null;
    if (saved === 'dark' || saved === 'light') return saved;
  } catch {
    /* ignore */
  }
  return 'dark';
})();

const apply = (t: Theme) => {
  document.documentElement.setAttribute('data-theme', t);
  document.documentElement.style.colorScheme = t;
};
apply(initial);

interface ThemeState {
  theme: Theme;
  toggle: () => void;
  setTheme: (t: Theme) => void;
}

export const useTheme = create<ThemeState>((set, get) => ({
  theme: initial,
  toggle: () => get().setTheme(get().theme === 'dark' ? 'light' : 'dark'),
  setTheme: (t) => {
    apply(t);
    try {
      localStorage.setItem(KEY, t);
    } catch {
      /* ignore */
    }
    set({ theme: t });
  },
}));
