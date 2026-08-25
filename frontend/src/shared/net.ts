/* =========================================================================
   Global authenticated-fetch interceptor.

   Patches window.fetch ONCE so every request to the engine (same-origin /api
   or the configured API base) automatically:
     • sends cookies (credentials: 'include'),
     • attaches the in-memory access token as `Authorization: Bearer …`,
     • on a 401 (for anything except the auth endpoints themselves) tries a
       single silent /api/auth/refresh, then retries the original request with
       the fresh token; if refresh fails, it signs the user out.

   auth.ts registers its token getter / refresher / logout here, so this module
   imports neither auth nor api — no cycle.
   ========================================================================= */

let _base = '';
let _getToken: () => string | null = () => null;
let _refresh: () => Promise<string | null> = async () => null;
let _onLogout: () => void = () => {};
let _installed = false;

/** Current in-memory access token, for the XHR upload path (fetch is patched). */
export function currentToken(): string | null {
  return _getToken();
}

/** Silent refresh for the XHR upload path, which bypasses the patched fetch and
 *  so cannot use its refresh-and-retry. Mirrors that behaviour: signs the user
 *  out when the refresh itself fails. */
export async function refreshToken(): Promise<string | null> {
  const fresh = await _refresh().catch(() => null);
  if (!fresh) _onLogout();
  return fresh;
}

export function configureAuth(opts: {
  base: string;
  getToken: () => string | null;
  refresh: () => Promise<string | null>;
  onLogout: () => void;
}) {
  _base = opts.base;
  _getToken = opts.getToken;
  _refresh = opts.refresh;
  _onLogout = opts.onLogout;
}

function forEngine(url: string): boolean {
  if (url.startsWith('/api') || url.startsWith('/health')) return true;
  if (_base && url.startsWith(_base)) return true;
  return false;
}

function isAuthEndpoint(url: string): boolean {
  return url.includes('/api/auth/');
}

function withAuth(init: RequestInit | undefined, token: string | null): RequestInit {
  const headers = new Headers(init?.headers || {});
  if (token && !headers.has('Authorization')) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return { ...init, headers, credentials: 'include' };
}

export function installAuthFetch(): void {
  if (_installed) return;
  _installed = true;
  const orig = window.fetch.bind(window);

  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = typeof input === 'string' ? input
      : input instanceof URL ? input.toString()
      : input.url;
    if (!forEngine(url)) return orig(input, init);

    const first = await orig(input, withAuth(init, _getToken()));
    // Refresh-and-retry once, but never for the auth endpoints (login/refresh
    // legitimately 401 and must not loop).
    if (first.status !== 401 || isAuthEndpoint(url)) return first;

    const fresh = await _refresh().catch(() => null);
    if (!fresh) {
      _onLogout();
      return first;
    }
    return orig(input, withAuth(init, fresh));
  };
}
