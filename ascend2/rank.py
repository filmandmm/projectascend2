"""Transparent 3-state Expected Value (EV) ranker & honest freshness engine (Owner: rank).

Core invariants (ADR-002 & ADR-004):
- Hard FAIL from policy.py -> ALWAYS bucket='excluded', ev_score=0.0 (NO EV score can override).
- Corrupt/missing source -> bucket='unverified' (NEVER 'apply_now').
- Legitimate UNKNOWN omissions -> multiply EV by empirical base-rate probability (never block)
  and expose honest "Ask at first contact" pills.
- Freshness strictly uses verified employer posted_at (NEVER discovered_at or Greenhouse updated_at).
- Pure in-memory evaluation of 10,000+ PostingFacts completes in < 2 seconds.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any

from ascend2.extract import PostingFacts
from ascend2.policy import PolicyEvaluation, evaluate_policy
from ascend2.profile import CAREER_TRACKS


@dataclass(frozen=True)
class RankedDecision:
    posting_id: str
    policy_version: str
    bucket: str  # apply_now | stretch | unverified | excluded
    hard_excluded: bool
    exclusion_codes: tuple[str, ...]
    conditions: tuple[dict[str, Any], ...]
    ask_at_first_contact: tuple[str, ...]
    track_id: str
    freshness_tier: str  # fresh | recent | active | stale | old | unknown
    age_days: float | None
    ev_score: float
    ev_breakdown: dict[str, Any]

    def to_storage_dict(self) -> dict[str, Any]:
        return {
            "posting_id": self.posting_id,
            "policy_version": self.policy_version,
            "bucket": self.bucket,
            "hard_excluded": self.hard_excluded,
            "exclusion_codes": list(self.exclusion_codes),
            "conditions": list(self.conditions),
            "ask_at_first_contact": list(self.ask_at_first_contact),
            "track_id": self.track_id,
            "freshness_tier": self.freshness_tier,
            "ev_score": self.ev_score,
            "ev_breakdown": self.ev_breakdown,
        }

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def compute_freshness(
    posted_at: str | None,
    policy: dict[str, Any],
    now: datetime | None = None,
) -> tuple[str, float | None, float]:
    """Compute honest freshness tier & EV multiplier strictly from employer posted_at."""
    ev_cfg = policy["ev_ranking"]
    mults = ev_cfg["freshness_multipliers"]
    stale_days = float(ev_cfg.get("stale_after_days", 30))
    old_days = float(ev_cfg.get("old_after_days", 60))

    if not posted_at:
        return "unknown", None, float(mults.get("unknown", 0.80))

    ref_now = now or datetime.now(UTC)
    try:
        dt = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
    except ValueError:
        return "unknown", None, float(mults.get("unknown", 0.80))

    age_days = max(0.0, (ref_now - dt).total_seconds() / 86400.0)
    if age_days <= 3.0:
        tier = "fresh"
    elif age_days <= 7.0:
        tier = "recent"
    elif age_days <= stale_days:
        tier = "active"
    elif age_days <= old_days:
        tier = "stale"
    else:
        tier = "old"
    return tier, round(age_days, 2), float(mults.get(tier, 1.0))


def extract_functional_pillars(facts: PostingFacts) -> list[str]:
    """Map verified PostingFacts onto Cedric's 5 core functional taste pillars (zero employer memorization)."""
    fns = set(facts.core_functions)
    title_low = facts.title.lower()
    pillars: list[str] = []

    if (
        fns & {"instructional_design", "curriculum_and_assessment", "adult_professional_learning"}
        or any(k in title_low for k in ("instructional", "curriculum", "academy", "learning", "educational developer", "training"))
    ):
        pillars.append("building_learning_programs")

    if (
        "district_partnerships" in fns
        or any(k in title_low for k in ("partner success", "customer success", "district partnership", "client success", "enablement", "onboarding"))
    ):
        pillars.append("enabling_partners_teams")

    if (
        "pmo_program_management" in fns
        or any(k in title_low for k in ("project manager", "program manager", "program coordinator", "pmo", "operations manager", "strategic projects"))
    ):
        pillars.append("structured_delivery_pmo_ops")

    if (
        "people_culture_workforce" in fns
        or any(k in title_low for k in ("people and culture", "people partner", "hr business partner", "workforce", "talent development"))
    ):
        pillars.append("people_culture_workforce")

    if (
        "edtech_solutions_analytics" in fns
        or any(k in title_low for k in ("solution architect", "solutions architect", "learning analytics", "implementation", "educational technology"))
    ):
        pillars.append("tech_enabled_solutions_analytics")

    return pillars


