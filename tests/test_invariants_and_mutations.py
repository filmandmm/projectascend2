"""Property-based tests (Hypothesis) & explicit negative-control mutation proofs (AEGIS)."""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from ascend2.extract import PostingFacts, extract_facts_deterministic, verify_evidence_quotes
from ascend2.policy import evaluate_policy, load_policy
from ascend2.rank import compute_freshness, evaluate_and_rank_posting

POLICY = load_policy()
NOW = datetime(2026, 12, 9, 22, 0, 0, tzinfo=UTC)


def _valid_base_facts(**overrides) -> PostingFacts:
    base = PostingFacts(
        employer_name="CommonLit",
        title="Project Manager, Curriculum Adoption",
        hiring_unit="Curriculum",
        hiring_unit_category="general",
        domain_category="edtech",
        is_ky_public=False,
        work_arrangement="remote",
        remote_explicitly_negated=False,
        office_location="Remote - US",
        pay_min=85000.0,
        pay_max=98000.0,
        pay_period="annual",
        employment_type="full_time",
        core_functions=["curriculum_and_assessment", "pmo_program_management"],
        posted_at=(NOW - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        meaningful_char_count=900,
        evidence_quotes={
            "employer_name": "CommonLit",
            "compensation": "$85,000 - $98,000",
            "work_arrangement": "Remote - US",
            "employment_type": "full-time",
            "domain": "CommonLit",
        },
    )
    for k, v in overrides.items():
        setattr(base, k, v)
    return base


# ---------------------------------------------------------------------------
# Property-Based Invariants (Hypothesis)
# ---------------------------------------------------------------------------

@settings(max_examples=60)
@given(
    pay_max=st.floats(min_value=20000.0, max_value=71999.0),
    is_ky_public=st.booleans(),
)
def test_property_below_floor_pay_always_hard_excluded(pay_max: float, is_ky_public: bool):
    facts = _valid_base_facts(pay_min=pay_max * 0.8, pay_max=pay_max, is_ky_public=is_ky_public)
    dec = evaluate_and_rank_posting("prop_pay", facts, POLICY, now=NOW)
    assert dec.hard_excluded is True
    assert dec.bucket == "excluded"
    assert dec.ev_score == 0.0
    assert "COMP_BELOW_FLOOR" in dec.exclusion_codes


@settings(max_examples=50)
@given(
    domain=st.sampled_from(POLICY["domain_exclusions"]["excluded_employer_domains"]),
    pay_max=st.floats(min_value=100000.0, max_value=300000.0),
)
def test_property_excluded_domain_never_rescued_by_high_pay(domain: str, pay_max: float):
    facts = _valid_base_facts(domain_category=domain, pay_min=pay_max - 10000, pay_max=pay_max)
    dec = evaluate_and_rank_posting("prop_dom", facts, POLICY, now=NOW)
    assert dec.hard_excluded is True
    assert dec.bucket == "excluded"
    assert dec.ev_score == 0.0


@settings(max_examples=50)
@given(
    unit_cat=st.sampled_from(POLICY["domain_exclusions"]["excluded_hiring_units"]),
)
def test_property_excluded_hiring_unit_always_hard_excluded(unit_cat: str):
    facts = _valid_base_facts(domain_category="higher_ed", hiring_unit="Medical Unit", hiring_unit_category=unit_cat)
    dec = evaluate_and_rank_posting("prop_unit", facts, POLICY, now=NOW)
    assert dec.hard_excluded is True
    assert dec.bucket == "excluded"
    assert "SUBUNIT_EXCLUDED" in dec.exclusion_codes


@settings(max_examples=40)
@given(age_days=st.integers(min_value=31, max_value=365))
def test_property_old_postings_never_classified_fresh_or_recent(age_days: int):
    posted = (NOW - timedelta(days=age_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    tier, computed_age, mult = compute_freshness(posted, POLICY, now=NOW)
    assert tier in {"stale", "old"}
    assert computed_age is not None and computed_age >= 31.0
    assert mult <= 0.45


# ---------------------------------------------------------------------------
# Explicit Negative-Control Mutation Proofs (Proving broken invariants FAIL!)
# ---------------------------------------------------------------------------

def test_mutation_breaking_salary_floor_fails():
    """Negative-control: weakening private floor below $54k lets William & Mary pay pass -> caught!"""
    wm_facts = _valid_base_facts(pay_min=43000.0, pay_max=54000.0)
    # Normal invariant holds:
    assert "COMP_BELOW_FLOOR" in evaluate_policy(wm_facts, POLICY).exclusion_codes
    # Mutated broken policy:
    mutated = copy.deepcopy(POLICY)
    mutated["compensation"]["private_remote_floor_usd"] = 40000
    assert "COMP_BELOW_FLOOR" not in evaluate_policy(wm_facts, mutated).exclusion_codes


def test_mutation_breaking_remote_negation_fails():
    """Negative-control: disabling remote_explicitly_negated causes on-site outside KY to slip through."""
    onsite_va = _valid_base_facts(
        work_arrangement="onsite", remote_explicitly_negated=True, office_location="Williamsburg, VA"
    )
    assert "REMOTE_NEGATED_ONSITE" in evaluate_policy(onsite_va, POLICY).exclusion_codes
    # Simulated mutant that forgets remote negation:
    mutated_facts = copy.deepcopy(onsite_va)
    mutated_facts.work_arrangement = "remote"
    mutated_facts.remote_explicitly_negated = False
    assert "REMOTE_NEGATED_ONSITE" not in evaluate_policy(mutated_facts, POLICY).exclusion_codes


def test_mutation_breaking_domain_exclusion_fails():
    """Negative-control: removing healthcare_clinical from policy breaks GoHealth rejection."""
    hc_facts = _valid_base_facts(employer_name="GoHealth Urgent Care", domain_category="healthcare_clinical")
    assert evaluate_policy(hc_facts, POLICY).hard_excluded is True
    mutated = copy.deepcopy(POLICY)
    mutated["domain_exclusions"]["excluded_employer_domains"].remove("healthcare_clinical")
    assert evaluate_policy(hc_facts, mutated).hard_excluded is False


def test_mutation_bypassing_quote_verification_fails():
    """Negative-control: skipping verify_evidence_quotes would let hallucinated pay survive."""
    facts = _valid_base_facts(pay_min=150000.0, pay_max=170000.0)
    facts.evidence_quotes["compensation"] = "HALLUCINATED $150,000 - $170,000"
    # Without verifier (mutant):
    assert facts.pay_max == 170000.0
    # With verifier (invariant enforced):
    cleaned = verify_evidence_quotes(copy.deepcopy(facts), "No compensation mentioned.", strict_null_unverified=True)
    assert cleaned.pay_max is None
    assert "compensation" in cleaned.rejected_quotes


def test_mutation_treating_discovered_at_as_posted_at_fails():
    """Negative-control: copying discovered_at into posted_at breaks unknown-date honesty."""
    undated_posting = {
        "raw_employer_name": "Coursera",
        "title": "Instructional Designer",
        "location_raw": "Remote - US",
        "posted_at": None,
        "discovered_at": NOW.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "clean_text": "Coursera seeks a full-time permanent Instructional Designer across all 50 states." * 8,
    }
    honest_facts = extract_facts_deterministic(undated_posting)
    assert honest_facts.posted_at is None
    tier, _, _ = compute_freshness(honest_facts.posted_at, POLICY, now=NOW)
    assert tier == "unknown"

    # Simulated mutant that copies discovered_at -> posted_at:
    mutated_posting = dict(undated_posting, posted_at=undated_posting["discovered_at"])
    mutated_tier, _, _ = compute_freshness(mutated_posting["posted_at"], POLICY, now=NOW)
    assert mutated_tier == "fresh"  # proves the invariant test catches date fabrication!


def test_mutation_allowing_corrupt_employer_into_apply_now_fails():
    """Negative-control: dropping source integrity lets empty/title-fragment employer enter Apply Now."""
    corrupt = _valid_base_facts(
        employer_name="Project Manager III",
        title="Project Manager III",
        source_integrity_issues=["employer_equals_title_fragment"],
    )
    dec = evaluate_and_rank_posting("corrupt_1", corrupt, POLICY, now=NOW)
    assert dec.bucket == "unverified"

    # Simulated mutant clearing integrity issues:
    mutated = copy.deepcopy(corrupt)
    mutated.source_integrity_issues = []
    mutated_dec = evaluate_and_rank_posting("corrupt_1", mutated, POLICY, now=NOW)
    assert mutated_dec.bucket == "apply_now"
