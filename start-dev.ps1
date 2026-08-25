# Velocity — local Windows dev launcher (no Docker).
#
# Prereqs already provisioned on this machine:
#   * PostgreSQL 16 service on 5432 with role+db 'velocity' (see docs/dev-windows.md)
#   * backend\.venv built on Python 3.12 (pinned wheels predate 3.14)
#   * frontend\node_modules installed
#
# Engine -> http://127.0.0.1:8068      UI -> http://localhost:5273
# The UI finds the engine via frontend\.env.local (VITE_API_URL).

$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot

# Corporate TLS interception: npm/node must trust the Windows cert store,
# otherwise every registry fetch dies with UNABLE_TO_GET_ISSUER_CERT_LOCALLY.
$env:NODE_OPTIONS = '--use-system-ca'

# --- engine (FastAPI + DuckDB) ---
$env:VELOCITY_DEV            = '1'
$env:VELOCITY_DATA           = Join-Path $root 'backend\app\data'
$env:VELOCITY_DB_URL         = 'postgresql://velocity:velocity@127.0.0.1:5432/velocity'
$env:VELOCITY_LOGIN_RATE     = '500'   # dev: the security suite does many logins
$env:VELOCITY_ADMIN_EMAIL    = 'admin@ddecor.com'
$env:VELOCITY_ADMIN_PASSWORD = 'change-Me!'   # seeded once; must_change forces a reset

$py = Join-Path $root 'backend\.venv\Scripts\python.exe'
if (-not (Test-Path $py)) { throw "venv missing: $py  (py -3.12 -m venv backend\.venv)" }

$pg = Get-Service postgresql-x64-16 -ErrorAction SilentlyContinue
if ($pg -and $pg.Status -ne 'Running') { Write-Host '  starting PostgreSQL...'; Start-Service $pg.Name }

# No --reload: VELOCITY_DATA lives at backend\app\data, inside the watched tree,
# so uploading a dataset would restart the engine mid-run. Restart manually after
# editing backend code.
Write-Host '  engine  -> http://127.0.0.1:8068'
Start-Process -FilePath $py `
  -ArgumentList '-m','uvicorn','app.main:app','--host','127.0.0.1','--port','8068' `
  -WorkingDirectory (Join-Path $root 'backend')

Write-Host '  UI      -> http://localhost:5273'
Start-Process -FilePath 'npm.cmd' -ArgumentList 'run','dev' `
  -WorkingDirectory (Join-Path $root 'frontend')

Write-Host ''
Write-Host '  Velocity is starting. Sign in as admin@ddecor.com / change-Me!'
Write-Host '  (you will be forced to set a real password on first login)'