def classify_career_track(facts: PostingFacts) -> tuple[str, float, list[str]]:
    """Assign the best-matching career track and transparent fit score purely from functional DNA (no employer whitelist)."""
    title_low = facts.title.lower()
    unit_low = facts.hiring_unit.lower()
    fns = set(facts.core_functions)

    best_track = "general_aligned"
    best_score = 0.0
    best_reasons: list[str] = []

    domain_track_bonus: dict[str, dict[str, float]] = {
        "higher_ed": {"higher_ed_id": 22.0, "edtech_curriculum_pl": 8.0, "workforce_pmo_ops": 8.0},
        "edtech": {
            "edtech_curriculum_pl": 20.0,
            "edtech_partnerships": 18.0,
            "edtech_solutions": 18.0,
            "higher_ed_id": 10.0,
        },
        "workforce_services": {"workforce_pmo_ops": 22.0, "edtech_curriculum_pl": 8.0},
        "ky_public_agency": {"gov_sports_compliance_academy": 24.0, "workforce_pmo_ops": 12.0},
        "sports_governance": {"gov_sports_compliance_academy": 22.0, "workforce_pmo_ops": 14.0},
        "tech_compliance_academy": {"gov_sports_compliance_academy": 26.0, "higher_ed_id": 12.0},
        "media_digital_ops": {"workforce_pmo_ops": 18.0},
        "civic_nonprofit": {"workforce_pmo_ops": 16.0, "edtech_partnerships": 12.0, "edtech_curriculum_pl": 10.0},
        "general_business": {"workforce_pmo_ops": 14.0, "edtech_partnerships": 10.0, "edtech_solutions": 10.0},
    }

    fn_track_bonus: dict[str, dict[str, float]] = {
        "instructional_design": {"higher_ed_id": 26.0, "edtech_curriculum_pl": 18.0, "gov_sports_compliance_academy": 14.0},
        "curriculum_and_assessment": {"edtech_curriculum_pl": 26.0, "higher_ed_id": 18.0},
        "adult_professional_learning": {"edtech_curriculum_pl": 22.0, "higher_ed_id": 16.0},
        "district_partnerships": {"edtech_partnerships": 30.0, "edtech_curriculum_pl": 12.0},
        "edtech_solutions_analytics": {"edtech_solutions": 30.0, "edtech_curriculum_pl": 10.0},
        "pmo_program_management": {"workforce_pmo_ops": 26.0, "gov_sports_compliance_academy": 16.0, "edtech_curriculum_pl": 10.0},
        "people_culture_workforce": {"workforce_pmo_ops": 26.0},
        "regulatory_compliance_admin": {"gov_sports_compliance_academy": 28.0, "workforce_pmo_ops": 10.0},
    }

    for track in CAREER_TRACKS:
        score = 34.0
        reasons: list[str] = []

        title_hits = [sig for sig in track.title_signals if sig in title_low]
        if title_hits:
            score += min(34.0, 22.0 + 6.0 * (len(title_hits) - 1))
            reasons.append(f"Title match: {', '.join(title_hits[:3])}")

        dom_bonus = domain_track_bonus.get(facts.domain_category, {}).get(track.track_id, 0.0)
        if dom_bonus:
            score += dom_bonus
            reasons.append(f"Domain alignment ({facts.domain_category})")

        fn_total = 0.0
        matched_fns: list[str] = []
        for fn in fns:
            b = fn_track_bonus.get(fn, {}).get(track.track_id, 0.0)
            if b > 0:
                fn_total += b
                matched_fns.append(fn)
        if fn_total > 0:
            score += min(30.0, fn_total)
            reasons.append(f"Core duties: {', '.join(matched_fns[:3])}")

        # Higher-ed CTL / educational development unit boost
        if track.track_id == "higher_ed_id" and any(
            k in unit_low for k in ("teaching", "learning", "education", "academic", "online", "provost")
        ):
            score += 10.0
            reasons.append(f"Target university unit ({facts.hiring_unit})")

        capped = min(100.0, score)
        if capped > best_score:
            best_score = capped
            best_track = track.track_id
            best_reasons = reasons

    # If no track had any title/function/domain match, demote to general_aligned with conservative score
    if not best_reasons:
        return "general_aligned", 28.0, ["No direct alignment to the 5 functional taste pillars"]

    return best_track, round(best_score, 2), best_reasons


