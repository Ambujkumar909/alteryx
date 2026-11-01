# Alteryx parity suite

Behavioural tests that pin Velocity's tools to Alteryx Designer's documented
semantics. Every assertion encodes a rule from `help.alteryx.com` or from the
D'Decor `.yxmd` workflows in `smple_workflow/`, so a failure is a real parity
gap rather than a style difference.

## Running

The engine must be up (`docker compose up -d api`), then:

```bash
python backend/tests/test_core.py      #  83 cases — the 15 core data tools
python backend/tests/test_report.py    #  35 cases — Arrange + the reporting chain
python backend/tests/test_e2e_sm.py    #  32 cases — imports and runs a real .yxmd
python backend/tests/test_importer.py  # 164 cases — .yxmd importer robustness
python backend/tests/test_table_pdf.py #  63 cases — table styling, page setup, Directory, Output
python backend/tests/test_richtext.py  # 124 cases — RTF, images, header/footer, layout
python backend/tests/test_macros.py    #  28 cases — .yxmc import, standard + batch macros
python backend/tests/verify_real_data.py  # REAL 55MB production workbook, all 134,460 cells
python backend/tests/verify_real_sm.py    # REAL SM mapping workbooks incl. 77k-row lookup
python backend/tests/verify_all_stages.py # EVERY stage of 1 Click Performa, 1,001,415 cells
python backend/tests/verify_performa_all_tools.py # EVERY enabled tool of Performa, per-node chain of custody
python backend/tests/verify_degrowth_email.py     # EVERY enabled tool of Degrowth + email on seed data
python backend/tests/test_security.py             # 307 cases — auth, RBAC, RLS, sessions, audit
python backend/tests/test_yxdb_engine.py          #   5 cases — .yxdb upload + export, read back by Alteryx
```

Local (no engine; needs `pip install duckdb tzdata`, run from the repo root):

```bash
python backend/tests/test_functions.py        # 360 formula-function cases — every Alteryx help-page example
python backend/tests/test_functions.py --make-truth  # writes alteryx_truth/functions_truth.yxmd: run it
                                              # once in Designer, then test_functions also checks
                                              # every case against REAL Alteryx output
python backend/tests/test_workflow_config.py  #   8 cases — constants, record limit, disable Browse/Output
python backend/tests/test_yxdb.py             # .yxdb read + write vs Alteryx's own PyYXDBReader (needs Designer)
```

## Security (user management + audit)

`test_security.py` (307 cases) exercises the whole identity surface against the
running engine + Postgres: password auth (argon2id) with lockout, JWT access +
rotating refresh tokens **with replay detection**, RBAC on every admin
endpoint, database-enforced **Row-Level Security** (dataset ownership, workflow
access, audit visibility — proven by real cross-user isolation, not just app
checks), the account lifecycle (create/disable/role/reset), the must-change
gate, a wide **injection battery** (SQLi/XSS/control chars — the users and
audit tables must survive intact), and the **tamper-evident audit hash chain**
including a real row mutation the verifier must catch. The suites authenticate
as the seeded admin via `harness.auth_headers()`; every `/api` call now
requires a signed-in user. Notes: the app connects to Postgres as a role that
**drops to a non-superuser (`velocity_app`) per statement**, because a
superuser bypasses RLS even under FORCE; the DB is exposed on `55432` in the
dev compose only so the tamper test can inject a mutation.

`verify_performa_all_tools.py` runs all ~55 enabled nodes of the real Performa
workflow and diffs each output against an independent Python recomputation of
that node's own inputs — join semantics (full outer by per-input keys), unique,
filter branches, arrange expansion, grouped tables, snippet passthrough, the
blockuntildone identity, and the disabled-tool refusals. Real-data findings it
caught: Alteryx **sorts every Join/Join Multiple output by the join fields**
(the engine now emits ORDER BY, fixing cross-run nondeterminism); Arrange grid
blanks (`[none]`) are **positional** NULL cells, not entries to skip (the
Overdue ageing bucket had been landing on the Outstanding row); and Join
Multiple accepts a **single input** (the Degrowth workflow wires exactly that).
`verify_degrowth_email.py` applies the same per-node verification to the
Degrowth and email workflows on a seed dataset that exercises both branches of
every filter (their real data files are not in the repo); its Email nodes are
only ever compiled — the send endpoint is never called.

## Real-data verification

