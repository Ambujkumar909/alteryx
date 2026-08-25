# Velocity - start the full DEV stack in Docker (WSL2 / Ubuntu).
#
#   .\start-docker.ps1
#   UI  -> http://127.0.0.1:5273     engine -> http://127.0.0.1:8068
#
# Sign in as admin@ddecor.com / change-Me!  (forced password change on first use)
#
# Why the keep-alive below: WSL tears the VM down once no process is attached to
# the distro, which takes the Docker daemon and every container with it -- the
# next request then cold-starts everything. Neither `vmIdleTimeout` nor
# `networkingMode=mirrored` in .wslconfig fixed this on this host (mirrored mode
# actively broke the Windows-side port bindings). Holding one process open does.
#
# Use 127.0.0.1, NOT localhost: Windows resolves localhost to ::1 first and IPv6
# loopback does not forward into WSL.

$ErrorActionPreference = 'Stop'
$root    = $PSScriptRoot
$distro  = 'Ubuntu'
$compose = 'docker compose -f docker-compose.dev.yml'
# C:\Dev\alteryx  ->  /mnt/c/Dev/alteryx
$projDir = '/mnt/' + $root.Substring(0,1).ToLower() + $root.Substring(2).Replace('\','/')

# --- keep the WSL VM alive for as long as this shell's child process lives ---
$existing = Get-CimInstance Win32_Process -Filter "Name='wsl.exe'" -ErrorAction SilentlyContinue |
            Where-Object { $_.CommandLine -match 'sleep infinity' }
if (-not $existing) {
  $ka = Start-Process wsl -ArgumentList '-d',$distro,'-u','root','--','sleep','infinity' -WindowStyle Hidden -PassThru
  Write-Host "  keep-alive started (pid $($ka.Id)) - closing it lets WSL sleep and the stack cold-start"
  Start-Sleep -Seconds 4
} else {
  Write-Host '  keep-alive already running'
}

Write-Host '  bringing up api + db + web ...'
wsl -d $distro -u root -- sh -c "cd $projDir && $compose up -d"

foreach ($i in 1..30) {
  Start-Sleep -Seconds 5
  $a = try { (Invoke-WebRequest 'http://127.0.0.1:8068/health' -UseBasicParsing -TimeoutSec 4).StatusCode } catch { 0 }
  $w = try { (Invoke-WebRequest 'http://127.0.0.1:5273/'       -UseBasicParsing -TimeoutSec 4).StatusCode } catch { 0 }
  if ($a -eq 200 -and $w -eq 200) { Write-Host "  ready in $($i*5)s"; break }
  if ($i -eq 30) { Write-Host '  [WARN] not ready yet - check: wsl -d Ubuntu -u root -- docker compose -f docker-compose.dev.yml logs' }
}

Write-Host ''
Write-Host '  UI      -> http://127.0.0.1:5273'
Write-Host '  engine  -> http://127.0.0.1:8068'
Write-Host '  sign in -> admin@ddecor.com / change-Me!   (you must set a real password)'
Write-Host ''
Write-Host '  stop:  wsl -d Ubuntu -u root -- sh -c "cd /mnt/c/Dev/alteryx && docker compose -f docker-compose.dev.yml down"'
