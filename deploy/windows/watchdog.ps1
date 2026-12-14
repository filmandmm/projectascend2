<#
Project ASCEND 2 - Live Website Watchdog (Windows PowerShell 5.1)
Runs every 5 minutes via Windows Task Scheduler (ASCEND2 Watchdog) to ensure:
1. Local dashboard (http://127.0.0.1:$Port/api/health) is up and responsive; auto-restarts if unhealthy.
2. Tailscale Serve mapping (https://<pc>.<tailnet>.ts.net:$Port -> 127.0.0.1:$Port) stays intact.
3. Optional cloud mirror URL (ASCEND_CLOUD_HEALTH_URL in keys/ascend.env) is checked and stays warm.
#>
param(
    [string]$InstallDir = "C:\ProjectAscend2",
    [int]$Port = 8766
)

$ErrorActionPreference = "Continue"
$LogFile = Join-Path $InstallDir "logs\watchdog.log"
$EnvFile = Join-Path $InstallDir "keys\ascend.env"
$RunApp = Join-Path $InstallDir "app\deploy\windows\run_app.ps1"
New-Item -ItemType Directory -Force -Path (Split-Path $LogFile) | Out-Null

# Rotate watchdog log if > 5 MB
if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 5MB)) {
    $bak = "$LogFile.prev"
    if (Test-Path $bak) { Remove-Item -Force $bak -ErrorAction SilentlyContinue }
    Move-Item -Force $LogFile $bak -ErrorAction SilentlyContinue
}

function Log([string]$msg) {
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    Add-Content -Path $LogFile -Value "[$ts] $msg"
}

function Test-LocalHealth([int]$p) {
    for ($i = 0; $i -lt 2; $i++) {
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$p/api/health" -TimeoutSec 6
            if ($resp.status -eq "ok") { return $true }
        } catch {}
        Start-Sleep -Seconds 2
    }
    return $false
}

# 1. Verify local ASCEND 2 server is healthy; self-heal if down or hung
if (-not (Test-LocalHealth -p $Port)) {
    Log "WARN local health check failed on port $Port; restarting ASCEND2 App"
    try { Stop-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue } catch {}
    $procs = Get-CimInstance Win32_Process -Filter "Name='python.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "ascend2 serve" }
    foreach ($proc in $procs) { Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue }
    $psProcs = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -match "ProjectAscend2\\app\\deploy\\windows\\run_app\.ps1" }
    foreach ($proc in $psProcs) { Stop-Process -Id $proc.ProcessId -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2

    if (Get-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue) {
        Start-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue
    } elseif (Test-Path $RunApp) {
        Start-Process -FilePath "powershell.exe" -ArgumentList "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunApp`" -InstallDir `"$InstallDir`" -Port $Port" -WindowStyle Hidden
    }

    $recovered = $false
    for ($j = 0; $j -lt 15; $j++) {
        Start-Sleep -Seconds 2
        if (Test-LocalHealth -p $Port) { $recovered = $true; break }
    }
    if ($recovered) {
        Log "RECOVERED local server healthy on http://127.0.0.1:$Port"
    } else {
        Log "ERROR local server still unhealthy after restart attempt"
    }
}

# 2. Verify Tailscale Serve mapping for port $Port (non-destructive to port 443 / 8765)
$ts = Join-Path $env:ProgramFiles "Tailscale\tailscale.exe"
if (Test-Path $ts) {
    try {
        $st = & $ts status --json 2>$null | Out-String | ConvertFrom-Json
        if ($st -and $st.BackendState -eq "Running") {
            $serveOut = (& $ts serve status 2>&1) | Out-String
            if ($serveOut -notmatch "127\.0\.0\.1:$Port\b") {
                & $ts serve --bg --https=$Port "http://127.0.0.1:$Port" 2>&1 | Out-Null
                Log "RESTORED Tailscale Serve HTTPS :$Port -> http://127.0.0.1:$Port"
            }
        }
    } catch {
        Log "WARN Tailscale check error: $($_.Exception.Message)"
    }
}

# 3. Optional cloud mirror health check (configured via ASCEND_CLOUD_HEALTH_URL in keys/ascend.env)
$cloudUrl = ""
if (Test-Path $EnvFile) {
    foreach ($line in (Get-Content -LiteralPath $EnvFile -Encoding UTF8 -ErrorAction SilentlyContinue)) {
        if ($line -match '^\s*ASCEND_CLOUD_HEALTH_URL\s*=\s*(.+)$') {
            $cloudUrl = $Matches[1].Trim().Trim('"').Trim("'")
            break
        }
    }
}
if ($cloudUrl) {
    try {
        $cResp = Invoke-RestMethod -Uri $cloudUrl -TimeoutSec 25
        if ($cResp.status -ne "ok") {
            Log "WARN cloud health unexpected response from $cloudUrl"
        }
    } catch {
        Log "WARN cloud health check failed ($cloudUrl): $($_.Exception.Message)"
    }
}
