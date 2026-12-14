<#
Project ASCEND 2 - Private Any-Device Access via Tailscale Serve (Port 8766)
Maps https://<pc>.<tailnet>.ts.net privately to 127.0.0.1:8766 and locks ASCEND_ALLOWED_LOGINS.
#>
param(
    [string]$InstallDir = "C:\ProjectAscend2",
    [int]$Port = 8766,
    [int]$HttpsPort = 8766
)

$ErrorActionPreference = "Stop"
$EnvFile = Join-Path $InstallDir "keys\ascend.env"
$ts = Join-Path $env:ProgramFiles "Tailscale\tailscale.exe"
if (-not (Test-Path $ts)) {
    Write-Host "Tailscale not found at $ts. Install from https://tailscale.com/download/windows first." -ForegroundColor Red
    exit 1
}

$st = & $ts status --json | Out-String | ConvertFrom-Json
if (-not $st -or $st.BackendState -ne "Running") {
    Write-Host "Tailscale is not running/signed in. Run 'tailscale up' first." -ForegroundColor Red
    exit 1
}

$dns = ([string]$st.Self.DNSName).TrimEnd(".")
$uid = [string]$st.Self.UserID
$login = ""
foreach ($p in $st.User.PSObject.Properties) {
    if ($p.Name -eq $uid) { $login = [string]$p.Value.LoginName }
}
if (-not $login) { Write-Host "Could not detect Tailscale LoginName." -ForegroundColor Red; exit 1 }

if (Test-Path $EnvFile) {
    Copy-Item -LiteralPath $EnvFile -Destination "$EnvFile.bak" -Force
    $lines = @(Get-Content -LiteralPath $EnvFile -Encoding UTF8 | Where-Object { $_ -notmatch '^\s*ASCEND_ALLOWED_LOGINS=' })
} else {
    $lines = @()
}
$lines += "ASCEND_ALLOWED_LOGINS=$login"
[System.IO.File]::WriteAllLines($EnvFile, [string[]]$lines)

if ($HttpsPort -eq 443) {
    & $ts serve --bg "http://127.0.0.1:$Port"
    $urlDisplay = "https://$dns/"
} else {
    & $ts serve --bg --https=$HttpsPort "http://127.0.0.1:$Port"
    $urlDisplay = "https://${dns}:${HttpsPort}/"
}
if (Get-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue) {
    Stop-ScheduledTask -TaskName "ASCEND2 App" -ErrorAction SilentlyContinue
    Start-ScheduledTask -TaskName "ASCEND2 App"
}
Write-Host "Tailscale Serve mapped privately to $urlDisplay (allowed login: $login)" -ForegroundColor Green