def rank_posting(
    posting_id: str,
    facts: PostingFacts,
    policy: dict[str, Any],
    base_rates: dict[str, float] | None = None,
    now: datetime | None = None,
    policy_eval: PolicyEvaluation | None = None,
    taste_affinities: dict[str, dict[str, float]] | None = None,
) -> RankedDecision:
    """Compute final bucket and transparent Expected Value score from PolicyEvaluation + PostingFacts + Learned Taste."""
    ev_cfg = policy["ev_ranking"]
    pe = policy_eval or evaluate_policy(facts, policy)
    freshness_tier, age_days, freshness_mult = compute_freshness(facts.posted_at, policy, now=now)
    track_id, fit_score, fit_reasons = classify_career_track(facts)
    pillars = extract_functional_pillars(facts)
    is_exploration_pick = (
        bool(pillars)
        and facts.domain_category in {"general_business", "media_digital_ops", "civic_nonprofit", "sports_governance"}
    )

    # 1. Hard deterministic exclusion: ZERO override possible
    if pe.hard_excluded:
        return RankedDecision(
            posting_id=posting_id,
            policy_version=pe.policy_version,
            bucket="excluded",
            hard_excluded=True,
            exclusion_codes=pe.exclusion_codes,
            conditions=tuple(c.to_dict() for c in pe.conditions),
            ask_at_first_contact=(),
            track_id=track_id,
            freshness_tier=freshness_tier,
            age_days=age_days,
            ev_score=0.0,
            ev_breakdown={
                "fit_score": fit_score,
                "track_weight": 0.0,
                "uncertainty_multiplier": 0.0,
                "freshness_multiplier": freshness_mult,
                "hard_excluded_by": list(pe.exclusion_codes),
                "fit_reasons": fit_reasons,
            },
        )

    # 2. Source/Attribution integrity hold: NEVER enters Apply Now
    if pe.source_unverified:
        return RankedDecision(
            posting_id=posting_id,
            policy_version=pe.policy_version,
            bucket="unverified",
            hard_excluded=False,
            exclusion_codes=("UNVERIFIED_SOURCE",),
            conditions=tuple(c.to_dict() for c in pe.conditions),
            ask_at_first_contact=pe.ask_at_first_contact,
            track_id=track_id,
            freshness_tier=freshness_tier,
            age_days=age_days,
            ev_score=0.0,
            ev_breakdown={
                "fit_score": fit_score,
                "source_integrity_issues": list(facts.source_integrity_issues),
                "freshness_multiplier": freshness_mult,
                "fit_reasons": fit_reasons,
            },
        )

    # 3. 3-State Expected Value Computation
    priors = dict(ev_cfg.get("base_rate_priors", {}))
    if base_rates:
        priors.update(base_rates)

    uncertainty_mult = 1.0
    uncertainty_factors: dict[str, float] = {}
    for uk in pe.unknown_keys:
        p = float(priors.get(uk, 0.75))
        uncertainty_mult *= p
        uncertainty_factors[uk] = round(p, 4)

    # Floor uncertainty multiplier mildly so legitimate multi-unknown US-remote roles stay inspectable
    uncertainty_mult = max(0.62, round(uncertainty_mult, 4))

    track_weights = ev_cfg.get("track_weights", {})
    track_weight = float(track_weights.get(track_id, 0.72))

    # Hybrid secondary penalty (remote preferred; hybrid viable if compatible)
    arrangement_mult = 0.90 if facts.work_arrangement == "hybrid" else 1.00

    # Realism & "Easily Applicable" calibration (routes executive/DevOps/SaaS-stretch roles cleanly to Stretch
    # so Apply Now stays 100% genuinely, realistically applicable to Cedric's verified background!)
    max_req_years = max(facts.required_years_by_function.values(), default=0)
    title_low = facts.title.lower()
    stretch_reasons: list[str] = []
    if max_req_years >= 10:
        stretch_reasons.append(f"Requests {max_req_years}+ years experience (credible stretch)")
    if facts.territory_ambiguous:
        stretch_reasons.append("Regional territory nuance — verify Kentucky residence eligibility")
    if facts.work_arrangement == "hybrid":
        comp_floor_hyb = float(policy["compensation"].get("hybrid_attractive_floor_usd", 85000))
        if facts.pay_max is not None and facts.pay_period == "annual" and facts.pay_max < comp_floor_hyb:
            stretch_reasons.append(f"Hybrid role below ${comp_floor_hyb:,.0f} hybrid target")
    if (
        re.search(r"\b(?:staff\s+technical\s+program|technical\s+program\s+manager\s+(?:ii|iii|iv|sr|senior)|lead,\s*technical\s+services)\b", title_low)
        and facts.domain_category not in {"edtech", "higher_ed"}
    ):
        stretch_reasons.append("Engineering/technical-services TPM pedigree (high-upside stretch)")
    if (
        re.search(r"\bsolutions?\s+architect\b", title_low)
        and facts.domain_category not in {"edtech", "higher_ed"}
    ):
        stretch_reasons.append("Non-EdTech enterprise Solutions Architect (technical stretch)")
    if re.search(r"\b(?:senior\s+product\s+manager|principal\s+customer\s+success|global\s+director|director\s+of\s+marketing|customer\s+marketing\s+manager)\b", title_low):
        stretch_reasons.append("Senior/specialized SaaS leadership title (credible stretch)")
    if (
        facts.pay_min is not None
        and facts.pay_period == "annual"
        and facts.pay_min >= 160000
        and facts.domain_category not in {"edtech"}
    ):
        stretch_reasons.append("Executive-band compensation tier ($160k+ base — ambitious stretch)")
    if (
        re.search(r"\b(?:buildkite|ci/cd|devops|kubernetes|devsecops)\b", f"{facts.employer_name} {facts.title}".lower())
        and facts.domain_category not in {"edtech", "higher_ed"}
    ):
        stretch_reasons.append("Developer-tooling/DevOps domain (adjacent stretch)")
    if re.search(
        r"\bap\s+(?:calculus|physics|chemistry|biology|science|computer\s+science|statistics)\b",
        title_low,
    ):
        stretch_reasons.append("Subject-specific STEM AP specialization (credible stretch)")

    # Compensation upside bonus (verified strong pay boosts EV)
    comp_bonus = 1.0
    if facts.pay_max is not None and facts.pay_period == "annual":
        if facts.pay_max >= 95000:
            comp_bonus = 1.08
        elif facts.pay_max >= 82000:
            comp_bonus = 1.04

    # Learned empirical taste multiplier (transparent action-driven shrinkage; never overrides hard FAIL)
    taste_mult = 1.0
    if taste_affinities:
        t_factors: list[float] = []
        t_track = taste_affinities.get("track", {}).get(track_id)
        if t_track is not None:
            t_factors.append(float(t_track))
        t_dom = taste_affinities.get("domain", {}).get(facts.domain_category)
        if t_dom is not None:
            t_factors.append(float(t_dom))
        for pil in pillars:
            t_pil = taste_affinities.get("pillar", {}).get(pil)
            if t_pil is not None:
                t_factors.append(float(t_pil))
        if t_factors:
            taste_mult = round(max(0.82, min(1.18, sum(t_factors) / len(t_factors))), 4)

    raw_ev = (
        fit_score
        * track_weight
        * uncertainty_mult
        * freshness_mult
        * arrangement_mult
        * comp_bonus
        * taste_mult
    )
    ev_score = round(min(100.0, max(0.0, raw_ev)), 2)

    apply_now_threshold = float(ev_cfg.get("apply_now_threshold", 50.0))
    stretch_threshold = float(ev_cfg.get("stretch_threshold", 40.0))

    # Determine actionable bucket
    if stretch_reasons and ev_score >= stretch_threshold:
        bucket = "stretch"
    elif ev_score >= apply_now_threshold:
        bucket = "apply_now"
    elif ev_score >= stretch_threshold:
        bucket = "stretch"
    else:
        bucket = "stretch" if (freshness_tier in {"stale", "old"} and fit_score >= 65.0) else "excluded"

    return RankedDecision(
        posting_id=posting_id,
        policy_version=pe.policy_version,
        bucket=bucket,
        hard_excluded=False,
        exclusion_codes=() if bucket != "excluded" else ("LOW_EV_FIT",),
        conditions=tuple(c.to_dict() for c in pe.conditions),
        ask_at_first_contact=pe.ask_at_first_contact,
        track_id=track_id,
        freshness_tier=freshness_tier,
        age_days=age_days,
        ev_score=ev_score,
        ev_breakdown={
            "fit_score": fit_score,
            "track_weight": track_weight,
            "uncertainty_multiplier": uncertainty_mult,
            "uncertainty_factors": uncertainty_factors,
            "freshness_multiplier": freshness_mult,
            "arrangement_multiplier": arrangement_mult,
            "comp_bonus": comp_bonus,
            "taste_multiplier": taste_mult,
            "pillars": pillars,
            "is_exploration_pick": is_exploration_pick,
            "age_days": age_days,
            "fit_reasons": fit_reasons,
            "stretch_reasons": stretch_reasons,
        },
    )


def evaluate_and_rank_posting(
    posting_id: str,
    facts: PostingFacts,
    policy: dict[str, Any],
    base_rates: dict[str, float] | None = None,
    now: datetime | None = None,
    taste_affinities: dict[str, dict[str, float]] | None = None,
) -> RankedDecision:
    """Convenience canonical entrypoint: PostingFacts -> PolicyEvaluation -> RankedDecision."""
    pe = evaluate_policy(facts, policy)
    return rank_posting(
        posting_id=posting_id,
        facts=facts,
        policy=policy,
        base_rates=base_rates,
        now=now,
        policy_eval=pe,
        taste_affinities=taste_affinities,
    )