`verify_real_data.py` runs the actual '1 Click Performa' workflow on the real
`Performa ALL CATs till 31st July'26` workbook (`Anupam Sir/`), recomputes all 45
Formula-137 expressions independently in Python from the raw Excel values, and
diffs every computed cell — 134,460 of them across 2,988 dealers. It also pins
the reference PDF's time-invariant figure (Full FY25 Sale = 1,561,635) and the
`Amar_Rest of Mah_…` filename pattern. Real-data findings fixed along the way:
Alteryx `Round(x, mult)` rounds to the nearest MULTIPLE (not decimal digits);
string literals are raw (backslash is a character); raw CR/CRLF inside any xlsx
string cell (headers **and** data) normalises to LF, because a conformant XML
parser applies line-ending normalisation to sharedStrings and Alteryx/Excel/
openpyxl all do — calamine alone keeps the raw bytes; blank cells are Null;
Excel formula-error cells (`#N/A`, `#REF!`, `#DIV/0!`, …) read as Null in
Alteryx — openpyxl surfaces the cached error text, so the ground-truth readers
normalise those to None; Join Multiple joins each input by its
own key field and exposes `Input_#N_<field>` names; a grouped Report Table emits
one record per group in the data plane.

`verify_all_stages.py` goes further: it verifies **every stage** of the real
workflow — ingest (298,800 cells positionally vs openpyxl), AutoField, Select
passthrough, all 45 Formula columns plus every passthrough cell, both Filter
branches by exact Cust-ID membership, Arrange (32,868 simulated rows), the
grouped Table's one-record-per-dealer contract, Summarize/Unique, the
Attachment-path formula on every row, the final email-gate filter as an exact
partition, and determinism (same stage run twice). 1,001,415 cell comparisons,
zero float-tolerance hits.

## Macros

A `.yxmd` records only a macro's **name**, never its body, so a `.yxmc` has to be
supplied alongside the workflow to be inlined:

```
File ▸ Import Alteryx workflow (.yxmd + .yxmc)…     (multi-select)
POST /api/import/yxmd   file=<workflow.yxmd>  macros=<a.yxmc>  macros=<b.yxmc>
```

A **standard** macro is spliced into the caller at import. A **batch** macro is
kept as a marker and expanded at run time — one copy of its body per control
value, with the parameter substituted, and the copies unioned (capped at 200
iterations). Without its `.yxmc` a macro stays a pass-through placeholder and the
issue names the file to supply.

`test_table_pdf.py` needs a directory the **engine** can see. Under Docker create it once:

```bash
docker compose exec -T api sh -c 'mkdir -p /data/veldir/sub && \
  printf "xxxxxxxxxx" > /data/veldir/a.xlsx && printf "yyyyyyyyyyyyyyyyyyyy" > /data/veldir/b.xls && \
  printf "z" > /data/veldir/c.txt && printf "wwwww" > /data/veldir/sub/d.xlsx'
```

Override with `VELOCITY_TESTDIR` when running the engine outside a container.

Each script exits non-zero if any case fails and prints, per failure, the
Alteryx rule being checked alongside the expected and actual values.

Override the engine location with `VELOCITY_API` (default `http://localhost:8000`).

## What each file covers

| File | Scope |
|---|---|
| `harness.py` | Fixture upload, a small workflow builder, and the result reporter |
| `test_core.py` | Input, Select, Filter, Sort, Unique, Summarize, Join, Join Multiple, Find Replace, Auto Field, Formula, Union, Block Until Done |
| `test_report.py` | Arrange, Transpose, Cross Tab, Report Text/Table/Layout, Render (incl. real PDF), Email |
| `test_e2e_sm.py` | Imports `SM File Cleaning Workflow …yxmd` through `/api/import/yxmd`, binds its four mapping workbooks to fixtures, and asserts the output of each stage |
| `test_importer.py` | Importer degradation, malformed/hostile documents, per-converter fidelity, anchor mapping, and execution of the imported graph |
| `test_table_pdf.py` | Report Table per-column config + style rules, Render page setup, Directory, Output Data |
| `test_richtext.py` | RTF runs + embedded images, `[Field:A]` substitution, header/footer page furniture, Layout named fields / section breaks / merge / combined mode |
| `test_macros.py` | `.yxmc` import, standard-macro splicing, batch-macro expansion and union |
| `registry_anchors.py` | Parses each tool's real anchor names out of `frontend/src/shared/registry.ts` |

## Anchor validity

`registry_anchors.py` reads the anchor names straight from the tool registry, and
the importer suite asserts that **every** anchor it emits is a port the tool
actually renders — on synthetic input and on all four real workflows.

