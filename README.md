# Velocity

**A browser-based visual analytics platform.** Drag tools onto a canvas, wire them into a pipeline, and run it — no code. Velocity is built as a modern, web-native alternative to Alteryx Designer: the same tool-and-canvas mental model, backed by a columnar SQL engine instead of a desktop runtime.

![tools](https://img.shields.io/badge/tools-157_in_ribbon-7c3aed) ![runnable](https://img.shields.io/badge/live_engine_tools-93-7c3aed) ![engine](https://img.shields.io/badge/engine-DuckDB-fff100) ![backend](https://img.shields.io/badge/backend-FastAPI-009688) ![frontend](https://img.shields.io/badge/frontend-React_+_Vite-61dafb)

---

## How it works

The core design decision is **zero-materialization compilation**: a workflow is not executed tool-by-tool. The engine walks the canvas graph and compiles the entire chain into **one fused DuckDB SQL query**, so a 12-tool pipeline runs at the speed of a single query and intermediate results never hit disk.

```
React canvas ──workflow JSON──▶ FastAPI ──compile──▶ fused SQL ──▶ DuckDB ──▶ Arrow ──▶ preview / profile / report
```

- **Storage**: every uploaded file (CSV / Excel / JSON / Parquet) is ingested once into Parquet; the raw file is kept so Excel sheets and read options can be re-parsed on demand.
- **Concurrency**: each request gets its own in-memory DuckDB connection (memory-capped, spill-to-disk) — no shared file locks, verified under 16-way parallel load with zero errors.
- **Global operations that don't fit streaming SQL** (connected components, remote In-DB pushdown, ML model training) are materialized by dedicated registrars and exposed to the compiler as temp views.
- **Type-aware compilation**: a schema probe lets tools like Data Cleansing and Auto Field make per-column decisions (numeric columns keep their type; leading-zero codes stay text).

## Tool categories

| Category | Highlights |
|---|---|
| **In/Out** | Streamed uploads with progress, content-sniffed ingestion (ERP "xls" that are really TSV/HTML), multi-sheet Excel with instant sheet metadata, database import/export, S3/MinIO, Delta Lake, REST, Directory |
| **Preparation** | Filter, Formula (VEL expression language), Data Cleansing (Alteryx-parity punctuation/casing/null handling), Sample, Tile, Auto Field, Multi-Row Formula, Generate Rows, Imputation… |
| **Join** | Join, Join Multiple (full-outer / by-position), Union, Find Replace (lookup with whole-word + first/all occurrence semantics), Append Fields, Fuzzy Match, Make Group (union-find connected components) |
| **Parse** | Text to Columns, RegEx, JSON/XML Parse, DateTime (bidirectional, format-safe), Fixed Width |
| **Transform** | Summarize, Cross Tab, Transpose, Arrange (aligned column sets), Running Total, Weighted Avg… |
| **Data Quality** | Null/Range/Pattern checks, Unique Key, Validate — blank-vs-null aware |
| **In-Database** | True SQL pushdown: the In-DB chain compiles to remote SQL and executes on Postgres/MySQL/SQL Server; In-DB write is a remote CTAS (zero data movement) |
| **Reporting** | Snippet model (Table, Text with `[Field]` substitution, Chart, Layout, Header/Footer) → Render to HTML or **PDF** (WeasyPrint, charts included), **grouped reports** (one document per group), **mail merge** (one email per group with personalized subject and PDF/HTML attachment, dry-run preview, send cap) |
| **Charts** | 23 SVG chart types from one server-side engine — the preview and the rendered report are guaranteed identical |
| **Data Investigation** | Field Summary, Frequency, Contingency (with χ²), Correlation, Association, Histogram, Distribution |
| **Predictive + Time Series** | Linear/Logistic Regression, Decision Tree, Forest, Boosted (sklearn), Score (`Score_<class>` columns), Cross-Validation, Model Comparison; ETS & ARIMA (auto order by AICc), TS Forecast with confidence intervals, TS Compare (ME/RMSE/MAE/MAPE/MASE) |

## Getting started

**Backend** (Docker):

```bash
docker compose up -d --build api        # engine on http://localhost:8000
```

**Frontend** (dev):

```bash
cd frontend
npm install
npm run dev                              # UI on http://localhost:5273
```

The frontend auto-detects the engine at `localhost:8000` (override with `VITE_API_URL`). Without the engine it falls back to a limited in-browser mode.

**Optional services** (profiles in `docker-compose.yml`): `minio` (S3-compatible object store), `postgres`.

To try database tools against a local Postgres, copy `backend/scripts/pg.env.example` to `pg.env`, fill in credentials (git-ignored), and run `backend/scripts/seed_pg.py` to seed demo tables.

## Repository layout

```
backend/
  app/
    main.py         # FastAPI endpoints, ingestion, materializers (views / groups / In-DB / ML)
    engine.py       # the compiler: workflow graph -> one fused DuckDB SQL query
    vel.py          # VEL expression language -> SQL (portable mode for remote DBs)
    charts.py       # 23-type SVG chart engine (preview == report)
    report.py       # snippet builder, grouped rendering, [Field] substitution
    predictive.py   # sklearn / statsmodels training, scoring, forecasting
    connectors.py   # Postgres / MySQL / SQL Server via SQLAlchemy + connectorx
    udfs.py         # Python UDFs registered into DuckDB (xml_to_json, title_case, …)
  scripts/          # local DB seeding helpers
frontend/
  src/
    shared/         # tool registry, workflow store (Zustand), API client
    modules/        # canvas, ribbon, config panels, preview grid
docs/               # tool references and connector notes
```

## Engineering notes

- **Excel at scale**: sheet selection reads row counts from the xlsx zip structure (~2 ms) instead of parsing every sheet — a 12-sheet, 2.5M-row workbook ingests ~3.7× faster end-to-end. The xlsx format itself caps at 1,048,576 rows/sheet; CSV has no practical ceiling (12M rows / 1.4 GB ≈ 42 s).
- **Trained models are cached** by a hash of upstream SQL + data fingerprints + config — re-running a workflow reuses the model (5 s → 0.2 s on a 93k-row forest).
- **Every value-producing tool is tested against independent ground truth** (pandas / numpy / statsmodels / manual math), plus adversarial inputs — ~1,700 assertions across the test suites.

## Author

**Ambuj Kumar** ([@Ambujkumar909](https://github.com/Ambujkumar909))
