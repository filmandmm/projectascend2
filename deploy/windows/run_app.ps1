param(
    [string]$InstallDir = "C:\ProjectAscend2",
    [int]$Port = 8766
)

$ErrorActionPreference = "Continue"
$AppDir = Join-Path $InstallDir "app"
$Vpy = Join-Path $InstallDir "venv\Scripts\python.exe"
$LogFile = Join-Path $InstallDir "logs\app.log"
$env:ASCEND_ENV_FILE = Join-Path $InstallDir "keys\ascend.env"
$env:PYTHONUTF8 = "1"

New-Item -ItemType Directory -Force -Path (Split-Path $LogFile) | Out-Null

# Single-supervisor lock so concurrent triggers never spawn duplicate servers
$createdNew = $false
$mutex = New-Object System.Threading.Mutex($true, "Local\ProjectAscend2AppSupervisor_$Port", [ref]$createdNew)
if (-not $createdNew) {
    exit 0
}

try {
    Set-Location $AppDir
    while ($true) {
        # Rotate log if > 10 MB so disk never fills
        if ((Test-Path $LogFile) -and ((Get-Item $LogFile).Length -gt 10MB)) {
            $bak = "$LogFile.prev"
            if (Test-Path $bak) { Remove-Item -Force $bak -ErrorAction SilentlyContinue }
            Move-Item -Force $LogFile $bak -ErrorAction SilentlyContinue
        }

        $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        Add-Content -Path $LogFile -Value "[$ts] [supervisor] Starting ascend2 serve (port $Port)"
        & $Vpy -m ascend2 serve *>> $LogFile
        $code = $LASTEXITCODE
        $ts2 = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
        Add-Content -Path $LogFile -Value "[$ts2] [supervisor] ascend2 serve exited with code $code; restarting in 3s..."
        Start-Sleep -Seconds 3
    }
} finally {
    try { $mutex.ReleaseMutex() } catch {}
    $mutex.Dispose()
}
