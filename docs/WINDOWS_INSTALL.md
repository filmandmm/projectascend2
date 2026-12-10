# Windows 10 Installation & Operations Guide (`DESKTOP-5VSD4U1`)

Project ASCEND 2 installs cleanly side by side with any existing local app:
- **Default install directory:** `C:\ProjectAscend2` (configurable via `-InstallDir`)
- **Default dashboard port:** `8766` (configurable via `-Port`; does not touch port `8765`)
- **Scheduled tasks:** `ASCEND2 App` (At-Logon supervised web dashboard) and `ASCEND2 Research` (daily trigger + hourly repeat + At-Logon + IgnoreNew single-instance lock)

## One-Command Install & Launch (Windows PowerShell)

```powershell
Set-ExecutionPolicy -Scope Process Bypass -Force
git clone https://github.com/filmandmm/projectascend2.git C:\ProjectAscend2\app
& C:\ProjectAscend2\app\deploy\windows\install.ps1 -InstallDir C:\ProjectAscend2 -Port 8766
```

If `C:\ProjectAscend2\app` already exists, run the self-verifying updater directly:

```powershell
& C:\ProjectAscend2\app\deploy\windows\update.ps1 -InstallDir C:\ProjectAscend2 -Port 8766
```

## What `install.ps1` Does
1. Checks Windows 10+, Git, and Python 3.12+ (including Python 3.15).
2. Creates `C:\ProjectAscend2\{app,data,keys,logs,backups,exports}` and locks down `keys\` NTFS permissions to the current Windows user only.
3. Creates an isolated virtual environment (`C:\ProjectAscend2\venv`) and installs `requirements.txt`.
4. Initializes `C:\ProjectAscend2\keys\ascend.env` (gitignored, never committed) for optional free-tier API keys and local candidate contact info (`ASCEND_CANDIDATE_EMAIL`, `ASCEND_CANDIDATE_PHONE`) used only when generating local ATS-safe resumes/cover letters.
5. Runs the automated test suite (`pytest`) and verifies database backup + isolated restore.
6. Registers `ASCEND2 App` and `ASCEND2 Research` in Windows Task Scheduler, starts the dashboard on `http://127.0.0.1:8766`, verifies HTTP `/api/health`, and publishes `C:\ProjectAscend2\logs\status_snapshot.json`.

## What `update.ps1` Does (Self-Verifying with Automatic Rollback)
1. Pauses `ASCEND2 Research` and stops `ASCEND2 App` cleanly.
2. Takes a verified online SQLite backup (`ascend2 backup --verify`).
3. Records the current Git HEAD SHA and pulls `main` (`git pull --ff-only`).
4. Runs `pytest`, `ascend2 policy diff`, and `ascend2 shadow compare`.
5. Restarts `ASCEND2 App` and verifies `http://127.0.0.1:8766/api/health`.
6. **If ANY step fails**, automatically rolls back the repository to the previous Git SHA, restores the app service, and writes the failure state to `logs\status_snapshot.json`.

## Optional Private Any-Device Access via Tailscale Serve
```powershell
& C:\ProjectAscend2\app\deploy\windows\enable_tailscale.ps1 -InstallDir C:\ProjectAscend2 -Port 8766
```
Maps `https://<pc-name>.<tailnet>.ts.net` privately to `127.0.0.1:8766` and sets `ASCEND_ALLOWED_LOGINS` in `keys\ascend.env` so only your signed-in Tailscale account can access the dashboard.
