"""Daily sanitized visibility exporter: status_snapshot.json & research_health.json (Owner: visibility).

Strict PII & Secret Hygiene:
- Exports counts, funnel, coverage by segment, errors, research health, policy version,
  calibration precision/recall, and north-star KPIs.
- NEVER includes personal emails, phone numbers, API keys, or sensitive env variables.
- Strips any accidental email/phone/key patterns defensively before writing to disk.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path
from typing import Any

from ascend2.config import Settings
from ascend2.measure import compute_measurement_metrics
from ascend2.outcomes import compute_north_star_kpis
from ascend2.policy import load_policy
from ascend2.storage import utc_now_iso

_EMAIL_RX = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_PHONE_RX = re.compile(r"(?:\+?1[\s.-]?)?\(?\d{3}\)?[\s.-]?\d{3}[\s.-]?\d{4}\b")
_SECRET_RX = re.compile(
    r"(?:AIza[0-9A-Za-z_-]{20,}|gsk_[0-9A-Za-z_-]{20,}|sk-[0-9A-Za-z_-]{20,}|ghp_[0-9A-Za-z]{20,})"
)


def sanitize_value(obj: Any) -> Any:
    """Recursively redact any email, phone number, or API key token from status exports."""
    if isinstance(obj, str):
        s = _EMAIL_RX.sub("[REDACTED_EMAIL]", obj)
        s = _PHONE_RX.sub("[REDACTED_PHONE]", s)
        s = _SECRET_RX.sub("[REDACTED_SECRET]", s)
        return s
    if isinstance(obj, list):
        return [sanitize_value(item) for item in obj]
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            kl = str(k).lower()
            if any(tok in kl for tok in ("api_key", "secret", "token", "password", "phone", "email")):
                continue
            cleaned[k] = sanitize_value(v)
        return cleaned
    return obj


def build_status_snapshot(conn: sqlite3.Connection, settings: Settings) -> dict[str, Any]:
    """Assemble the complete sanitized operational & career-intelligence status snapshot."""
    policy = load_policy(settings.policy_path)
    policy_version = str(policy.get("policy_version", "2.0.0"))

    # Funnel & bucket counts
    bucket_rows = conn.execute(
        """
        SELECT e.bucket, COUNT(*) AS cnt
        FROM evaluations e
        JOIN postings p ON p.posting_id = e.posting_id
        WHERE p.status = 'active'
          AND p.posting_id NOT IN (SELECT posting_id FROM dismissals)
        GROUP BY e.bucket
        """
    ).fetchall()
    funnel = {"apply_now": 0, "stretch": 0, "unverified": 0, "excluded": 0}
    for r in bucket_rows:
        funnel[str(r["bucket"])] = int(r["cnt"])

    fresh_apply_now = int(
        conn.execute(
            """
            SELECT COUNT(*) FROM evaluations e
            JOIN postings p ON p.posting_id = e.posting_id
            WHERE p.status = 'active' AND e.bucket = 'apply_now'
              AND e.freshness_tier IN ('fresh', 'recent', 'active')
              AND p.posting_id NOT IN (SELECT posting_id FROM dismissals)
            """
        ).fetchone()[0]
    )

    # Track breakdown for Apply Now
    track_rows = conn.execute(
        """
        SELECT e.track_id, COUNT(*) AS cnt
        FROM evaluations e
        JOIN postings p ON p.posting_id = e.posting_id
        WHERE p.status = 'active' AND e.bucket = 'apply_now'
          AND p.posting_id NOT IN (SELECT posting_id FROM dismissals)
        GROUP BY e.track_id
        """
    ).fetchall()
    apply_now_by_track = {str(r["track_id"]): int(r["cnt"]) for r in track_rows}

    # Per-segment employer coverage telemetry
    seg_rows = conn.execute(
        """
        SELECT segment,
               COUNT(*) AS employers_known,
               SUM(CASE WHEN status = 'readable' THEN 1 ELSE 0 END) AS boards_readable,
               SUM(CASE WHEN status = 'blocked' THEN 1 ELSE 0 END) AS boards_blocked,
               SUM(postings_last_24h) AS postings_last_24h,
               SUM(total_postings_seen) AS total_postings_seen
        FROM employers
        GROUP BY segment
        ORDER BY segment
        """
    ).fetchall()
    coverage_by_segment = [dict(r) for r in seg_rows]

    # Latest research session health
    last_run = conn.execute(
        """
        SELECT run_id, started_at, finished_at, status, discovered_count, resolved_count,
               evaluated_count, apply_now_count, errors_json
        FROM run_logs
        ORDER BY run_id DESC
        LIMIT 1
        """
    ).fetchone()
    if last_run:
        last_errors = json.loads(last_run["errors_json"] or "[]")
        research_health = {
            "state": "healthy" if last_run["status"] == "ok" else str(last_run["status"]),
            "last_run_id": int(last_run["run_id"]),
            "started_at": last_run["started_at"],
            "finished_at": last_run["finished_at"],
            "discovered_count": int(last_run["discovered_count"]),
            "resolved_count": int(last_run["resolved_count"]),
            "evaluated_count": int(last_run["evaluated_count"]),
            "apply_now_count": int(last_run["apply_now_count"]),
            "recent_errors": last_errors[:10],
        }
    else:
        research_health = {
            "state": "never_ran",
            "last_run_id": None,
            "recent_errors": [],
        }

    db_bytes = settings.db_path.stat().st_size if settings.db_path.exists() else 0
    measurement = compute_measurement_metrics(conn)
    kpis = compute_north_star_kpis(conn)

    snapshot = {
        "schema_version": "2.0",
        "generated_at": utc_now_iso(),
        "rules_version": policy_version,
        "db_size_mb": round(db_bytes / (1024 * 1024), 3),
        "total_active_postings": sum(funnel.values()),
        "fresh_apply_now_count": fresh_apply_now,
        "funnel": funnel,
        "apply_now_by_track": apply_now_by_track,
        "coverage_by_segment": coverage_by_segment,
        "research_health": research_health,
        "measurement": measurement,
        "outcomes_kpis": kpis,
    }
    return sanitize_value(snapshot)


def export_status_snapshot(conn: sqlite3.Connection, settings: Settings) -> tuple[Path, Path, dict[str, Any]]:
    """Write sanitized logs/status_snapshot.json and logs/research_health.json."""
    settings.logs_dir.mkdir(parents=True, exist_ok=True)
    snap = build_status_snapshot(conn, settings)
    snap_path = settings.logs_dir / "status_snapshot.json"
    health_path = settings.logs_dir / "research_health.json"
    snap_path.write_text(json.dumps(snap, indent=2), encoding="utf-8")
    health_path.write_text(json.dumps(snap["research_health"], indent=2), encoding="utf-8")
    return snap_path, health_path, snap
