# Velocity — Status

_Last verified: 2026-07-21_

## Milestone F0 — Frontend workbench (COMPLETE & VERIFIED)

The "god-mode" frontend is built, running, and verified end-to-end against
**real D'Decor data**.

### Verified
- `npm run build` — clean (1,782 modules, 284 KB gzip). ✅
- `tsc -b --noEmit` — zero errors under `strict`. ✅
- App boots at `http://localhost:5273`, **zero console errors**. ✅
- Secure login → workbench gate works (session in `sessionStorage`, 8h TTL). ✅
- Seed workflow executes on the **real 9,800-row Superstore dataset**:
  Input (9.8k) → Filter (West) → Formula → Summarize (17 sub-categories) →
  Sort → Browse — every node `done`, correct row counts, peak ~49M rows/s
  reported by the streaming telemetry. ✅

### Shipped
| Area | Detail |
|------|--------|
| Design system | D'Decor brand tokens — warm charcoal + champagne-gold dark workbench; cream (`#F7F5F2`) light face for auth. Fraunces (display) · Inter (UI) · JetBrains Mono (data). System colors from the brand guide. |
| Login | D'Decor-branded, SSO (Microsoft 365 / Google), password strength meter, Caps-Lock detection, show/hide, client rate-limiting + lockout, no password ever stored. |
| Canvas | React Flow DAG editor — custom node cards, typed anchor ports, validation, minimap, animated **data-flow streaks** + progress rings during runs, drag/drop from ribbon. |
| Tool ribbon | All 17 categories, 124 tool tiles, draggable + double-click-to-drop, "live engine" markers. |
| Config panel | Auto-rendered from tool metadata; live upstream schema; column pickers, VEL expression editor (validation + 60+ function palette), aggregation builder, switches. |
| Results | Virtualized data grid (TanStack Virtual) with per-column type badges + null/distinct mini-profiles; Profile tab (histograms / top-K); Messages log. |
| Engine | Real in-browser streaming engine: topological order, per-node telemetry, content preview via lazy materialization, ~30 tools with real transforms. |
| VEL | Tokenizer → Pratt parser → evaluator; `[Column]` refs, `IF/THEN/ELSEIF/ELSE/ENDIF`, `IIF`, 60+ functions. |
| Command palette | ⌘K fuzzy search over all tools + actions, keyboard nav. |
| Real data | Superstore (9,800) + Apple pricing (6,000) converted to typed JSON, preloaded at boot. |

## Next
- Backend modular monolith (engine/tools/workflows/execution/catalog/ai/identity)
  per `CLAUDE.md`; wire the real identity module (JWT + argon2id + TOTP) behind
  the existing login UI; replace the client engine's `execute()` with the API.
