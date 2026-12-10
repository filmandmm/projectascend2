"""Canonical configuration and local .env loader (Owner: config).

Strict secret & PII hygiene:
- Never hardcode personal emails, personal phone numbers, or API keys here.
- Load secrets and runtime contact info solely from local gitignored keys/ascend.env
  or process environment variables.
"""

from __future__ import annotations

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
    env_candidates = [
        Path(os.environ["ASCEND_ENV_FILE"]) if os.environ.get("ASCEND_ENV_FILE") else None,
        base / "keys" / "ascend.env",
        REPO_ROOT / "keys" / "ascend.env",
    ]
    for candidate in env_candidates:
        if candidate is not None and candidate.exists():
            load_env_file(candidate)
            break

    data_dir = Path(os.environ.get("ASCEND_DATA", base / "data"))
    logs_dir = Path(os.environ.get("ASCEND_LOGS", base / "logs"))
    backups_dir = Path(os.environ.get("ASCEND_BACKUPS", base / "backups"))
    exports_dir = Path(os.environ.get("ASCEND_EXPORTS", base / "exports"))
    db_path = Path(os.environ.get("ASCEND_DB", data_dir / "ascend2.db"))
    policy_path = Path(os.environ.get("ASCEND_POLICY_PATH", REPO_ROOT / "config" / "policy.yaml"))
    universe_path = Path(
        os.environ.get("ASCEND_UNIVERSE_PATH", REPO_ROOT / "config" / "universe.yaml")
    )

    port_raw = os.environ.get("ASCEND_PORT", "8766").strip()
    port = int(port_raw) if port_raw.isdigit() else 8766
    host = os.environ.get("ASCEND_HOST", "127.0.0.1").strip() or "127.0.0.1"

    logins_raw = os.environ.get("ASCEND_ALLOWED_LOGINS", "")
    allowed_logins = tuple(
        item.strip().lower() for item in logins_raw.split(",") if item.strip()
    )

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
        candidate_email=os.environ.get("ASCEND_CANDIDATE_EMAIL", "").strip(),
        candidate_phone=os.environ.get("ASCEND_CANDIDATE_PHONE", "").strip(),
        gemini_api_key=os.environ.get("GEMINI_API_KEY", "").strip(),
        groq_api_key=os.environ.get("GROQ_API_KEY", "").strip(),
        usajobs_api_key=os.environ.get("USAJOBS_API_KEY", "").strip(),
        usajobs_email=os.environ.get("USAJOBS_EMAIL", "").strip(),
        jooble_api_key=os.environ.get("JOOBLE_API_KEY", "").strip(),
        user_agent="ProjectAscend2/2.0 (Polite Personal Job Search Reader; +https://github.com/filmandmm/projectascend2)",
    )
