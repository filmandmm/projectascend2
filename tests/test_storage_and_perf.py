"""Storage integrity, verified backup/restore & 10,000-posting re-evaluation performance proof."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ascend2.extract import PostingFacts
from ascend2.policy import load_policy
from ascend2.rank import evaluate_and_rank_posting
from ascend2.storage import (
    acquire_session_lock,
    backup_and_verify,
    db_session,
    release_session_lock,
    upsert_posting,
)


def test_sqlite_wal_lock_and_verified_backup_restore(tmp_path: Path):
    db_path = tmp_path / "data" / "ascend2.db"
    backup_dir = tmp_path / "backups"

    with db_session(db_path) as conn:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert str(mode).lower() == "wal"

        # Heartbeat lock prevents concurrent research runs
        assert acquire_session_lock(conn, "worker_A") is True
        assert acquire_session_lock(conn, "worker_B") is False
        release_session_lock(conn, "worker_A")
        assert acquire_session_lock(conn, "worker_B") is True
        release_session_lock(conn, "worker_B")

        upsert_posting(
            conn,
            {
                "posting_id": "p_bak_1",
                "source_key": "greenhouse:newsela:1",
                "raw_employer_name": "Newsela",
                "title": "Solution Architect",
                "location_raw": "Remote - US",
                "url": "https://boards.greenhouse.io/newsela/jobs/1",
                "apply_url": "https://boards.greenhouse.io/newsela/jobs/1",
                "source_type": "greenhouse",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": "Newsela Solution Architect full text " * 25,
            },
        )

    report = backup_and_verify(db_path, backup_dir)
    assert report["ok"] is True
    assert report["integrity_check"] == "ok"
    assert report["source_counts"] == report["restored_counts"]
    assert report["restored_counts"]["postings"] == 1


def test_performance_10000_structured_postings_reevaluate_in_seconds():
    """Proves decoupled PostingFacts -> Policy + EV re-evaluation runs in seconds (not 50 minutes)."""
    policy = load_policy()
    now = datetime(2026, 12, 9, 22, 0, 0, tzinfo=UTC)
    posted_fresh = (now - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")

    templates = [
        PostingFacts(
            employer_name="CommonLit",
            title="Project Manager, Curriculum Adoption",
            domain_category="edtech",
            work_arrangement="remote",
            pay_min=85000.0,
            pay_max=98000.0,
            pay_period="annual",
            employment_type="full_time",
            core_functions=["curriculum_and_assessment", "pmo_program_management"],
            posted_at=posted_fresh,
            meaningful_char_count=800,
        ),
        PostingFacts(
            employer_name="William & Mary",
            title="Associate Program Manager",
            domain_category="higher_ed",
            work_arrangement="onsite",
            remote_explicitly_negated=True,
            office_location="Williamsburg, VA",
            pay_min=43000.0,
            pay_max=54000.0,
            pay_period="annual",
            employment_type="full_time",
            posted_at=posted_fresh,
            meaningful_char_count=800,
        ),
        PostingFacts(
            employer_name="Amplify",
            title="Curriculum Implementation Manager",
            domain_category="edtech",
            work_arrangement="remote",
            us_remote_unenumerated=True,
            employment_type="full_time",
            core_functions=["curriculum_and_assessment", "adult_professional_learning"],
            posted_at=posted_fresh,
            meaningful_char_count=800,
        ),
        PostingFacts(
            employer_name="Farmers Insurance Group",
            title="Operations Manager",
            domain_category="insurance",
            work_arrangement="remote",
            pay_min=95000.0,
            pay_max=110000.0,
            pay_period="annual",
            employment_type="full_time",
            posted_at=posted_fresh,
            meaningful_char_count=800,
        ),
    ]

    t0 = time.perf_counter()
    apply_count = 0
    for i in range(10000):
        dec = evaluate_and_rank_posting(f"perf_{i}", templates[i % 4], policy, now=now)
        if dec.bucket == "apply_now":
            apply_count += 1
    elapsed = time.perf_counter() - t0

    assert apply_count == 5000
    assert elapsed < 5.0, f"10,000 re-evaluations took {elapsed:.2f}s (expected < 5.0s)"


def test_wal_reads_never_block_during_active_write_transaction(tmp_path: Path):
    """Proves read-only db_session calls never acquire write locks or 500 while background sync writes."""
    db_path = tmp_path / "data" / "concurrent.db"
    with db_session(db_path) as conn:
        upsert_posting(
            conn,
            {
                "posting_id": "p_conc_1",
                "source_key": "greenhouse:test:1",
                "raw_employer_name": "CommonLit",
                "title": "Program Manager",
                "location_raw": "Remote - US",
                "url": "https://example.org/1",
                "apply_url": "https://example.org/1",
                "source_type": "greenhouse",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": "CommonLit Program Manager full description " * 20,
            },
        )

    # Open an active write transaction (simulating background research sync)
    with db_session(db_path) as writer:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE postings SET title = 'Program Manager II' WHERE posting_id = 'p_conc_1'")

        # Concurrent read-only db_session MUST succeed immediately without blocking or raising OperationalError
        t0 = time.perf_counter()
        with db_session(db_path) as reader:
            cnt = int(reader.execute("SELECT COUNT(*) FROM postings").fetchone()[0])
        elapsed = time.perf_counter() - t0
        assert cnt == 1
        assert elapsed < 1.0, f"WAL read blocked for {elapsed:.2f}s during active write transaction"
