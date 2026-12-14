"""Canonical configuration and local .env loader (Owner: config).

Strict secret & PII hygiene:
- Never hardcode personal emails, personal phone numbers, or API keys here.
- Load secrets and runtime contact info solely from local gitignored keys/ascend.env
  or process environment variables.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def load_env_file(env_path: Path) -> dict[str, str]:
    """Parse a simple KEY=VALUE env file without overwriting already-set env vars."""
    loaded: dict[str, str] = {}
    if not env_path.exists() or not env_path.is_file():
        return loaded
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value
            loaded[key] = value
    return loaded


@dataclass(frozen=True)
class Settings:
    root_dir: Path
    data_dir: Path
    logs_dir: Path
    backups_dir: Path
    exports_dir: Path
    db_path: Path
    policy_path: Path
    universe_path: Path
    host: str
    port: int
    allowed_tailscale_logins: tuple[str, ...]
    auth_username: str
    auth_password: str
    auth_secret: str
    auto_refresh: bool
    refresh_interval_minutes: int
    candidate_email: str
    candidate_phone: str
    gemini_api_key: str
    groq_api_key: str
    usajobs_api_key: str
    usajobs_email: str
    jooble_api_key: str
    user_agent: str


def get_settings(root_dir: Path | None = None) -> Settings:
    """Resolve runtime settings from environment and local gitignored keys/ascend.env."""
    base = Path(root_dir) if root_dir else Path(os.environ.get("ASCEND_ROOT", REPO_ROOT))
    if root_dir is None:
        env_candidates = [
            Path(os.environ["ASCEND_ENV_FILE"]) if os.environ.get("ASCEND_ENV_FILE") else None,
            base / "keys" / "ascend.env",
            REPO_ROOT / "keys" / "ascend.env",
        ]
    else:
        env_candidates = [base / "keys" / "ascend.env"]
    for candidate in env_candidates:
        if candidate is not None and candidate.exists():
            load_env_file(candidate)
            break

    data_dir = Path(os.environ.get("ASCEND_DATA", base / "data")) if root_dir is None else (base / "data")
    logs_dir = Path(os.environ.get("ASCEND_LOGS", base / "logs")) if root_dir is None else (base / "logs")
    backups_dir = Path(os.environ.get("ASCEND_BACKUPS", base / "backups")) if root_dir is None else (base / "backups")
    exports_dir = Path(os.environ.get("ASCEND_EXPORTS", base / "exports")) if root_dir is None else (base / "exports")
    db_path = Path(os.environ.get("ASCEND_DB", data_dir / "ascend2.db")) if root_dir is None else (data_dir / "ascend2.db")
    policy_path = Path(os.environ.get("ASCEND_POLICY_PATH", REPO_ROOT / "config" / "policy.yaml"))
    universe_path = Path(
        os.environ.get("ASCEND_UNIVERSE_PATH", REPO_ROOT / "config" / "universe.yaml")
    )

    port_raw = (os.environ.get("ASCEND_PORT") or os.environ.get("PORT") or "8766").strip()
    port = int(port_raw) if port_raw.isdigit() else 8766
    host = os.environ.get("ASCEND_HOST", "127.0.0.1").strip() or "127.0.0.1"

    logins_raw = os.environ.get("ASCEND_ALLOWED_LOGINS", "")
    allowed_logins = tuple(
        item.strip().lower() for item in logins_raw.split(",") if item.strip()
    )

    auth_password = os.environ.get("ASCEND_AUTH_PASSWORD", "").strip()
    auth_username = os.environ.get("ASCEND_AUTH_USER", "admin").strip() or "admin"
    auth_secret_raw = os.environ.get("ASCEND_AUTH_SECRET", "").strip()
    auth_secret = (
        auth_secret_raw
        if auth_secret_raw
        else (
            hashlib.sha256(f"ascend2-session:{auth_username}:{auth_password}".encode()).hexdigest()
            if auth_password
            else ""
        )
    )

    auto_refresh = os.environ.get("ASCEND_AUTO_REFRESH", "").strip().lower() in {"1", "true", "yes", "on"}
    refresh_raw = os.environ.get("ASCEND_REFRESH_INTERVAL_MINUTES", "60").strip()
    refresh_interval_minutes = max(10, int(refresh_raw)) if refresh_raw.isdigit() else 60

    return Settings(
        root_dir=base,
        data_dir=data_dir,
        logs_dir=logs_dir,
        backups_dir=backups_dir,
        exports_dir=exports_dir,
        db_path=db_path,
        policy_path=policy_path,
        universe_path=universe_path,
        host=host,
        port=port,
        allowed_tailscale_logins=allowed_logins,
        auth_username=auth_username,
        auth_password=auth_password,
        auth_secret=auth_secret,
        auto_refresh=auto_refresh,
        refresh_interval_minutes=refresh_interval_minutes,
        candidate_email=os.environ.get("ASCEND_CANDIDATE_EMAIL", "").strip(),
        candidate_phone=os.environ.get("ASCEND_CANDIDATE_PHONE", "").strip(),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.environ.get("GROQ_API_KEY", "").strip(),
        usajobs_api_key=os.environ.get("USAJOBS_API_KEY", "").strip(),
        usajobs_email=os.environ.get("USAJOBS_EMAIL", "").strip(),
        jooble_api_key=os.environ.get("JOOBLE_API_KEY", "").strip(),
        user_agent="ProjectAscend2/2.0 (Polite Personal Job Search Reader; +https://github.com/filmandmm/projectascend2)",
    )
