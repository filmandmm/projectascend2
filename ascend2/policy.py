"""Declarative plain-text policy engine & 3-state condition evaluator (Owner: policy).

Decoupled Step B of the Two-Layer Intelligence Architecture (ADR-002 & ADR-003):
- Loads config/policy.yaml cleanly.
- Evaluates STRICTLY against verified PostingFacts (never touches raw HTML/free text).
- Produces strict 3-state condition tuples: PASS | FAIL | UNKNOWN.
- Any confirmed FAIL -> HARD DETERMINISTIC REJECT (zero EV score can override).
- Corrupt/missing source attribution -> UNVERIFIED (never Apply Now) unless a hard FAIL already decides it.
- Legitimate employer omissions -> UNKNOWN (never silently FAIL; surfaced as "Ask at first contact").
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import yaml

from ascend2.extract import PostingFacts

DEFAULT_POLICY_PATH = Path(__file__).resolve().parent.parent / "config" / "policy.yaml"


@dataclass(frozen=True)
class ConditionResult:
    name: str
    state: str  # PASS | FAIL | UNKNOWN
    code: str
    reason: str
    quote: str = ""
    ask_prompt: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PolicyEvaluation:
    policy_version: str
    hard_excluded: bool
    source_unverified: bool
    exclusion_codes: tuple[str, ...]
    conditions: tuple[ConditionResult, ...]
    ask_at_first_contact: tuple[str, ...]
    unknown_keys: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "policy_version": self.policy_version,
            "hard_excluded": self.hard_excluded,
            "source_unverified": self.source_unverified,
            "exclusion_codes": list(self.exclusion_codes),
            "conditions": [c.to_dict() for c in self.conditions],
            "ask_at_first_contact": list(self.ask_at_first_contact),
            "unknown_keys": list(self.unknown_keys),
        }


def load_policy(policy_path: Path | None = None) -> dict[str, Any]:
    path = policy_path or DEFAULT_POLICY_PATH
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid policy file: {path}")
    return data


def _annualize_pay(value: float | None, period: str, hourly_mult: float) -> float | None:
    if value is None:
        return None
    if period == "hourly":
        return value * hourly_mult
    if period == "monthly":
        return value * 12.0
    return value


def _location_matches_any(location: str, cities: list[str]) -> bool:
    loc_low = (location or "").lower()
    return any(city.lower() in loc_low for city in cities)


def evaluate_policy(facts: PostingFacts, policy: dict[str, Any]) -> PolicyEvaluation:
    """Evaluate all hard rules & 3-state conditions strictly from PostingFacts + policy dict."""
    conditions: list[ConditionResult] = []
    exclusion_codes: list[str] = []
    ask_items: list[str] = []
    unknown_keys: list[str] = []

    comp_cfg = policy["compensation"]
    geo_cfg = policy["geography"]
    terms_cfg = policy["employment_terms"]
    src_cfg = policy["source_integrity"]
    dom_cfg = policy["domain_exclusions"]
    hard_creds_cfg = set(policy["hard_qualification_disqualifiers"])

    # 1. Source & Attribution Integrity Gate (Corrupt data != legitimate omission)
    src_issues = list(facts.source_integrity_issues)
    placeholders = {p.lower() for p in src_cfg.get("placeholder_employers", [])}
    if facts.employer_name.strip().lower() in placeholders and "missing_employer" not in src_issues:
        src_issues.append("missing_employer")
    if (
        facts.meaningful_char_count < int(src_cfg.get("min_meaningful_chars", 400))
        and "truncated_text_under_400_chars" not in src_issues
    ):
        src_issues.append("truncated_text_under_400_chars")

    source_unverified = bool(src_issues)
    if source_unverified:
        conditions.append(
            ConditionResult(
                name="source_integrity",
                state="UNKNOWN",
                code="UNVERIFIED_SOURCE",
                reason=f"Source requires primary verification: {', '.join(src_issues)}",
                quote=facts.evidence_quotes.get("employer_name", ""),
            )
        )
    else:
        conditions.append(
            ConditionResult(
                name="source_integrity",
                state="PASS",
                code="SOURCE_VERIFIED",
                reason="Employer attribution and full posting text verified.",
                quote=facts.evidence_quotes.get("employer_name", ""),
            )
        )

    # 2. Explicit Compensation Check ($72k private/remote/nonprofit; $75k KY public)
    floor = (
        float(comp_cfg["ky_public_floor_usd"])
        if facts.is_ky_public
        else float(comp_cfg["private_remote_floor_usd"])
    )
    hourly_mult = float(comp_cfg.get("annualize_hourly_multiplier", 2080))
    ann_min = _annualize_pay(facts.pay_min, facts.pay_period, hourly_mult)
    ann_max = _annualize_pay(facts.pay_max, facts.pay_period, hourly_mult)
    comp_quote = facts.evidence_quotes.get("compensation", "")

    if ann_max is not None:
        if ann_max < floor:
            exclusion_codes.append("COMP_BELOW_FLOOR")
            conditions.append(
                ConditionResult(
                    name="compensation",
                    state="FAIL",
                    code="COMP_BELOW_FLOOR",
                    reason=f"Confirmed max pay ${ann_max:,.0f}/yr is strictly below floor ${floor:,.0f}/yr.",
                    quote=comp_quote,
                )
            )
        elif ann_min is not None and ann_min >= floor:
            conditions.append(
                ConditionResult(
                    name="compensation",
                    state="PASS",
                    code="COMP_VERIFIED",
                    reason=f"Confirmed pay range ${ann_min:,.0f}-${ann_max:,.0f}/yr meets floor ${floor:,.0f}/yr.",
                    quote=comp_quote,
                )
            )
        else:
            # Ceiling >= floor, but minimum is either below floor or unstated ("up to $Y")
            if ann_min is None:
                unknown_keys.append("pay_unlisted")
                ask = f"Pay ceiling listed (${ann_max:,.0f}) without minimum — confirm target base >= ${floor:,.0f} at first contact"
                ask_items.append(ask)
                conditions.append(
                    ConditionResult(
                        name="compensation",
                        state="UNKNOWN",
                        code="COMP_CEILING_ONLY",
                        reason=f"Ceiling ${ann_max:,.0f}/yr meets floor, but minimum is unstated.",
                        quote=comp_quote,
                        ask_prompt=ask,
                    )
                )
            else:
                midpoint = (ann_min + ann_max) / 2.0
                if midpoint >= floor:
                    conditions.append(
                        ConditionResult(
                            name="compensation",
                            state="PASS",
                            code="COMP_BAND_CREDIBLE",
                            reason=f"Pay range ${ann_min:,.0f}-${ann_max:,.0f}/yr (midpoint ${midpoint:,.0f}) clears floor ${floor:,.0f}/yr.",
                            quote=comp_quote,
                        )
                    )
                else:
                    unknown_keys.append("pay_unlisted")
                    ask = f"Band ${ann_min:,.0f}-${ann_max:,.0f} spans below ${floor:,.0f} — confirm hiring target at first contact"
                    ask_items.append(ask)
                    conditions.append(
                        ConditionResult(
                            name="compensation",
                            state="UNKNOWN",
                            code="COMP_BAND_BELOW_MIDPOINT",
                            reason=f"Max ${ann_max:,.0f} clears floor, but midpoint ${midpoint:,.0f} is below ${floor:,.0f}.",
                            quote=comp_quote,
                            ask_prompt=ask,
                        )
                    )
    else:
        unknown_keys.append("pay_unlisted")
        ask = f"Pay unlisted — confirm base salary >= ${floor:,.0f}/yr at first contact"
        ask_items.append(ask)
        conditions.append(
            ConditionResult(
                name="compensation",
                state="UNKNOWN",
                code="COMP_UNLISTED",
                reason="Employer omitted base salary; ranked via 3-state EV rather than blocked.",
                ask_prompt=ask,
            )
        )

    # 3. Explicit Remote / Geography & Commute Check
    work_quote = facts.evidence_quotes.get("work_arrangement", "")
    geo_quote = facts.evidence_quotes.get("geography", "")
    central_cities = list(geo_cfg["central_ky_commute_cities"])
    regional_cities = list(geo_cfg["regional_1day_commute_cities"])
    max_central_days = int(geo_cfg.get("max_hybrid_days_central_ky", 2))
    max_regional_days = int(geo_cfg.get("max_hybrid_days_regional", 1))

    in_central_ky = _location_matches_any(facts.office_location, central_cities)
    in_regional_commute = _location_matches_any(facts.office_location, regional_cities)

    if "KY" in facts.states_excluded:
        exclusion_codes.append("KY_EXCLUDED")
        conditions.append(
            ConditionResult(
                name="geography",
                state="FAIL",
                code="KY_EXCLUDED",
                reason="Posting explicitly excludes Kentucky residents.",
                quote=geo_quote,
            )
        )
    elif facts.states_allowed and "KY" not in facts.states_allowed:
        exclusion_codes.append("KY_EXCLUDED")
        conditions.append(
            ConditionResult(
                name="geography",
                state="FAIL",
                code="KY_EXCLUDED",
                reason=f"Posting restricts hiring to {', '.join(facts.states_allowed)} (omits KY).",
                quote=geo_quote,
            )
        )
    elif facts.work_arrangement == "onsite" or facts.remote_explicitly_negated:
        if in_central_ky:
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="PASS",
                    code="CENTRAL_KY_COMMUTABLE",
                    reason=f"On-site role is within Central Kentucky commute ({facts.office_location}).",
                    quote=work_quote or facts.office_location,
                )
            )
        else:
            exclusion_codes.append("REMOTE_NEGATED_ONSITE")
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="FAIL",
                    code="REMOTE_NEGATED_ONSITE",
                    reason=f"Explicitly on-site / not remote-eligible outside Central KY ({facts.office_location or 'unspecified office'}).",
                    quote=work_quote,
                )
            )
    elif facts.work_arrangement == "hybrid":
        days = facts.office_days_per_week
        if not in_central_ky and not in_regional_commute and facts.office_location:
            exclusion_codes.append("HYBRID_UNWORKABLE")
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="FAIL",
                    code="HYBRID_UNWORKABLE",
                    reason=f"Hybrid office ({facts.office_location}) is outside practical commute of Frankfort, KY.",
                    quote=work_quote,
                )
            )
        elif days is not None and (
            (in_central_ky and days > max_central_days)
            or (in_regional_commute and not in_central_ky and days > max_regional_days)
            or days >= 3
        ):
            exclusion_codes.append("HYBRID_UNWORKABLE")
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="FAIL",
                    code="HYBRID_UNWORKABLE",
                    reason=f"Hybrid requires {days} office days/week, exceeding workable limit.",
                    quote=work_quote,
                )
            )
        elif days is None:
            unknown_keys.append("hybrid_days_unclear")
            ask = "Hybrid schedule — confirm office days/week (<=2 Central KY / <=1 regional) at first contact"
            ask_items.append(ask)
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="UNKNOWN",
                    code="HYBRID_DAYS_UNCLEAR",
                    reason="Hybrid arrangement without stated weekly office day count.",
                    quote=work_quote,
                    ask_prompt=ask,
                )
            )
        else:
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="PASS",
                    code="HYBRID_COMPATIBLE",
                    reason=f"Compatible hybrid schedule ({days} day(s)/wk in {facts.office_location}).",
                    quote=work_quote,
                )
            )
    elif facts.work_arrangement == "remote":
        if facts.territory_ambiguous:
            unknown_keys.append("territory_ambiguous")
            ask = "Remote role mentions a regional territory — verify Kentucky residence eligibility at first contact"
            ask_items.append(ask)
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="UNKNOWN",
                    code="TERRITORY_AMBIGUOUS",
                    reason="Remote role lists a regional territory without explicit relocation requirement.",
                    quote=work_quote,
                    ask_prompt=ask,
                )
            )
        elif facts.us_remote_unenumerated:
            unknown_keys.append("ky_unlisted_on_us_remote")
            ask = "Remote (US) without state list — confirm Kentucky employment eligibility at first contact"
            ask_items.append(ask)
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="UNKNOWN",
                    code="KY_UNLISTED_US_REMOTE",
                    reason="US remote role does not enumerate approved states; scored with empirical base rate.",
                    quote=work_quote,
                    ask_prompt=ask,
                )
            )
        else:
            conditions.append(
                ConditionResult(
                    name="geography",
                    state="PASS",
                    code="REMOTE_KY_CONFIRMED",
                    reason="Remote arrangement compatible with Kentucky.",
                    quote=work_quote,
                )
            )
    else:
        unknown_keys.append("ky_unlisted_on_us_remote")
        ask = "Work arrangement unclear — confirm 100% remote (KY eligible) at first contact"
        ask_items.append(ask)
        conditions.append(
            ConditionResult(
                name="geography",
                state="UNKNOWN",
                code="REMOTE_UNSTATED",
                reason="Posting did not specify remote vs. on-site arrangement.",
                ask_prompt=ask,
            )
        )

    # 4. Explicit Employment Terms Check
    excluded_terms = set(terms_cfg["excluded_types"])
    emp_quote = facts.evidence_quotes.get("employment_type", "")
    if facts.employment_type in excluded_terms:
        exclusion_codes.append("EMPLOYMENT_TERMS")
        conditions.append(
            ConditionResult(
                name="employment_terms",
                state="FAIL",
                code="EMPLOYMENT_TERMS",
                reason=f"Explicitly excluded employment terms: {facts.employment_type}.",
                quote=emp_quote,
            )
        )
    elif facts.employment_type == "full_time":
        conditions.append(
            ConditionResult(
                name="employment_terms",
                state="PASS",
                code="FULL_TIME_CONFIRMED",
                reason="Confirmed full-time permanent employment.",
                quote=emp_quote,
            )
        )
    else:
        unknown_keys.append("employment_terms_unlisted")
        ask = "Employment terms unstated — confirm full-time permanent status at first contact"
        ask_items.append(ask)
        conditions.append(
            ConditionResult(
                name="employment_terms",
                state="UNKNOWN",
                code="EMPLOYMENT_TERMS_UNSTATED",
                reason="Full-time permanence not explicitly stated.",
                ask_prompt=ask,
            )
        )

    # 5. Two-Tier Domain & Hiring-Unit Exclusion Check
    excluded_domains = set(dom_cfg["excluded_employer_domains"])
    excluded_units = set(dom_cfg["excluded_hiring_units"])
    domain_quote = facts.evidence_quotes.get("domain", "")
    unit_quote = facts.evidence_quotes.get("hiring_unit", "")

    if facts.domain_category in excluded_domains:
        code = (
            "K12_CLASSROOM"
            if facts.domain_category == "k12_classroom_school"
            else "COLD_SALES"
            if facts.domain_category == "cold_commercial_sales"
            else "CUSTOMER_SERVICE_FACING"
            if facts.domain_category == "customer_service_facing"
            else "DOMAIN_EXCLUDED"
        )
        exclusion_codes.append(code)
        conditions.append(
            ConditionResult(
                name="domain",
                state="FAIL",
                code=code,
                reason=f"Excluded employer/role domain: {facts.domain_category}.",
                quote=domain_quote,
            )
        )
    elif facts.hiring_unit_category in excluded_units:
        exclusion_codes.append("SUBUNIT_EXCLUDED")
        conditions.append(
            ConditionResult(
                name="domain",
                state="FAIL",
                code="SUBUNIT_EXCLUDED",
                reason=f"Excluded university/institutional hiring unit: {facts.hiring_unit} ({facts.hiring_unit_category}).",
                quote=unit_quote,
            )
        )
    else:
        conditions.append(
            ConditionResult(
                name="domain",
                state="PASS",
                code="DOMAIN_ELIGIBLE",
                reason=f"Eligible domain ({facts.domain_category}) and hiring unit ({facts.hiring_unit or 'general'}).",
                quote=domain_quote or unit_quote,
            )
        )

    # 6. Confirmed Hard Qualification Disqualifiers
    triggered_creds = [c for c in facts.required_credentials if c in hard_creds_cfg]
    if triggered_creds:
        exclusion_codes.append("HARD_CREDENTIAL_DISQUALIFIER")
        conditions.append(
            ConditionResult(
                name="qualifications",
                state="FAIL",
                code="HARD_CREDENTIAL_DISQUALIFIER",
                reason=f"Mandatory disqualifying credential/requirement: {', '.join(triggered_creds)}.",
                quote=facts.evidence_quotes.get("required_credentials", ""),
            )
        )
    else:
        conditions.append(
            ConditionResult(
                name="qualifications",
                state="PASS",
                code="QUALIFICATIONS_COMPATIBLE",
                reason="No confirmed hard credential disqualifiers.",
            )
        )

    hard_excluded = bool(exclusion_codes)
    return PolicyEvaluation(
        policy_version=str(policy.get("policy_version", "2.0.0")),
        hard_excluded=hard_excluded,
        source_unverified=source_unverified,
        exclusion_codes=tuple(exclusion_codes),
        conditions=tuple(conditions),
        ask_at_first_contact=tuple(ask_items),
        unknown_keys=tuple(unknown_keys),
    )
