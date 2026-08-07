# Architecture Decision Records

## ADR-001 — Frontend first, with a real client-side engine
**Context:** The user asked to "turn god mode on for the frontend." The full
backend is a large build; the frontend must be demonstrable and addictive now.
**Decision:** Build the complete React frontend and back it with a genuine
in-browser streaming execution engine (topo-sort, per-node telemetry, lazy
preview materialization) rather than mocks. The engine is isolated behind
`shared/engine.ts` so its `execute`/`materialize` calls can be swapped for the
real backend API without touching UI.
**Consequences:** The app runs standalone end-to-end (drag → wire → configure →
run → live results) and doubles as the contract the backend must satisfy.

## ADR-002 — D'Decor brand alignment (two faces, one system)
**Context:** `image.png` + `icon-*.png` reveal the client is **D'Decor**
("Live beautiful") — warm cream `#F7F5F2` + black, elegant serif wordmark,
system colors Success `#19B924` / Error `#B93E19` / Alert `#B99919`.
**Decision:** One token system, two faces:
- **Cream light face** for auth/marketing surfaces (login) — matches the guide
  exactly, Fraunces serif, gold accent.
- **Warm-charcoal dark face** for the workbench — the brand's "Surface dark"
  option, with a champagne-gold accent gradient replacing the initial
  violet/cyan. Dark is correct for a long-session pro node editor and reads as
  premium ("dark velvet + gold").
**Consequences:** Distinctive, on-brand, not a templated default; category colors
were re-tuned to warm jewel tones so the whole palette reads as one system.

## ADR-003 — Frontend security posture
**Context:** "World-class security" was required, but there is no backend yet.
**Decision:** Enforce real client-side protections now and wire the flows the
identity module will own: no password stored/logged/kept in state after use;
session token in `sessionStorage` (not `localStorage`) with hard expiry;
client rate-limiting + progressive lockout; password-strength scoring;
SSO (OIDC) and TOTP 2FA affordances bound to the future identity module
(JWT + argon2id).
**Consequences:** The login is genuinely defensive today and drop-in ready for
the backend without UI rework.

## ADR-004 — Real datasets bundled as typed JSON
**Context:** The `datasets/` folder holds the user's real data (Superstore,
Apple pricing, …); the browser cannot read arbitrary disk paths.
**Decision:** Convert the two most relevant sets to clean, typed JSON in
`public/data/`, preload them into an in-memory store at boot (during login), and
serve them synchronously to the engine's Input tool. Synthetic generators remain
as fallbacks.
**Consequences:** "Input Data → Superstore" returns the real 9,800 rows;
verified computing correctly through the seed pipeline.
