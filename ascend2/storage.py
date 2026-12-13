"""Compact, indexed WAL-mode SQLite storage with verified backup & restore (Owner: storage).

Design invariants:
- Compact text storage (clean extracted text capped cleanly; no multi-GB raw HTML bloat).
- Strict separation of posted_at (verified employer posting date), discovered_at, and updated_at.
- Single-instance heartbeat lock for autonomous research sessions.
- Online SQLite backup verified via PRAGMA integrity_check and row-count comparison on an isolated copy.
"""

from __future__ import annotations

import json
import os
import sqlite3
import tempfile
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MAX_CLEAN_TEXT_CHARS = 24000
_INIT_LOCK = threading.RLock()
_INITIALIZED_DBS: set[tuple[str, int, int]] = set()

SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA foreign_keys = ON;
PRAGMA busy_timeout = 10000;

CREATE TABLE IF NOT EXISTS employers (
    employer_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    segment TEXT NOT NULL,
    ats TEXT NOT NULL,
    slug TEXT NOT NULL,
    config_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending', -- pending | readable | blocked | error
    last_http_status INTEGER,
    last_error TEXT,
    last_checked_at TEXT,
    postings_last_24h INTEGER NOT NULL DEFAULT 0,
    total_postings_seen INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS postings (
    posting_id TEXT PRIMARY KEY,
    source_key TEXT UNIQUE NOT NULL,
    dedupe_key TEXT NOT NULL DEFAULT '',
    employer_id TEXT,
    raw_employer_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    location_raw TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL,
    apply_url TEXT NOT NULL,
    source_type TEXT NOT NULL, -- greenhouse | ashby | lever | workday | smartrecruiters | workable | pinpoint | rss | usajobs | jooble | manual
    is_lead_only INTEGER NOT NULL DEFAULT 0,
    posted_at TEXT,            -- STRICTLY employer-published date (ISO-8601 UTC or NULL)
    posted_at_source TEXT NOT NULL DEFAULT 'unknown',
    discovered_at TEXT NOT NULL,
    updated_at TEXT,
    clean_text TEXT NOT NULL,
    structured_meta_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'active', -- active | closed | resolved_to_canonical
    FOREIGN KEY (employer_id) REFERENCES employers(employer_id)
);

CREATE TABLE IF NOT EXISTS posting_facts (
    posting_id TEXT PRIMARY KEY,
    extractor_name TEXT NOT NULL,
    extractor_version TEXT NOT NULL,
    extracted_at TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    evidence_quotes_json TEXT NOT NULL,
    rejected_quotes_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS evaluations (
    posting_id TEXT PRIMARY KEY,
    policy_version TEXT NOT NULL,
    evaluated_at TEXT NOT NULL,
    bucket TEXT NOT NULL, -- apply_now | stretch | unverified | excluded
    hard_excluded INTEGER NOT NULL DEFAULT 0,
    exclusion_codes_json TEXT NOT NULL DEFAULT '[]',
    conditions_json TEXT NOT NULL,
    ask_at_first_contact_json TEXT NOT NULL DEFAULT '[]',
    track_id TEXT NOT NULL,
    freshness_tier TEXT NOT NULL,
    ev_score REAL NOT NULL,
    ev_breakdown_json TEXT NOT NULL,
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resolution_attempts (
    attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
    posting_id TEXT NOT NULL,
    attempted_at TEXT NOT NULL,
    method TEXT NOT NULL,
    outcome TEXT NOT NULL, -- promoted | rejected | narrowed | unchanged | blocked | parked
    details TEXT NOT NULL DEFAULT '',
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS labels (
    label_id INTEGER PRIMARY KEY AUTOINCREMENT,
    posting_id TEXT NOT NULL,
    week_key TEXT NOT NULL,
    stratum TEXT NOT NULL,
    verdict TEXT NOT NULL, -- would_apply | wouldnt_apply
    reason TEXT NOT NULL DEFAULT '',
    policy_version TEXT NOT NULL,
    bucket_at_label TEXT NOT NULL,
    exclusion_codes_at_label TEXT NOT NULL DEFAULT '[]',
    labeled_at TEXT NOT NULL,
    UNIQUE(posting_id, week_key),
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS applications (
    application_id INTEGER PRIMARY KEY AUTOINCREMENT,
    posting_id TEXT UNIQUE NOT NULL,
    status TEXT NOT NULL DEFAULT 'draft', -- draft | applied | no_response | rejected | screen | interview | offer
    applied_at TEXT,
    responded_at TEXT,
    updated_at TEXT NOT NULL,
    days_from_posting_to_apply REAL,
    days_to_response REAL,
    rationale TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    prep_artifacts_json TEXT NOT NULL DEFAULT '{}',
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS base_rates (
    condition_key TEXT PRIMARY KEY,
    prior_prob REAL NOT NULL,
    positive_count INTEGER NOT NULL DEFAULT 0,
    total_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS run_logs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL, -- running | ok | degraded | error
    budget_seconds INTEGER NOT NULL DEFAULT 300,
    discovered_count INTEGER NOT NULL DEFAULT 0,
    resolved_count INTEGER NOT NULL DEFAULT 0,
    evaluated_count INTEGER NOT NULL DEFAULT 0,
    apply_now_count INTEGER NOT NULL DEFAULT 0,
    errors_json TEXT NOT NULL DEFAULT '[]',
    summary_json TEXT NOT NULL DEFAULT '{}'
);

CREATE TABLE IF NOT EXISTS dismissals (
    posting_id TEXT PRIMARY KEY,
    reason TEXT NOT NULL DEFAULT '',
    dismissed_at TEXT NOT NULL,
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS saved_jobs (
    posting_id TEXT PRIMARY KEY,
    notes TEXT NOT NULL DEFAULT '',
    saved_at TEXT NOT NULL,
    FOREIGN KEY (posting_id) REFERENCES postings(posting_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS taste_affinities (
    dimension TEXT NOT NULL, -- pillar | domain | track
    key TEXT NOT NULL,
    positive_count INTEGER NOT NULL DEFAULT 0,
    negative_count INTEGER NOT NULL DEFAULT 0,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (dimension, key)
);

CREATE TABLE IF NOT EXISTS kv_state (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_postings_status_posted ON postings(status, posted_at DESC);
CREATE INDEX IF NOT EXISTS idx_postings_dedupe ON postings(dedupe_key);
CREATE INDEX IF NOT EXISTS idx_postings_discovered ON postings(discovered_at DESC);
CREATE INDEX IF NOT EXISTS idx_postings_employer ON postings(employer_id);
CREATE INDEX IF NOT EXISTS idx_evaluations_bucket_ev ON evaluations(bucket, ev_score DESC);
CREATE INDEX IF NOT EXISTS idx_evaluations_track ON evaluations(track_id, bucket);
CREATE INDEX IF NOT EXISTS idx_resolution_posting ON resolution_attempts(posting_id);
CREATE INDEX IF NOT EXISTS idx_labels_week ON labels(week_key);
CREATE INDEX IF NOT EXISTS idx_applications_status ON applications(status);
"""

DEFAULT_BASE_RATES: dict[str, float] = {
    "pay_unlisted": 0.78,
    "ky_unlisted_on_us_remote": 0.92,
    "hybrid_days_unclear": 0.65,
    "employment_terms_unlisted": 0.96,
    "territory_ambiguous": 0.72,
}


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def connect(db_path: Path, *, set_wal: bool = False) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path), timeout=30.0)
    conn.row_factory = sqlite3.Row
    if set_wal:
        conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def _db_identity(db_path: Path) -> tuple[str, int, int] | None:
    try:
        st = db_path.stat()
    except OSError:
        return None
    if st.st_size == 0:
        return None
    return (str(db_path.resolve()), int(st.st_ino), int(st.st_ctime_ns))


def init_db(db_path: Path) -> sqlite3.Connection:
    conn = connect(db_path, set_wal=True)
    conn.executescript(SCHEMA_SQL)
    # Safe idempotent column migrations for existing local DBs
    app_cols = {r[1] for r in conn.execute("PRAGMA table_info(applications)").fetchall()}
    if "responded_at" not in app_cols:
        conn.execute("ALTER TABLE applications ADD COLUMN responded_at TEXT")
    if "days_to_response" not in app_cols:
        conn.execute("ALTER TABLE applications ADD COLUMN days_to_response REAL")
    if "rationale" not in app_cols:
        conn.execute("ALTER TABLE applications ADD COLUMN rationale TEXT NOT NULL DEFAULT ''")
    now = utc_now_iso()
    for key, prior in DEFAULT_BASE_RATES.items():
        conn.execute(
            """
            INSERT OR IGNORE INTO base_rates(condition_key, prior_prob, positive_count, total_count, updated_at)
            VALUES (?, ?, 0, 0, ?)
            """,
            (key, prior, now),
        )
    conn.commit()
    ident = _db_identity(db_path)
    if ident is not None:
        with _INIT_LOCK:
            _INITIALIZED_DBS.add(ident)
    return conn


@contextmanager
def db_session(db_path: Path) -> Iterator[sqlite3.Connection]:
    ident = _db_identity(db_path)
    if ident is not None and ident in _INITIALIZED_DBS:
        conn = connect(db_path)
    else:
        with _INIT_LOCK:
            ident = _db_identity(db_path)
            if ident is not None and ident in _INITIALIZED_DBS:
                conn = connect(db_path)
            else:
                conn = init_db(db_path)
    try:
        yield conn
        if conn.in_transaction:
            conn.commit()
    except Exception:
        if conn.in_transaction:
            conn.rollback()
        raise
    finally:
        conn.close()


def cap_clean_text(text: str) -> str:
    """Keep clean text compact so SQLite stays small and fast (never multi-GB HTML bloat)."""
    if len(text) <= MAX_CLEAN_TEXT_CHARS:
        return text
    return text[:MAX_CLEAN_TEXT_CHARS]


def upsert_employer(
    conn: sqlite3.Connection,
    employer_id: str,
    name: str,
    segment: str,
    ats: str,
    slug: str,
    config: dict[str, Any] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO employers (employer_id, name, segment, ats, slug, config_json)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(employer_id) DO UPDATE SET
            name = excluded.name,
            segment = excluded.segment,
            ats = excluded.ats,
            slug = excluded.slug,
            config_json = excluded.config_json
        """,
        (employer_id, name, segment, ats, slug, json.dumps(config or {})),
    )


def compute_dedupe_key(employer: str, title: str) -> str:
    """Canonical cross-source deduplication key (prevents duplicate employer+title cards)."""
    import re as _re

    emp = _re.sub(r"[^a-z0-9]+", " ", (employer or "").lower()).strip()
    ttl = _re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()
    return f"{emp}::{ttl}"


def upsert_posting(conn: sqlite3.Connection, posting: dict[str, Any]) -> str:
    """Insert or update a posting while preserving original discovered_at, honest posted_at, and dedupe."""
    now = utc_now_iso()
    clean_text = cap_clean_text(str(posting.get("clean_text", "")))
    discovered_at = posting.get("discovered_at") or now
    posted_at = posting.get("posted_at") or None
    posted_at_source = posting.get("posted_at_source") or ("employer_api" if posted_at else "unknown")
    dedupe_key = posting.get("dedupe_key") or compute_dedupe_key(
        posting.get("raw_employer_name", ""), posting["title"]
    )

    # Cross-source dedupe: if an active canonical posting with the same employer+title already exists
    # and the incoming posting is a duplicate from another URL/board, merge into the existing posting_id.
    target_id = str(posting["posting_id"])
    if dedupe_key and not dedupe_key.startswith("::"):
        existing = conn.execute(
            """
            SELECT posting_id, is_lead_only, length(clean_text) AS text_len
            FROM postings
            WHERE dedupe_key = ? AND posting_id != ? AND status = 'active'
            LIMIT 1
            """,
            (dedupe_key, target_id),
        ).fetchone()
        if existing:
            # Prefer canonical ATS posting over aggregator lead; keep whichever has richer text
            if int(existing["is_lead_only"]) == 0 and int(bool(posting.get("is_lead_only", False))) == 1:
                return str(existing["posting_id"])
            if int(existing["text_len"]) >= len(clean_text) and int(existing["is_lead_only"]) == int(
                bool(posting.get("is_lead_only", False))
            ):
                return str(existing["posting_id"])
            target_id = str(existing["posting_id"])

    conn.execute(
        """
        INSERT INTO postings (
            posting_id, source_key, dedupe_key, employer_id, raw_employer_name, title, location_raw,
            url, apply_url, source_type, is_lead_only, posted_at, posted_at_source,
            discovered_at, updated_at, clean_text, structured_meta_json, status
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(posting_id) DO UPDATE SET
            dedupe_key = excluded.dedupe_key,
            raw_employer_name = CASE
                WHEN excluded.raw_employer_name != '' THEN excluded.raw_employer_name
                ELSE postings.raw_employer_name
            END,
            title = excluded.title,
            location_raw = excluded.location_raw,
            url = CASE
                WHEN postings.is_lead_only = 1 AND excluded.is_lead_only = 0 THEN excluded.url
                ELSE postings.url
            END,
            apply_url = CASE
                WHEN postings.is_lead_only = 1 AND excluded.is_lead_only = 0 THEN excluded.apply_url
                ELSE postings.apply_url
            END,
            is_lead_only = MIN(postings.is_lead_only, excluded.is_lead_only),
            posted_at = COALESCE(postings.posted_at, excluded.posted_at),
            posted_at_source = CASE
                WHEN postings.posted_at IS NOT NULL THEN postings.posted_at_source
                ELSE excluded.posted_at_source
            END,
            updated_at = excluded.updated_at,
            clean_text = CASE
                WHEN length(excluded.clean_text) >= length(postings.clean_text) THEN excluded.clean_text
                ELSE postings.clean_text
            END,
            structured_meta_json = excluded.structured_meta_json,
            status = excluded.status
        """,
        (
            target_id,
            posting["source_key"],
            dedupe_key,
            posting.get("employer_id"),
            posting.get("raw_employer_name", ""),
            posting["title"],
            posting.get("location_raw", ""),
            posting["url"],
            posting.get("apply_url") or posting["url"],
            posting.get("source_type", "manual"),
            int(bool(posting.get("is_lead_only", False))),
            posted_at,
            posted_at_source,
            discovered_at,
            posting.get("updated_at"),
            clean_text,
            json.dumps(posting.get("structured_meta") or {}),
            posting.get("status", "active"),
        ),
    )
    return target_id


def save_posting_facts(
    conn: sqlite3.Connection,
    posting_id: str,
    extractor_name: str,
    extractor_version: str,
    facts: dict[str, Any],
    evidence_quotes: dict[str, str],
    rejected_quotes: dict[str, str] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO posting_facts (
            posting_id, extractor_name, extractor_version, extracted_at,
            facts_json, evidence_quotes_json, rejected_quotes_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(posting_id) DO UPDATE SET
            extractor_name = excluded.extractor_name,
            extractor_version = excluded.extractor_version,
            extracted_at = excluded.extracted_at,
            facts_json = excluded.facts_json,
            evidence_quotes_json = excluded.evidence_quotes_json,
            rejected_quotes_json = excluded.rejected_quotes_json
        """,
        (
            posting_id,
            extractor_name,
            extractor_version,
            utc_now_iso(),
            json.dumps(facts),
            json.dumps(evidence_quotes),
            json.dumps(rejected_quotes or {}),
        ),
    )


def save_evaluation(conn: sqlite3.Connection, evaluation: dict[str, Any]) -> None:
    conn.execute(
        """
        INSERT INTO evaluations (
            posting_id, policy_version, evaluated_at, bucket, hard_excluded,
            exclusion_codes_json, conditions_json, ask_at_first_contact_json,
            track_id, freshness_tier, ev_score, ev_breakdown_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(posting_id) DO UPDATE SET
            policy_version = excluded.policy_version,
            evaluated_at = excluded.evaluated_at,
            bucket = excluded.bucket,
            hard_excluded = excluded.hard_excluded,
            exclusion_codes_json = excluded.exclusion_codes_json,
            conditions_json = excluded.conditions_json,
            ask_at_first_contact_json = excluded.ask_at_first_contact_json,
            track_id = excluded.track_id,
            freshness_tier = excluded.freshness_tier,
            ev_score = excluded.ev_score,
            ev_breakdown_json = excluded.ev_breakdown_json
        """,
        (
            evaluation["posting_id"],
            evaluation["policy_version"],
            utc_now_iso(),
            evaluation["bucket"],
            int(bool(evaluation["hard_excluded"])),
            json.dumps(evaluation["exclusion_codes"]),
            json.dumps(evaluation["conditions"]),
            json.dumps(evaluation["ask_at_first_contact"]),
            evaluation["track_id"],
            evaluation["freshness_tier"],
            float(evaluation["ev_score"]),
            json.dumps(evaluation["ev_breakdown"]),
        ),
    )


def get_base_rates(conn: sqlite3.Connection) -> dict[str, float]:
    """Compute empirical posterior base rates using simple transparent shrinkage counts."""
    rates: dict[str, float] = dict(DEFAULT_BASE_RATES)
    rows = conn.execute(
        "SELECT condition_key, prior_prob, positive_count, total_count FROM base_rates"
    ).fetchall()
    pseudo_n = 10.0  # transparent conservative prior weight
    for row in rows:
        prior = float(row["prior_prob"])
        pos = float(row["positive_count"])
        tot = float(row["total_count"])
        posterior = (prior * pseudo_n + pos) / (pseudo_n + tot)
        rates[str(row["condition_key"])] = round(max(0.15, min(0.98, posterior)), 4)
    return rates


def update_base_rate_observation(
    conn: sqlite3.Connection, condition_key: str, passed: bool
) -> None:
    """Increment transparent category counts when real outcomes/resolutions confirm an UNKNOWN."""
    now = utc_now_iso()
    prior = DEFAULT_BASE_RATES.get(condition_key, 0.70)
    conn.execute(
        """
        INSERT INTO base_rates (condition_key, prior_prob, positive_count, total_count, updated_at)
        VALUES (?, ?, ?, 1, ?)
        ON CONFLICT(condition_key) DO UPDATE SET
            positive_count = base_rates.positive_count + ?,
            total_count = base_rates.total_count + 1,
            updated_at = excluded.updated_at
        """,
        (condition_key, prior, 1 if passed else 0, now, 1 if passed else 0),
    )


def record_taste_signal(
    conn: sqlite3.Connection,
    signals: list[tuple[str, str]],
    positive: bool,
) -> None:
    """Record a transparent action-driven taste count (Applied/Saved vs Dismissed/Skipped)."""
    now = utc_now_iso()
    pos_inc = 1 if positive else 0
    neg_inc = 0 if positive else 1
    for dimension, key in signals:
        if not key:
            continue
        conn.execute(
            """
            INSERT INTO taste_affinities (dimension, key, positive_count, negative_count, updated_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(dimension, key) DO UPDATE SET
                positive_count = taste_affinities.positive_count + ?,
                negative_count = taste_affinities.negative_count + ?,
                updated_at = excluded.updated_at
            """,
            (dimension, key, pos_inc, neg_inc, now, pos_inc, neg_inc),
        )


def get_taste_affinities(conn: sqlite3.Connection) -> dict[str, dict[str, float]]:
    """Compute bounded transparent taste multipliers (0.82..1.18) via shrinkage counts."""
    out: dict[str, dict[str, float]] = {"pillar": {}, "domain": {}, "track": {}}
    rows = conn.execute(
        "SELECT dimension, key, positive_count, negative_count FROM taste_affinities"
    ).fetchall()
    pseudo_n = 6.0  # conservative shrinkage so 1-2 clicks gently nudge without overfitting
    for r in rows:
        dim = str(r["dimension"])
        key = str(r["key"])
        pos = float(r["positive_count"])
        neg = float(r["negative_count"])
        # Centered at 1.0 when pos == neg; moves smoothly toward 1.18 or 0.82 with evidence
        ratio = (pos + pseudo_n * 0.5) / (pos + neg + pseudo_n)
        mult = round(max(0.82, min(1.18, 1.0 + (ratio - 0.5) * 0.40)), 4)
        out.setdefault(dim, {})[key] = mult
    return out


def acquire_session_lock(
    conn: sqlite3.Connection, owner_tag: str, stale_after_seconds: int = 1800
) -> bool:
    """Single-instance DB heartbeat lock for autonomous research sessions."""
    now = datetime.now(UTC)
    row = conn.execute(
        "SELECT value_json FROM kv_state WHERE key = 'research_session_lock'"
    ).fetchone()
    if row:
        data = json.loads(row["value_json"])
        hb = datetime.fromisoformat(str(data["heartbeat_at"]).replace("Z", "+00:00"))
        if (now - hb).total_seconds() < stale_after_seconds and data.get("owner") != owner_tag:
            return False
    payload = {
        "owner": owner_tag,
        "pid": os.getpid(),
        "heartbeat_at": utc_now_iso(),
    }
    conn.execute(
        """
        INSERT INTO kv_state(key, value_json, updated_at)
        VALUES ('research_session_lock', ?, ?)
        ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = excluded.updated_at
        """,
        (json.dumps(payload), utc_now_iso()),
    )
    conn.commit()
    return True


def release_session_lock(conn: sqlite3.Connection, owner_tag: str) -> None:
    row = conn.execute(
        "SELECT value_json FROM kv_state WHERE key = 'research_session_lock'"
    ).fetchone()
    if row:
        data = json.loads(row["value_json"])
        if data.get("owner") == owner_tag:
            conn.execute("DELETE FROM kv_state WHERE key = 'research_session_lock'")
            conn.commit()


def _table_row_counts(conn: sqlite3.Connection) -> dict[str, int]:
    tables = (
        "employers",
        "postings",
        "posting_facts",
        "evaluations",
        "resolution_attempts",
        "labels",
        "applications",
        "base_rates",
        "run_logs",
    )
    counts: dict[str, int] = {}
    for table in tables:
        counts[table] = int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
    return counts


def backup_and_verify(db_path: Path, backup_dir: Path) -> dict[str, Any]:
    """Perform an online SQLite backup and verify integrity + row counts on an isolated restore copy."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%d_%H%M%S")
    backup_file = backup_dir / f"ascend2_backup_{stamp}.db"

    src = init_db(db_path)
    try:
        src_counts = _table_row_counts(src)
        dst = sqlite3.connect(str(backup_file))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()

    # Verify backup by restoring into an isolated temporary copy and checking PRAGMA integrity_check + counts
    with tempfile.TemporaryDirectory(prefix="ascend2_restore_verify_") as tmp:
        restored_path = Path(tmp) / "restored.db"
        b_conn = sqlite3.connect(str(backup_file))
        r_conn = sqlite3.connect(str(restored_path))
        try:
            b_conn.backup(r_conn)
            integrity = r_conn.execute("PRAGMA integrity_check").fetchone()[0]
            restored_counts = _table_row_counts(r_conn)
        finally:
            b_conn.close()
            r_conn.close()

    ok = integrity == "ok" and restored_counts == src_counts
    return {
        "ok": ok,
        "backup_path": str(backup_file),
        "backup_bytes": backup_file.stat().st_size if backup_file.exists() else 0,
        "integrity_check": integrity,
        "source_counts": src_counts,
        "restored_counts": restored_counts,
    }
