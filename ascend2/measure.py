"""Measurement, weekly stratified sampling, shadow diffing & extraction benchmark (Owner: measure).

First-class product feature (Layer 2):
- Picks ~30 stratified postings/week across Apply Now, Stretch, Unverified, and each exclusion code.
- Computes Precision (% of Apply Now labeled would_apply) and False-Negative / Hide Rate
  (% of would_apply hidden, broken down by the exact rule that hid them).
- Pre-release Verdict-Flip Diff (`policy diff` / `shadow compare`) previews every verdict flip
  before a candidate policy YAML is promoted.
- Decoupled Extraction-Accuracy Benchmark evaluates extractor field fidelity and quote
  verification separately from policy judgment.
"""

from __future__ import annotations

import json
import sqlite3
from collections import Counter, defaultdict
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from ascend2.extract import PostingFacts, extract_facts_deterministic
from ascend2.policy import load_policy
from ascend2.rank import evaluate_and_rank_posting
from ascend2.storage import get_base_rates, utc_now_iso


def current_week_key(now: datetime | None = None) -> str:
    dt = now or datetime.now(UTC)
    iso_year, iso_week, _ = dt.isocalendar()
    return f"{iso_year}-W{iso_week:02d}"


def build_weekly_stratified_sample(
    conn: sqlite3.Connection,
    sample_size: int = 30,
    week_key: str | None = None,
) -> list[dict[str, Any]]:
    """Select ~30 postings stratified across apply_now, stretch, unverified, and exclusion rules."""
    wk = week_key or current_week_key()
    already_labeled = {
        str(r["posting_id"])
        for r in conn.execute("SELECT posting_id FROM labels WHERE week_key = ?", (wk,)).fetchall()
    }

    rows = conn.execute(
        """
        SELECT p.posting_id, p.raw_employer_name, p.title, p.location_raw, p.url, p.posted_at,
               e.bucket, e.ev_score, e.track_id, e.freshness_tier, e.exclusion_codes_json,
               e.ask_at_first_contact_json, f.facts_json, f.evidence_quotes_json
        FROM postings p
        JOIN evaluations e ON e.posting_id = p.posting_id
        LEFT JOIN posting_facts f ON f.posting_id = p.posting_id
        WHERE p.status = 'active'
        ORDER BY e.ev_score DESC, p.discovered_at DESC
        """
    ).fetchall()

    strata: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        pid = str(row["posting_id"])
        if pid in already_labeled:
            continue
        bucket = str(row["bucket"])
        excl_codes = json.loads(row["exclusion_codes_json"] or "[]")
        stratum = f"excluded:{excl_codes[0]}" if bucket == "excluded" and excl_codes else bucket
        strata[stratum].append(
            {
                "posting_id": pid,
                "employer": row["raw_employer_name"],
                "title": row["title"],
                "location": row["location_raw"],
                "url": row["url"],
                "posted_at": row["posted_at"],
                "bucket": bucket,
                "stratum": stratum,
                "ev_score": float(row["ev_score"]),
                "track_id": row["track_id"],
                "freshness_tier": row["freshness_tier"],
                "exclusion_codes": excl_codes,
                "ask_at_first_contact": json.loads(row["ask_at_first_contact_json"] or "[]"),
                "evidence_quotes": json.loads(row["evidence_quotes_json"] or "{}"),
            }
        )

    # Round-robin stratified selection ensuring apply_now and stretch get strong representation
    selected: list[dict[str, Any]] = []
    priority_order = ["apply_now", "stretch", "unverified"] + sorted(
        k for k in strata if k not in {"apply_now", "stretch", "unverified"}
    )

    # Allocate up to 10 from apply_now, 6 from stretch, then round-robin the rest
    quotas = {"apply_now": max(6, sample_size // 3), "stretch": max(4, sample_size // 5)}
    for key, quota in quotas.items():
        if key in strata:
            take = strata[key][:quota]
            selected.extend(take)
            strata[key] = strata[key][quota:]

    while len(selected) < sample_size:
        progressed = False
        for key in priority_order:
            if strata.get(key) and len(selected) < sample_size:
                selected.append(strata[key].pop(0))
                progressed = True
        if not progressed:
            break

    return selected


def record_label(
    conn: sqlite3.Connection,
    posting_id: str,
    verdict: str,
    reason: str = "",
    week_key: str | None = None,
) -> dict[str, Any]:
    """Record a 2-click human ground-truth label ('would_apply' | 'wouldnt_apply')."""
    if verdict not in {"would_apply", "wouldnt_apply"}:
        raise ValueError("verdict must be 'would_apply' or 'wouldnt_apply'")
    wk = week_key or current_week_key()
    ev = conn.execute(
        "SELECT policy_version, bucket, exclusion_codes_json FROM evaluations WHERE posting_id = ?",
        (posting_id,),
    ).fetchone()
    if not ev:
        raise KeyError(f"Posting {posting_id} has no evaluation")

    excl_codes = json.loads(ev["exclusion_codes_json"] or "[]")
    stratum = f"excluded:{excl_codes[0]}" if ev["bucket"] == "excluded" and excl_codes else ev["bucket"]
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO labels (
            posting_id, week_key, stratum, verdict, reason,
            policy_version, bucket_at_label, exclusion_codes_at_label, labeled_at
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(posting_id, week_key) DO UPDATE SET
            verdict = excluded.verdict,
            reason = excluded.reason,
            labeled_at = excluded.labeled_at
        """,
        (
            posting_id,
            wk,
            stratum,
            verdict,
            reason.strip(),
            ev["policy_version"],
            ev["bucket"],
            ev["exclusion_codes_json"],
            now,
        ),
    )
    conn.commit()
    return {
        "posting_id": posting_id,
        "week_key": wk,
        "verdict": verdict,
        "reason": reason.strip(),
        "bucket_at_label": ev["bucket"],
    }


def compute_measurement_metrics(conn: sqlite3.Connection) -> dict[str, Any]:
    """Compute Precision (% Apply Now agreed) and False-Negative / Hide Rate by exact rule."""
    rows = conn.execute(
        """
        SELECT l.posting_id, l.week_key, l.verdict, l.reason, l.bucket_at_label,
               l.exclusion_codes_at_label, e.bucket AS current_bucket,
               e.exclusion_codes_json AS current_exclusions, e.track_id
        FROM labels l
        LEFT JOIN evaluations e ON e.posting_id = l.posting_id
        ORDER BY l.labeled_at DESC
        """
    ).fetchall()

    total_labels = len(rows)
    apply_now_total = 0
    apply_now_agreed = 0
    would_apply_total = 0
    hidden_would_apply = 0
    hidden_by_rule: Counter[str] = Counter()
    weekly_trend: dict[str, dict[str, int]] = defaultdict(
        lambda: {"labeled": 0, "apply_now": 0, "apply_now_agreed": 0, "would_apply": 0, "hidden": 0}
    )

    for r in rows:
        wk = str(r["week_key"])
        bucket = str(r["current_bucket"] or r["bucket_at_label"])
        excl = json.loads(r["current_exclusions"] or r["exclusion_codes_at_label"] or "[]")
        verdict = str(r["verdict"])

        weekly_trend[wk]["labeled"] += 1
        if bucket == "apply_now":
            apply_now_total += 1
            weekly_trend[wk]["apply_now"] += 1
            if verdict == "would_apply":
                apply_now_agreed += 1
                weekly_trend[wk]["apply_now_agreed"] += 1

        if verdict == "would_apply":
            would_apply_total += 1
            weekly_trend[wk]["would_apply"] += 1
            if bucket in {"excluded", "unverified"}:
                hidden_would_apply += 1
                weekly_trend[wk]["hidden"] += 1
                rule_key = excl[0] if excl else bucket.upper()
                hidden_by_rule[rule_key] += 1

    precision = round(apply_now_agreed / apply_now_total, 4) if apply_now_total else None
    fn_hide_rate = round(hidden_would_apply / would_apply_total, 4) if would_apply_total else None

    return {
        "total_labels": total_labels,
        "apply_now_labeled": apply_now_total,
        "apply_now_precision": precision,
        "would_apply_total": would_apply_total,
        "hidden_would_apply": hidden_would_apply,
        "false_negative_hide_rate": fn_hide_rate,
        "hidden_by_rule": dict(hidden_by_rule),
        "weekly_trend": dict(sorted(weekly_trend.items())),
    }


def policy_diff(
    conn: sqlite3.Connection,
    candidate_policy: dict[str, Any],
    baseline_policy: dict[str, Any] | None = None,
    labeled_only: bool = False,
) -> dict[str, Any]:
    """Compare baseline policy vs candidate policy across stored PostingFacts (shadow mode).

    Outputs exact verdict flips ("Flips N verdicts: ...") plus impact on labeled ground truth.
    """
    base_pol = baseline_policy or load_policy()
    base_rates = get_base_rates(conn)

    if labeled_only:
        query = """
            SELECT p.posting_id, p.raw_employer_name, p.title, f.facts_json, l.verdict AS human_verdict
            FROM labels l
            JOIN postings p ON p.posting_id = l.posting_id
            JOIN posting_facts f ON f.posting_id = l.posting_id
        """
    else:
        query = """
            SELECT p.posting_id, p.raw_employer_name, p.title, f.facts_json,
                   (SELECT verdict FROM labels WHERE posting_id = p.posting_id ORDER BY labeled_at DESC LIMIT 1) AS human_verdict
            FROM postings p
            JOIN posting_facts f ON f.posting_id = p.posting_id
            WHERE p.status = 'active'
        """

    rows = conn.execute(query).fetchall()
    flips: list[dict[str, Any]] = []
    bucket_transitions: Counter[str] = Counter()
    human_improvements = 0
    human_regressions = 0

    for row in rows:
        pid = str(row["posting_id"])
        facts = PostingFacts.from_dict(json.loads(row["facts_json"]))
        old_dec = evaluate_and_rank_posting(pid, facts, base_pol, base_rates=base_rates)
        new_dec = evaluate_and_rank_posting(pid, facts, candidate_policy, base_rates=base_rates)
        if old_dec.bucket != new_dec.bucket or old_dec.exclusion_codes != new_dec.exclusion_codes:
            trans = f"{old_dec.bucket} -> {new_dec.bucket}"
            bucket_transitions[trans] += 1
            human = row["human_verdict"]
            if human == "would_apply":
                if old_dec.bucket != "apply_now" and new_dec.bucket == "apply_now":
                    human_improvements += 1
                elif old_dec.bucket == "apply_now" and new_dec.bucket != "apply_now":
                    human_regressions += 1
            elif human == "wouldnt_apply":
                if old_dec.bucket == "apply_now" and new_dec.bucket != "apply_now":
                    human_improvements += 1
                elif old_dec.bucket != "apply_now" and new_dec.bucket == "apply_now":
                    human_regressions += 1

            flips.append(
                {
                    "posting_id": pid,
                    "employer": row["raw_employer_name"],
                    "title": row["title"],
                    "old_bucket": old_dec.bucket,
                    "new_bucket": new_dec.bucket,
                    "old_ev": old_dec.ev_score,
                    "new_ev": new_dec.ev_score,
                    "old_exclusions": list(old_dec.exclusion_codes),
                    "new_exclusions": list(new_dec.exclusion_codes),
                    "human_verdict": human,
                }
            )

    summary = f"Flips {len(flips)} verdicts across {len(rows)} postings"
    if flips:
        top_parts = [f"{k} ({v})" for k, v in bucket_transitions.most_common(5)]
        summary += ": " + ", ".join(top_parts)

    return {
        "summary": summary,
        "evaluated_count": len(rows),
        "flip_count": len(flips),
        "bucket_transitions": dict(bucket_transitions),
        "human_labeled_improvements": human_improvements,
        "human_labeled_regressions": human_regressions,
        "flips": flips,
    }


def run_extraction_accuracy_benchmark(corpus_path: Path) -> dict[str, Any]:
    """Decoupled extraction-accuracy benchmark separate from policy-judgment accuracy."""
    cases = json.loads(corpus_path.read_text(encoding="utf-8"))
    field_checks = 0
    field_matches = 0
    per_field_hits: Counter[str] = Counter()
    per_field_totals: Counter[str] = Counter()
    quote_verified_count = 0
    quote_total_count = 0
    mismatches: list[dict[str, Any]] = []

    for case in cases:
        expected_extract = case.get("expected_extraction")
        if not expected_extract:
            continue
        facts = extract_facts_deterministic(case["posting"], segment_hint=case.get("segment_hint", ""))
        quote_total_count += len(facts.evidence_quotes) + len(facts.rejected_quotes)
        quote_verified_count += len(facts.evidence_quotes)

        for field_name, exp_val in expected_extract.items():
            field_checks += 1
            per_field_totals[field_name] += 1
            actual = getattr(facts, field_name)
            matched = actual == exp_val
            if matched:
                field_matches += 1
                per_field_hits[field_name] += 1
            else:
                mismatches.append(
                    {
                        "case_id": case["id"],
                        "field": field_name,
                        "expected": exp_val,
                        "actual": actual,
                    }
                )

    per_field_accuracy = {
        k: round(per_field_hits[k] / per_field_totals[k], 4) for k in sorted(per_field_totals)
    }
    overall = round(field_matches / field_checks, 4) if field_checks else 1.0
    quote_integrity = round(quote_verified_count / quote_total_count, 4) if quote_total_count else 1.0
    return {
        "cases_evaluated": sum(1 for c in cases if c.get("expected_extraction")),
        "field_checks": field_checks,
        "field_matches": field_matches,
        "overall_field_accuracy": overall,
        "per_field_accuracy": per_field_accuracy,
        "quote_verification_rate": quote_integrity,
        "mismatches": mismatches,
    }
