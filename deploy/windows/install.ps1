<#
Project ASCEND 2 - Self-Verifying Windows 10 Installer (Windows PowerShell 5.1)
Safe to re-run; installs cleanly side-by-side at C:\ProjectAscend2 on port 8766
without touching any existing local application.
#>
param(
    [string]$InstallDir = "C:\ProjectAscend2",
    [int]$Port = 8766,
    [string]$RepoUrl = "https://github.com/filmandmm/projectascend2.git",
    [switch]$NoSchedule
)

$ErrorActionPreference = "Stop"

function Say([string]$msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Fail([string]$msg) { Write-Host "`nFAILED: $msg" -ForegroundColor Red; exit 1 }

Say "1/8 Checking system prerequisites"
if (-not (Get-Command git -ErrorAction SilentlyContinue)) { Fail "Git is required. Install Git for Windows first." }
$pyCmd = (Get-Command python -ErrorAction SilentlyContinue)
if (-not $pyCmd) { Fail "Python 3.12+ is required." }
$pyVer = (& python --version 2>&1)
Write-Host "Using $pyVer ($($pyCmd.Source))"

Say "2/8 Creating directory layout under $InstallDir"
foreach ($d in @($InstallDir, "$InstallDir\app", "$InstallDir\data", "$InstallDir\keys", "$InstallDir\logs", "$InstallDir\backups", "$InstallDir\exports")) {
    New-Item -ItemType Directory -Force -Path $d | Out-Null
}
$InstallDir = (Resolve-Path -LiteralPath $InstallDir).ProviderPath
icacls "$InstallDir\keys" /inheritance:r /grant:r "$($env:USERNAME):(OI)(CI)F" | Out-Null

Say "3/8 Cloning or updating repository"
$AppDir = Join-Path $InstallDir "app"
if (Test-Path (Join-Path $AppDir ".git")) {
    git -C $AppDir pull --ff-only
} else {
    git clone $RepoUrl $AppDir
}
if ($LASTEXITCODE -ne 0) { Fail "Git clone/pull failed." }

Say "4/8 Setting up virtual environment and dependencies"
$VenvDir = Join-Path $InstallDir "venv"
$Vpy = Join-Path $VenvDir "Scripts\python.exe"
if (-not (Test-Path $Vpy)) { & python -m venv $VenvDir }
& $Vpy -m pip install --upgrade pip -q
& $Vpy -m pip install -r (Join-Path $AppDir "requirements.txt") -q
if ($LASTEXITCODE -ne 0) { Fail "pip install failed." }

Say "5/8 Initializing private local settings (keys\ascend.env - never committed)"
$EnvFile = Join-Path $InstallDir "keys\ascend.env"
if (-not (Test-Path $EnvFile)) {
@"
# Project ASCEND 2 local runtime settings (private to $env:USERNAME; NEVER commit to Git)
ASCEND_ROOT=$InstallDir
ASCEND_DATA=$InstallDir\data
ASCEND_LOGS=$InstallDir\logs
ASCEND_BACKUPS=$InstallDir\backups
ASCEND_EXPORTS=$InstallDir\exports
ASCEND_DB=$InstallDir\data\ascend2.db
ASCEND_HOST=127.0.0.1
ASCEND_PORT=$Port
ASCEND_ALLOWED_LOGINS=
ASCEND_CANDIDATE_EMAIL=
ASCEND_CANDIDATE_PHONE=
GEMINI_API_KEY=
GROQ_API_KEY=
USAJOBS_API_KEY=
USAJOBS_EMAIL=
JOOBLE_API_KEY=
"@ | Set-Content -LiteralPath $EnvFile -Encoding UTF8
}

Say "6/8 Running automated verification suite and initial live discovery"
Push-Location $AppDir
try {
    & $Vpy -m pytest -q
    if ($LASTEXITCODE -ne 0) { Fail "Automated tests failed during install." }
    $env:ASCEND_ENV_FILE = $EnvFile
    & $Vpy -m ascend2 collect --max-employers 350 --include-workday --budget-seconds 480
    & $Vpy -m ascend2 snapshot | Out-Null
    & $Vpy -m ascend2 backup --verify | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "SQLite backup verification failed." }
} finally {
    Pop-Location
}

if (-not $NoSchedule) {
    Say "7/8 Registering Windows Task Scheduler jobs (ASCEND2 App, Watchdog & Research)"
    $RunApp = Join-Path $AppDir "deploy\windows\run_app.ps1"
    $RunWatch = Join-Path $AppDir "deploy\windows\watchdog.ps1"
    $RunRes = Join-Path $AppDir "deploy\windows\run_research.ps1"

    $appAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunApp`" -InstallDir `"$InstallDir`" -Port $Port" -WorkingDirectory $AppDir
    $appTrigger = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $appSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Seconds 0) -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1)
    $principal = New-ScheduledTaskPrincipal -UserId "$env:USERDOMAIN\$env:USERNAME" -LogonType Interactive -RunLevel Limited
    Register-ScheduledTask -TaskName "ASCEND2 App" -Action $appAction -Trigger $appTrigger -Settings $appSettings -Principal $principal -Force | Out-Null

    $watchAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunWatch`" -InstallDir `"$InstallDir`" -Port $Port" -WorkingDirectory $AppDir
    $watchStart = (Get-Date).AddMinutes(1)
    $watchTrigger = New-ScheduledTaskTrigger -Once -At $watchStart -RepetitionInterval (New-TimeSpan -Minutes 5) -RepetitionDuration (New-TimeSpan -Days 3650)
    $watchLogon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $watchSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -ExecutionTimeLimit (New-TimeSpan -Minutes 4)
    Register-ScheduledTask -TaskName "ASCEND2 Watchdog" -Action $watchAction -Trigger @($watchTrigger, $watchLogon) -Settings $watchSettings -Principal $principal -Force | Out-Null

    $resAction = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$RunRes`" -InstallDir `"$InstallDir`"" -WorkingDirectory $AppDir
    $resDaily = New-ScheduledTaskTrigger -Daily -At "00:05"
    $resDaily.Repetition = (New-ScheduledTaskTrigger -Once -At "00:05" -RepetitionInterval (New-TimeSpan -Hours 1) -RepetitionDuration (New-TimeSpan -Hours 23 -Minutes 55)).Repetition
    $resLogon = New-ScheduledTaskTrigger -AtLogOn -User "$env:USERDOMAIN\$env:USERNAME"
    $resSettings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -MultipleInstances IgnoreNew -WakeToRun
    Register-ScheduledTask -TaskName "ASCEND2 Research" -Action $resAction -Trigger @($resDaily, $resLogon) -Settings $resSettings -Principal $principal -Force | Out-Null

    Start-ScheduledTask -TaskName "ASCEND2 App"
    Say "8/8 Verifying live HTTP health on http://127.0.0.1:$Port/api/health"
    $healthy = $false
    for ($i = 0; $i -lt 30; $i++) {
        Start-Sleep -Seconds 2
        try {
            $resp = Invoke-RestMethod -Uri "http://127.0.0.1:$Port/api/health" -TimeoutSec 5
            if ($resp.status -eq "ok") { $healthy = $true; break }
        } catch {}
    }
    if (-not $healthy) { Fail "Dashboard did not answer healthy on http://127.0.0.1:$Port/api/health. Check $InstallDir\logs\app.log" }
    Write-Host "`nSUCCESS: Project ASCEND 2 is live at http://127.0.0.1:$Port" -ForegroundColor Green
} else {
    Write-Host "`nInstall verified (scheduler skipped via -NoSchedule)." -ForegroundColor Green
}