This matters because an unknown anchor raises nothing. React Flow simply never
draws that connection: Alteryx writes a bare `Output` for Block Until Done's first
port, that resolved to a non-existent `output`, and one link vanished from the
canvas in silence. Anchors now fall back to a valid port per tool
(`filter→true`, `join→join`/`left`, `unique→unique`, `blockuntildone→one`).

The same suite also asserts every **toolId** the importer emits exists in the
frontend registry. An unregistered id is worse than a bad anchor: `ToolNode`
used to return `null` for it, the node mounted 0×0 with no handles, and React
Flow dropped every edge touching it — which is how the SM macro placeholder
lost both its links while every registered tool's anchors checked out.
`velocity.placeholder` is now a registered tool (In/Out ports, pass-through),
and `ToolNode` renders a placeholder-style fallback for any unknown id rather
than returning `null`, so a node can never silently vanish from the canvas.

## The Run button — /api/run/graph

The Run button executes the WHOLE workflow on the engine via a streamed
NDJSON endpoint (`test_run_graph.py`, 12 cases): one event per node in
topological order, DISABLED tools skipped exactly as Alteryx skips them,
everything downstream of a failed node skipped instead of cascade-errored,
and each node MATERIALISED once as a temp table so a 127-node chain costs the
sum of its nodes, not a recompile of every prefix (the real Performa run went
from 176s to ~9s engine-side; the in-browser engine is only used for
Text Input workflows, whose rows live in the page).

## Import layout spacing

Velocity draws a tool as a 176×69 card while Alteryx paints a ~30px icon, so
raw Designer coordinates overlap the cards. The importer scales every position
by **(3.0, 1.5)** — sized frames (containers, comments) scale with it, so
alignment and containment are preserved — and the rare pair Designer stacked
nearly on top of each other is nudged straight down until clear. The importer
suite asserts no two tool cards overlap or touch (≥16px gap) on all four
sample workflows.

## Tool containers

An Alteryx Tool Container is a sized **frame** that groups tools, not a tool in
the flow — it imports with its width/height, colours and caption and renders
behind the tools it surrounds. A container marked **Disabled** switches every tool
inside it off; those are imported switched off and the engine refuses to compile
them, because Alteryx does not run them and neither should Velocity.

## Table style-rule precedence

Style rules are merged in Alteryx's documented order, lowest priority first:

| | Level |
|---|---|
| 1 | Default table settings (the stylesheet) |
| 2 | Per-column configuration |
| 3 | Row rule — basic styles |
| 4 | Column rule — basic styles |
| 5 | Row rule — basic styles + *override column rules* |
| 6 | Row rule — formula style |
| 7 | Column rule — formula style |
| 8 | Row rule — formula style + *override column rules* |

Declarations are emitted in ascending order so the highest-priority one wins in CSS.

## Known limitation: Directory paths under Docker

The engine scans paths **as the engine sees them**. In the default Docker
deployment that is the container filesystem, so a Windows host path carried over
from a `.yxmd` (`C:\Users\…\OneDrive\…`) is not reachable and returns
*"Path not accessible from engine"*. Imported Directory nodes must be repointed at
a path mounted into the container. This is pinned by a test so it cannot regress
silently into a confusing failure.

## The importer's governing rule

**An import degrades, it never collapses.** A tool the importer cannot translate
becomes a `velocity.placeholder` that keeps its edges — so the graph stays whole,
every other branch still compiles, and a placeholder with an input passes records
straight through. Dropping the node instead would delete its edges too and orphan
everything downstream, turning one unsupported step into a dead half-workflow.

Node retention across the four sample workflows is 232/232 (100%); 99.6% translate
to a native Velocity tool. The one remaining placeholder is the SM workflow's
`SM_Excel_Fixer` batch macro, whose `.yxmc` is not in this repository — supply it
and it is inlined and executed like any other. (Alteryx's stock **Header** macro is recognised by its
control parameters and imports as a native Header/Footer tool instead.)

## Binding an imported workflow

`File ▸ Import Alteryx workflow (.yxmd)…` opens the workflow and then a binding
panel: every Input, Directory and header logo that pointed at a path on the
Designer machine is listed with its original file name and its own **Browse…**
button. The workflow only loads onto the canvas when the user confirms, so a
half-bound import never silently replaces what is already there.

## Email safety

Every Email case runs with `dryRun: true`. The endpoint composes the outbox and
returns a preview **before** opening an SMTP session, and no SMTP host is
configured in the fixtures — the suite cannot send mail.
