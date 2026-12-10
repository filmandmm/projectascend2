param([string]$InstallDir = "C:\ProjectAscend2", [int]$MaxEmployers = 350, [int]$BudgetSeconds = 480)
$AppDir = Join-Path $InstallDir "app"
$Vpy = Join-Path $InstallDir "venv\Scripts\python.exe"
$LogFile = Join-Path $InstallDir "logs\research.log"
$env:ASCEND_ENV_FILE = Join-Path $InstallDir "keys\ascend.env"
$env:PYTHONUTF8 = "1"
New-Item -ItemType Directory -Force -Path (Split-Path $LogFile) | Out-Null
Set-Location $AppDir
& $Vpy -m ascend2 collect --max-employers $MaxEmployers --include-workday --budget-seconds $BudgetSeconds *>> $LogFile
