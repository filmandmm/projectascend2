"""Calibration corpus tests: 0% hard false positives & 100% positive recall across all 6 tracks."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

from ascend2.extract import extract_facts_deterministic
from ascend2.policy import load_policy
from ascend2.rank import evaluate_and_rank_posting

CORPUS_PATH = Path(__file__).parent / "calibration_corpus.json"
FIXED_NOW = datetime(2026, 12, 9, 22, 0, 0, tzinfo=UTC)


def _load_corpus() -> list[dict]:
    return json.loads(CORPUS_PATH.read_text(encoding="utf-8"))


def test_calibration_corpus_has_at_least_35_cases():
    corpus = _load_corpus()
    assert len(corpus) >= 35, f"Expected 35+ calibration cases, found {len(corpus)}"


def test_zero_hard_false_positives_and_100_percent_positive_recall():
    corpus = _load_corpus()
    policy = load_policy()

    positives_seen = 0
    positives_recalled = 0
    negatives_seen = 0
    hard_false_positives = 0
    tracks_covered: set[str] = set()
    failures: list[str] = []

    for case in corpus:
        cid = case["id"]
        facts = extract_facts_deterministic(case["posting"])
        dec = evaluate_and_rank_posting(cid, facts, policy, now=FIXED_NOW)

        if case["category"] in {"positive", "uncertainty_3state"}:
            positives_seen += 1
            if dec.bucket == case["expected_bucket"] and not dec.hard_excluded:
                positives_recalled += 1
            else:
                failures.append(
                    f"POSITIVE MISS {cid}: expected bucket={case['expected_bucket']}, "
                    f"got bucket={dec.bucket} ev={dec.ev_score} excl={dec.exclusion_codes}"
                )
            if "expected_track" in case:
                if dec.track_id != case["expected_track"]:
                    failures.append(
                        f"TRACK MISMATCH {cid}: expected {case['expected_track']}, got {dec.track_id}"
                    )
                tracks_covered.add(dec.track_id)
            for expected_ask in case.get("expected_ask_contains", []):
                joined = " | ".join(dec.ask_at_first_contact)
                if expected_ask.lower() not in joined.lower():
                    failures.append(
                        f"MISSING ASK PILL {cid}: expected '{expected_ask}' in {dec.ask_at_first_contact}"
                    )

        elif case["category"] == "hard_negative":
            negatives_seen += 1
            if not dec.hard_excluded or dec.bucket != "excluded":
                hard_false_positives += 1
                failures.append(
                    f"HARD FALSE POSITIVE {cid}: bucket={dec.bucket} hard_excluded={dec.hard_excluded} "
                    f"excl={dec.exclusion_codes}"
                )
            for req_code in case.get("expected_exclusions_include", []):
                if req_code not in dec.exclusion_codes:
                    failures.append(
                        f"EXCLUSION CODE MISS {cid}: expected {req_code} in {dec.exclusion_codes}"
                    )

        elif case["category"] == "source_integrity":
            if dec.bucket != case["expected_bucket"]:
                failures.append(
                    f"SOURCE INTEGRITY MISS {cid}: expected {case['expected_bucket']}, got {dec.bucket}"
                )

        elif case["category"] == "freshness":
            if dec.freshness_tier != case["expected_freshness_tier"]:
                failures.append(
                    f"FRESHNESS MISS {cid}: expected {case['expected_freshness_tier']}, got {dec.freshness_tier}"
                )
            assert dec.age_days is not None and dec.age_days > 80.0

    assert not failures, "\n".join(failures)
    assert negatives_seen >= 15
    assert hard_false_positives == 0
    assert positives_recalled == positives_seen
    assert tracks_covered == {
        "higher_ed_id",
        "edtech_curriculum_pl",
        "edtech_partnerships",
        "edtech_solutions",
        "workforce_pmo_ops",
        "gov_sports_compliance_academy",
    }


def test_generalization_on_unseen_held_out_employers_and_taste_learning(tmp_path: Path):
    """Proves the Taste Model generalizes across completely unseen employers & learns from actions."""
    from ascend2.storage import db_session, get_taste_affinities, record_taste_signal

    policy = load_policy()

    # 5 unseen held-out positives across completely unfamiliar employers (ZERO name memorization!)
    unseen_positives = [
        (
            "unseen_regional_edtech_pd",
            {"stretch", "apply_now"},
            {
                "raw_employer_name": "BrightSprout Learning Collective",
                "title": "Professional Learning Specialist - Pennsylvania",
                "location_raw": "Pennsylvania",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "BrightSprout Learning Collective builds adult educator workshops, coaching frameworks, and "
                    "standards-aligned curriculum adoption programs for public school districts across the country. "
                    "We are hiring a full-time permanent Professional Learning Specialist supporting partner districts "
                    "in the Pennsylvania territory with educator coaching, instructional unit design, and assessment "
                    "iteration. You will collaborate with district curriculum leaders, facilitate adult workshops, and "
                    "use learner performance data to refine implementation playbooks. Salary Range: $84,000 - $96,000/year "
                    "plus comprehensive medical, dental, and retirement benefits."
                ),
            },
        ),
        (
            "unseen_compliance_academy_id",
            {"apply_now"},
            {
                "raw_employer_name": "VeriChain Analytics",
                "title": "Instructional Designer, Regulatory Compliance Training Academy",
                "location_raw": "Remote - US (All 50 States)",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "VeriChain Analytics operates a global training academy delivering regulatory compliance training "
                    "curricula, scenario simulations, and interactive certification courses for investigators and "
                    "public-sector professionals. As a full-time permanent Instructional Designer, you will architect "
                    "end-to-end academy courses, write original assessments, prototype interactive web learning modules, "
                    "and refine instructional materials based on learner completion metrics. 100% remote across all 50 "
                    "states including Kentucky. Base Salary: $98,000 - $115,000/year with comprehensive benefits."
                ),
            },
        ),
        (
            "unseen_digital_agency_pm",
            {"apply_now"},
            {
                "raw_employer_name": "Northstar Creative Digital",
                "title": "Project Manager",
                "location_raw": "Remote - US (All 50 States)",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "Northstar Creative Digital is a remote-first creative operations and web development studio "
                    "building interactive digital campaigns and modern web workflows for mission-driven brands. "
                    "We seek a full-time permanent Project Manager to own cross-functional project schedules, "
                    "stakeholder alignment, workflow automation, resource coordination, and on-time operational "
                    "delivery across design, content, and engineering teams. 100% remote (all 50 states). "
                    "Salary Range: $85,000 - $96,000 annually with full benefits and professional development support."
                ),
            },
        ),
        (
            "unseen_workforce_people_partner",
            {"apply_now"},
            {
                "raw_employer_name": "Pathway Workforce Partners",
                "title": "Senior People and Culture Partner",
                "location_raw": "Remote - US (All 50 States)",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "Pathway Workforce Partners operates adult workforce development, employer training, and career "
                    "readiness programs nationwide. We seek a full-time permanent Senior People and Culture Partner "
                    "advising regional directors and team managers on organizational health, talent development, "
                    "leadership mentoring, confidential personnel records, and fair policy implementation. "
                    "Fully remote across all 50 states including Kentucky. Compensation: $90,000 - $105,000/year "
                    "plus health coverage, paid leave, and retirement matching."
                ),
            },
        ),
        (
            "unseen_sports_ops_training",
            {"apply_now"},
            {
                "raw_employer_name": "CivicGrid Athletic Governance",
                "title": "Operations & Officials Training Coordinator",
                "location_raw": "Remote - US (All 50 States)",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "CivicGrid Athletic Governance administers officiating certification, event operations, "
                    "and regulatory compliance checklists for regional amateur and professional sports leagues. "
                    "We are hiring a full-time permanent Operations & Officials Training Coordinator to design "
                    "structured training modules for licensed officials, coordinate event scheduling and logistics, "
                    "audit eligibility documentation, and resolve compliance deficiencies with event organizers. "
                    "Fully remote across all 50 states. Salary Range: $80,000 - $92,000/year with full benefits."
                ),
            },
        ),
    ]

    for cid, allowed_buckets, posting in unseen_positives:
        facts = extract_facts_deterministic(posting)
        dec = evaluate_and_rank_posting(cid, facts, policy, now=FIXED_NOW)
        assert not dec.hard_excluded, f"Unseen positive wrongly excluded: {cid} ({dec.exclusion_codes})"
        assert dec.bucket in allowed_buckets, f"Unseen positive {cid} got {dec.bucket} (ev={dec.ev_score})"

    # 3 contrasting unseen negatives (MUST ALL BE HARD EXCLUDED — 0% false positives)
    unseen_negatives = [
        (
            "unseen_neg_bank_compliance",
            {
                "raw_employer_name": "First Midwest National Bank",
                "title": "BSA/AML Compliance Officer",
                "location_raw": "Remote - US (All 50 States)",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "First Midwest National Bank is a commercial bank seeking a full-time BSA/AML Compliance Officer "
                    "to manage bank regulatory filings, commercial lending audits, and anti-money laundering controls. "
                    "100% remote. Salary Range: $115,000 - $135,000/year."
                ),
            },
        ),
        (
            "unseen_neg_hospital_pm",
            {
                "raw_employer_name": "Mercy Regional Hospital System",
                "title": "Project Manager",
                "location_raw": "Remote - US (All 50 States)",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "Mercy Regional Hospital System operates acute-care hospitals and clinics. "
                    "We seek a full-time Project Manager to coordinate clinical operations and hospital patient care "
                    "workflows. 100% remote. Salary Range: $95,000 - $110,000/year."
                ),
            },
        ),
        (
            "unseen_neg_explicit_state_residency_ban",
            {
                "raw_employer_name": "BrightSprout Learning Collective",
                "title": "Professional Learning Specialist - Pennsylvania",
                "location_raw": "Pennsylvania",
                "posted_at": "2026-12-09T10:00:00Z",
                "clean_text": (
                    "BrightSprout Learning Collective seeks a full-time Professional Learning Specialist. "
                    "Candidates must reside in PA or NJ for daily on-site district visits. "
                    "Salary Range: $84,000 - $96,000/year."
                ),
            },
        ),
    ]

    for cid, posting in unseen_negatives:
        facts = extract_facts_deterministic(posting)
        dec = evaluate_and_rank_posting(cid, facts, policy, now=FIXED_NOW)
        assert dec.hard_excluded is True and dec.bucket == "excluded", f"Unseen negative leaked: {cid}"

    # Verify transparent action-driven taste learning nudges EV smoothly without overriding hard exclusions
    with db_session(tmp_path / "taste.db") as conn:
        for _ in range(5):
            record_taste_signal(
                conn,
                [("track", "workforce_pmo_ops"), ("domain", "media_digital_ops"), ("pillar", "structured_delivery_pmo_ops")],
                positive=True,
            )
        affinities = get_taste_affinities(conn)
        assert affinities["pillar"]["structured_delivery_pmo_ops"] > 1.0

    pm_facts = extract_facts_deterministic(unseen_positives[2][2])
    base_dec = evaluate_and_rank_posting("taste_cmp", pm_facts, policy, now=FIXED_NOW)
    learned_dec = evaluate_and_rank_posting("taste_cmp", pm_facts, policy, now=FIXED_NOW, taste_affinities=affinities)
    assert learned_dec.ev_score >= base_dec.ev_score
    assert learned_dec.ev_breakdown["taste_multiplier"] > 1.0

    # Learned positive affinity MUST NEVER override a hard exclusion
    hosp_facts = extract_facts_deterministic(unseen_negatives[1][1])
    hosp_dec = evaluate_and_rank_posting("taste_hosp", hosp_facts, policy, now=FIXED_NOW, taste_affinities=affinities)
    assert hosp_dec.hard_excluded is True and hosp_dec.bucket == "excluded"
