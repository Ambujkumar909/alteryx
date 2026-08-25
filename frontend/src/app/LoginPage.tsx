import { useMemo, useRef, useState } from 'react';
import { Icon } from '../shared/ui/Icon';
import { useAuth, scorePassword } from '../shared/auth';
import { useTheme } from '../shared/theme';
import './login.css';

const FEATURES = [
  { icon: 'Zap', title: 'Lightning-fast engine', desc: 'Zero-materialization streaming — 40 tools run at the speed of one query.' },
  { icon: 'Blocks', title: '124 built-in tools', desc: 'Prep, join, transform, predict, and an AI suite Alteryx can’t match.' },
  { icon: 'Sparkles', title: 'AI copilot', desc: 'Describe a pipeline in words; Velocity builds it on the canvas.' },
];

export function LoginPage() {
  const signIn = useAuth((s) => s.signIn);
  const ssoSignIn = useAuth((s) => s.ssoSignIn);
  const busy = useAuth((s) => s.busy);
  const error = useAuth((s) => s.error);
  const clearError = useAuth((s) => s.clearError);
  const theme = useTheme((s) => s.theme);
  const toggleTheme = useTheme((s) => s.toggle);

  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [show, setShow] = useState(false);
  const [caps, setCaps] = useState(false);
  const [remember, setRemember] = useState(true);
  const [cooldown] = useState(0);
  const pwRef = useRef<HTMLInputElement>(null);

  const strength = useMemo(() => scorePassword(password), [password]);

  // The server owns lockout (per-account, in the DB) and reports it in the
  // error message; the UI just surfaces that text.

  const onSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (busy || cooldown > 0) return;
    await signIn(email.trim(), password);
  };

  const onKeyEvt = (e: React.KeyboardEvent<HTMLInputElement>) => {
    setCaps(e.getModifierState?.('CapsLock') ?? false);
  };

  const locked = cooldown > 0;

  return (
    <div className="v-login">
      <div className="v-login-bg" aria-hidden />
      <button className="v-login-theme" onClick={toggleTheme} title="Toggle theme">
        <Icon name={theme === 'dark' ? 'Sun' : 'Moon'} size={14} />
        {theme === 'dark' ? 'Light' : 'Dark'}
      </button>

      {/* ---------------- brand / story panel ---------------- */}
      <section className="v-login-brand">
        <div className="v-login-brandtop">
          {/* Two cut-outs rather than one filtered image: the source PNG has an
              opaque white background, so inverting it for dark mode produced a
              black rectangle instead of a white wordmark. */}
          <img src="/brand/logo-light.png" alt="D'Decor" className="v-login-logo v-logo-onlight" />
          <img src="/brand/logo-dark.png" alt="" aria-hidden="true" className="v-login-logo v-logo-ondark" />
        </div>

        <div className="v-login-hero">
          <span className="v-login-eyebrow">Velocity · D'Decor Data Platform</span>
          <p className="v-login-lede">
            Velocity is D'Decor's in-house analytics studio — a visual canvas where anyone can
            shape, blend, and model data without writing code, at a speed Alteryx can't touch.
          </p>

          <ul className="v-login-features">
            {FEATURES.map((f) => (
              <li key={f.title}>
                <span className="v-login-feat-ico">
                  <Icon name={f.icon} size={16} />
                </span>
                <div>
                  <b>{f.title}</b>
                  <span>{f.desc}</span>
                </div>
              </li>
            ))}
          </ul>
        </div>

        <div className="v-login-brandfoot">
          <span className="v-login-tag">Live beautiful</span>
          <span className="v-login-sec">
            <Icon name="ShieldCheck" size={13} /> SSO · role-based access · encrypted in transit &amp; at rest
          </span>
        </div>
      </section>

      {/* ---------------- auth card ---------------- */}
      <section className="v-login-formwrap">
        <form className="v-login-card" onSubmit={onSubmit}>
          <div className="v-login-card-head">
            <span className="v-login-mark">
              <Icon name="Zap" size={16} strokeWidth={2.4} />
            </span>
            <h2>Sign in to Velocity</h2>
            <p>Use your D'Decor workspace account</p>
          </div>

          <div className="v-sso-row">
            <button type="button" className="v-sso" onClick={() => ssoSignIn('microsoft')} disabled={busy || locked}>
              <MicrosoftMark />
              Microsoft 365
            </button>
          </div>

          <div className="v-login-or">
            <span>or continue with email</span>
          </div>

          <label className="v-login-field">
            <span className="v-login-lbl">Work email</span>
            <div className="v-login-inputwrap">
              <Icon name="Mail" size={15} className="v-login-input-ico" />
              <input
                type="email"
                autoComplete="username"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (error) clearError();
                }}
                placeholder="you@ddecor.com"
                spellCheck={false}
                required
              />
            </div>
          </label>

          <label className="v-login-field">
            <span className="v-login-lbl">
              Password
              <a className="v-login-forgot" href="#" onClick={(e) => e.preventDefault()}>
                Forgot?
              </a>
            </span>
            <div className="v-login-inputwrap">
              <Icon name="Lock" size={15} className="v-login-input-ico" />
              <input
                ref={pwRef}
                type={show ? 'text' : 'password'}
                autoComplete="current-password"
                value={password}
                onChange={(e) => {
                  setPassword(e.target.value);
                  if (error) clearError();
                }}
                onKeyUp={onKeyEvt}
                onKeyDown={onKeyEvt}
                placeholder="Your workspace password"
                required
              />
              <button type="button" className="v-login-eye" onClick={() => setShow((s) => !s)} tabIndex={-1} aria-label={show ? 'Hide password' : 'Show password'}>
                <Icon name={show ? 'EyeOff' : 'Eye'} size={15} />
              </button>
            </div>

            {password && (
              <div className="v-strength">
                <div className={`v-strength-bars s${strength.score}`}>
                  {[0, 1, 2, 3].map((i) => (
                    <span key={i} className={i < strength.score ? 'on' : ''} />
                  ))}
                </div>
                <span className="v-strength-label">{strength.label}</span>
              </div>
            )}
            {caps && (
              <span className="v-login-caps">
                <Icon name="ArrowBigUp" size={12} /> Caps Lock is on
              </span>
            )}
          </label>

          <div className="v-login-row">
            <label className="v-login-remember">
              <input type="checkbox" checked={remember} onChange={(e) => setRemember(e.target.checked)} />
              <span className="v-login-check">{remember && <Icon name="Check" size={11} />}</span>
              Trust this device for 8 hours
            </label>
          </div>

          {error && (
            <div className="v-login-error">
              <Icon name="ShieldAlert" size={14} />
              <span>{error}</span>
            </div>
          )}
          <button type="submit" className="v-login-submit" disabled={busy || locked}>
            {busy ? (
              <>
                <Icon name="LoaderCircle" size={16} className="spin" /> Verifying…
              </>
            ) : locked ? (
              <>
                <Icon name="Lock" size={15} /> Locked · {cooldown}s
              </>
            ) : (
              <>
                Sign in <Icon name="ArrowRight" size={16} />
              </>
            )}
          </button>

          <p className="v-login-hint">
            <Icon name="ShieldCheck" size={12} /> Sign in with the account your administrator created, or use Microsoft 365.
          </p>
        </form>

        <footer className="v-login-legal">
          <span>© {2026} D'Decor Home Fabrics · Velocity</span>
          <span className="v-login-legal-links">
            <a href="#" onClick={(e) => e.preventDefault()}>Privacy</a>
            <a href="#" onClick={(e) => e.preventDefault()}>Security</a>
            <a href="#" onClick={(e) => e.preventDefault()}>Terms</a>
          </span>
        </footer>
      </section>
    </div>
  );
}

function MicrosoftMark() {
  return (
    <svg width="15" height="15" viewBox="0 0 21 21" aria-hidden>
      <rect x="1" y="1" width="9" height="9" fill="#f25022" />
      <rect x="11" y="1" width="9" height="9" fill="#7fba00" />
      <rect x="1" y="11" width="9" height="9" fill="#00a4ef" />
      <rect x="11" y="11" width="9" height="9" fill="#ffb900" />
    </svg>
  );
}
