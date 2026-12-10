"""Tests for weekly stratified measurement, precision/FN metrics & policy shadow diff."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from ascend2.coverage import evaluate_all_postings
from ascend2.measure import (
    build_weekly_stratified_sample,
    compute_measurement_metrics,
    policy_diff,
    record_label,
)
from ascend2.policy import load_policy
from ascend2.storage import db_session, upsert_posting

CORPUS_PATH = Path(__file__).parent / "calibration_corpus.json"


def _seed_db_from_corpus(db_path: Path) -> None:
    corpus = json.loads(CORPUS_PATH.read_text(encoding="utf-8"))
    with db_session(db_path) as conn:
        for case in corpus:
            p = dict(case["posting"])
            p["posting_id"] = case["id"]
            p["source_key"] = f"corpus:{case['id']}"
            p["url"] = f"https://example.org/jobs/{case['id']}"
            p["apply_url"] = p["url"]
            p["source_type"] = "greenhouse"
            upsert_posting(conn, p)
        evaluate_all_postings(conn, policy=load_policy())


def test_weekly_stratified_sample_and_metrics(tmp_path: Path):
    db_path = tmp_path / "measure.db"
    _seed_db_from_corpus(db_path)

    with db_session(db_path) as conn:
        sample = build_weekly_stratified_sample(conn, sample_size=25)
        assert len(sample) >= 20
        strata = {s["stratum"] for s in sample}
        assert "apply_now" in strata
        assert any(st.startswith("excluded:") for st in strata)

        # Label 2 Apply Now positives as would_apply and 1 excluded role as would_apply (simulated FN)
        apply_ids = [s["posting_id"] for s in sample if s["bucket"] == "apply_now"][:2]
        excl_id = [s["posting_id"] for s in sample if s["bucket"] == "excluded"][0]
        for pid in apply_ids:
            record_label(conn, pid, "would_apply", reason="Strong fit")
        record_label(conn, excl_id, "would_apply", reason="Testing FN tracking")

        metrics = compute_measurement_metrics(conn)
        assert metrics["total_labels"] == 3
        assert metrics["apply_now_precision"] == 1.0
        assert metrics["hidden_would_apply"] == 1
        assert metrics["false_negative_hide_rate"] == round(1 / 3, 4)
        assert len(metrics["hidden_by_rule"]) == 1


def test_policy_diff_reports_exact_verdict_flips_on_rule_tweak(tmp_path: Path):
    db_path = tmp_path / "diff.db"
    _seed_db_from_corpus(db_path)

    base_policy = load_policy()
    cand_policy = copy.deepcopy(base_policy)
    # Raise private floor from $72k to $100k — should flip multiple Apply Now jobs to excluded
    cand_policy["compensation"]["private_remote_floor_usd"] = 100000

    with db_session(db_path) as conn:
        diff = policy_diff(conn, cand_policy, baseline_policy=base_policy, labeled_only=False)

    assert diff["flip_count"] >= 5
    assert diff["summary"].startswith(f"Flips {diff['flip_count']} verdicts")
    assert any(f["old_bucket"] == "apply_now" and f["new_bucket"] == "excluded" for f in diff["flips"])
