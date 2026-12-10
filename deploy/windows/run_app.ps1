param([string]$InstallDir = "C:\ProjectAscend2")
$AppDir = Join-Path $InstallDir "app"
$Vpy = Join-Path $InstallDir "venv\Scripts\python.exe"
$LogFile = Join-Path $InstallDir "logs\app.log"
$env:ASCEND_ENV_FILE = Join-Path $InstallDir "keys\ascend.env"
$env:PYTHONUTF8 = "1"
New-Item -ItemType Directory -Force -Path (Split-Path $LogFile) | Out-Null
Set-Location $AppDir
& $Vpy -m ascend2 serve *>> $LogFile
