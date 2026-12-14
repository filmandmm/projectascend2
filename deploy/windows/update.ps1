<#
Project ASCEND 2 - Self-Verifying Updater with Automatic Rollback (Windows PowerShell 5.1)
Flow:
1. Pause ASCEND2 Research & stop ASCEND2 App cleanly
2. Take verified online SQLite backup
3. Record current Git SHA & pull main
4. Run pytest + policy diff + shadow compare
5. Restart supervised tasks & verify live HTTP /api/health
6. Automatically roll back Git SHA & restore service if ANY step fails
#>
param(
    [string]$InstallDir = "C:\ProjectAscend2",
    [int]$Port = 8766
)

$ErrorActionPreference = "Stop"
$AppDir = Join-Path $InstallDir "app"
$Vpy = Join-Path $InstallDir "venv\Scripts\python.exe"
$EnvFile = Join-Path $InstallDir "keys\ascend.env"
$env:ASCEND_ENV_FILE = $EnvFile

function Say([string]$m) { Write-Host "`n==> $m" -ForegroundColor Cyan }

if (-not (Test-Path $Vpy)) { Write-Host "Not installed at $InstallDir" -ForegroundColor Red; exit 1 }

Push-Location $AppDir
$prevSha = (git rev-parse HEAD).Trim()
$didPull = $false

function Rollback([string]$reason) {
    Write-Host "`nUPDATE FAILED: $reason" -ForegroundColor Red
    if ($didPull -and $prevSha) {
        Write-Host "Rolling back repository to $prevSha..." -ForegroundColor Yellow
        git reset --hard $prevSha | Out-Null
    }
    try { Enable-ScheduledTask -TaskName "ASCEND2 Research" -ErrorAction SilentlyContinue | Out-Null } catch {}
    try { Enable-ScheduledTask -TaskName "ASCEND2 Watchdog" -ErrorAction SilentlyContinue | Out-Null } catch {}
    try { Start-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue | Out-Null } catch {}
    try { & $Vpy -m ascend2 snapshot | Out-Null } catch {}
    Pop-Location
    exit 1
}

try {
    Say "1/6 Pausing scheduled tasks cleanly"
    if (Get-ScheduledTask -TaskName "ASCEND2 Watchdog" -ErrorAction SilentlyContinue) {
        Disable-ScheduledTask -TaskName "ASCEND2 Watchdog" | Out-Null
        Stop-ScheduledTask -TaskName "ASCEND2 Watchdog" -ErrorAction SilentlyContinue
    }
    if (Get-ScheduledTask -TaskName "ASCEND2 Research" -ErrorAction SilentlyContinue) {
        Disable-ScheduledTask -TaskName "ASCEND2 Research" | Out-Null
        Stop-ScheduledTask -TaskName "ASCEND2 Research" -ErrorAction SilentlyContinue
    }
    if (Get-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue) {
        Stop-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue
    }
    $supProcs = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "ProjectAscend2\\app\\deploy\\windows\\run_app\.ps1" }
    foreach ($p in $supProcs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    $appProcs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "ascend2 serve" }
    foreach ($p in $appProcs) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }

    Say "2/6 Taking verified online SQLite backup"
    & $Vpy -m ascend2 backup --verify
    if ($LASTEXITCODE -ne 0) { Rollback "Pre-update SQLite backup failed verification." }

    Say "3/6 Pulling latest verified main branch"
    git pull --ff-only
    if ($LASTEXITCODE -ne 0) { Rollback "git pull --ff-only failed." }
    $didPull = $true

    Say "4/6 Updating dependencies and running tests + policy diff + shadow compare"
    & $Vpy -m pip install -r requirements.txt -q
    if ($LASTEXITCODE -ne 0) { Rollback "pip install failed." }
    # Isolate pytest from production keys\ascend.env
    $savedEnvFile = $env:ASCEND_ENV_FILE
    $env:ASCEND_ENV_FILE = ""
    try {
        & $Vpy -m pytest -q
        $pytestRc = $LASTEXITCODE
    } finally {
        $env:ASCEND_ENV_FILE = $savedEnvFile
    }
    if ($pytestRc -ne 0) { Rollback "Automated test suite failed after update." }
    & $Vpy -m ascend2 policy diff
    if ($LASTEXITCODE -ne 0) { Rollback "policy diff failed." }
    & $Vpy -m ascend2 shadow compare | Out-Null
    if ($LASTEXITCODE -ne 0) { Rollback "shadow compare failed." }

    Say "5/6 Re-evaluating stored postings and restarting supervised services"
    & $Vpy -m ascend2 evaluate
    if ($LASTEXITCODE -ne 0) { Rollback "Re-evaluation failed." }
    if (Get-ScheduledTask -TaskName "ASCEND2 Research" -ErrorAction SilentlyContinue) {
        Enable-ScheduledTask -TaskName "ASCEND2 Research" | Out-Null
    }
    if (Get-ScheduledTask -TaskName "ASCEND2 Watchdog" -ErrorAction SilentlyContinue) {
        Enable-ScheduledTask -TaskName "ASCEND2 Watchdog" | Out-Null
    }
    if (Get-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue) {
        Start-ScheduledTask -TaskName "ASCEND2 App"
    }

    Say "6/6 Verifying live HTTP health and publishing status_snapshot.json"
    $ok = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 5
            if ($resp.status -eq "ok") { $ok = $true; break }
        } catch {}
    }
    if (-not $ok) { Rollback "Live HTTP health check failed on port $Port." }
    & $Vpy -m ascend2 snapshot | Out-Null
    Write-Host "`nUPDATE VERIFIED & LIVE on http://127.0.0.1:$Port" -ForegroundColor Green
} finally {
    Pop-Location
}
