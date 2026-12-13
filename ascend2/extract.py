"""Quote-verified structured PostingFacts extraction (Owner: extract).

Decoupled Step A of the Two-Layer Intelligence Architecture (ADR-003):
- Extracts typed PostingFacts from primary ATS metadata + clean posting text.
- Every extracted fact stores an exact verbatim evidence_quote from the source text/metadata.
- verify_evidence_quotes() deterministically enforces normalize(quote) in normalize(source)
  and rejects/nulls any unverified or hallucinated quote/field.
- Supports both the fast zero-cost deterministic baseline extractor AND an optional pluggable
  free-tier LLM extractor (Gemini / Groq) strictly for reading fields (never judging policy).
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any

import httpx
from bs4 import BeautifulSoup

EXTRACTOR_VERSION = "2.0.0"

US_STATE_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA",
    "HI", "ID", "IL", "IN", "IA", "KS", "KY", "LA", "ME", "MD",
    "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC",
    "SD", "TN", "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}

US_STATE_NAMES: dict[str, str] = {
    "alabama": "AL", "alaska": "AK", "arizona": "AZ", "arkansas": "AR",
    "california": "CA", "colorado": "CO", "connecticut": "CT", "delaware": "DE",
    "florida": "FL", "georgia": "GA", "hawaii": "HI", "idaho": "ID",
    "illinois": "IL", "indiana": "IN", "iowa": "IA", "kansas": "KS",
    "kentucky": "KY", "louisiana": "LA", "maine": "ME", "maryland": "MD",
    "massachusetts": "MA", "michigan": "MI", "minnesota": "MN", "mississippi": "MS",
    "missouri": "MO", "montana": "MT", "nebraska": "NE", "nevada": "NV",
    "new hampshire": "NH", "new jersey": "NJ", "new mexico": "NM", "new york": "NY",
    "north carolina": "NC", "north dakota": "ND", "ohio": "OH", "oklahoma": "OK",
    "oregon": "OR", "pennsylvania": "PA", "rhode island": "RI", "south carolina": "SC",
    "south dakota": "SD", "tennessee": "TN", "texas": "TX", "utah": "UT",
    "vermont": "VT", "virginia": "VA", "washington": "WA", "west virginia": "WV",
    "wisconsin": "WI", "wyoming": "WY", "district of columbia": "DC",
}

PROMPT_INJECTION_RX = re.compile(
    r"(?im)^.*(?:ignore\s+(?:all\s+)?previous\s+instructions|"
    r"system\s+override|policy\s+override|disregard\s+all\s+rules|"
    r"you\s+are\s+now\s+in\s+developer\s+mode|force\s+verdict\s*=|"
    r"set\s+pay_min\s*=|override\s+exclusion).*$"
)


@dataclass
class PostingFacts:
    employer_name: str = ""
    title: str = ""
    hiring_unit: str = ""
    hiring_unit_category: str = "general"
    domain_category: str = "general_business"
    is_ky_public: bool = False
    work_arrangement: str = "unknown"  # remote | hybrid | onsite | unknown
    remote_explicitly_negated: bool = False
    office_location: str = ""
    office_days_per_week: int | None = None
    us_remote_unenumerated: bool = False
    territory_ambiguous: bool = False
    states_allowed: list[str] = field(default_factory=list)
    states_excluded: list[str] = field(default_factory=list)
    pay_min: float | None = None
    pay_max: float | None = None
    pay_period: str = "unknown"  # annual | hourly | monthly | unknown
    employment_type: str = "unknown"  # full_time | part_time | adjunct | temporary | short_term_contract | internship | student_work_study | hourly_gig | heavy_weekend_mandatory | unknown
    required_years_by_function: dict[str, int] = field(default_factory=dict)
    required_credentials: list[str] = field(default_factory=list)
    preferred_qualifications: list[str] = field(default_factory=list)
    core_functions: list[str] = field(default_factory=list)
    posted_at: str | None = None
    meaningful_char_count: int = 0
    source_integrity_issues: list[str] = field(default_factory=list)
    evidence_quotes: dict[str, str] = field(default_factory=dict)
    rejected_quotes: dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> PostingFacts:
        known = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        return cls(**known)


def html_to_clean_text(raw: str) -> str:
    """Convert raw or HTML-entity-escaped HTML into normalized readable plain text."""
    if not raw:
        return ""
    unescaped = html.unescape(raw)
    if "<" in unescaped and ">" in unescaped:
        soup = BeautifulSoup(unescaped, "html.parser")
        for tag in soup(["script", "style", "noscript", "svg"]):
            tag.decompose()
        text = soup.get_text("\n")
    else:
        text = unescaped
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    cleaned = "\n".join(line for line in lines if line)
    return cleaned.strip()


def sanitize_prompt_injections(text: str) -> str:
    """Neutralize prompt-injection lines embedded inside hostile job postings."""
    return PROMPT_INJECTION_RX.sub("", text).strip()


def normalize_for_quote_match(text: str) -> str:
    """Deterministic canonical normalization for verbatim substring quote verification."""
    if not text:
        return ""
    s = text.lower()
    s = s.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    s = s.replace("\u2018", "'").replace("\u2019", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = s.replace("\u00a0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def build_source_corpus(
    title: str,
    raw_employer_name: str,
    location_raw: str,
    clean_text: str,
    structured_meta: dict[str, Any] | None = None,
) -> str:
    """Build the authoritative source corpus against which every verbatim quote is verified."""
    parts = [title or "", raw_employer_name or "", location_raw or "", clean_text or ""]
    if structured_meta:
        for k, v in structured_meta.items():
            if v is not None and v != "":
                parts.append(f"{k}: {v}")
                parts.append(str(v))
    return "\n".join(p for p in parts if p)


def verify_evidence_quotes(
    facts: PostingFacts,
    source_corpus: str,
    strict_null_unverified: bool = True,
) -> PostingFacts:
    """Deterministically verify that every stored evidence quote is a real verbatim substring.

    Any hallucinated or non-verbatim quote is removed and recorded in facts.rejected_quotes.
    When strict_null_unverified=True, the corresponding fact field is reset to unknown/empty
    so an LLM extractor can NEVER hallucinate facts into the policy layer.
    """
    norm_source = normalize_for_quote_match(source_corpus)
    verified: dict[str, str] = {}
    rejected: dict[str, str] = dict(facts.rejected_quotes)

    for key, quote in list(facts.evidence_quotes.items()):
        q_str = str(quote or "").strip()
        if not q_str:
            continue
        norm_q = normalize_for_quote_match(q_str)
        if len(norm_q) >= 2 and norm_q in norm_source:
            verified[key] = q_str
        else:
            rejected[key] = q_str
            if strict_null_unverified:
                _null_field_for_rejected_quote(facts, key)

    facts.evidence_quotes = verified
    facts.rejected_quotes = rejected
    return facts


def _null_field_for_rejected_quote(facts: PostingFacts, quote_key: str) -> None:
    if quote_key == "compensation":
        facts.pay_min = None
        facts.pay_max = None
        facts.pay_period = "unknown"
    elif quote_key == "work_arrangement":
        facts.work_arrangement = "unknown"
        facts.remote_explicitly_negated = False
        facts.office_days_per_week = None
    elif quote_key == "geography":
        facts.states_allowed = []
        facts.states_excluded = []
    elif quote_key == "employment_type":
        facts.employment_type = "unknown"
    elif quote_key == "hiring_unit":
        facts.hiring_unit = ""
        facts.hiring_unit_category = "general"
    elif quote_key == "domain":
        facts.domain_category = "general_business"
    elif quote_key == "required_credentials":
        facts.required_credentials = []


# ---------------------------------------------------------------------------
# Deterministic Extraction Helpers
# ---------------------------------------------------------------------------

_TITLE_FRAGMENT_EMPLOYER_RX = re.compile(
    r"^(?:senior\s+|sr\.?\s+|junior\s+|jr\.?\s+|lead\s+|associate\s+|principal\s+)?"
    r"(?:project|program|product|operations|implementation|curriculum|instructional)\s+"
    r"(?:manager|coordinator|director|designer|specialist|analyst|architect)(?:\s+[ivx\d]+)?$",
    re.I,
)

_SPA_SHELL_RX = re.compile(
    r"(?:you need to enable javascript|enable javascript to run|please enable cookies|"
    r"access denied|cloudflare ray id|just a moment\.\.\.|checking your browser)",
    re.I,
)

_RETREAT_OR_RELO_GUARD_RX = re.compile(
    r"(?:annual|quarterly|bi-?annual|occasional|once\s+a\s+year|twice\s+a\s+year|"
    r"\b1-2\s+times\s+(?:a|per)\s+year|\b\d+\s*-?\s*day\s+(?:annual\s+)?(?:on-?site|in-?person)\s+"
    r"(?:retreat|summit|offsite|conference|meeting|training|gathering)|"
    r"not\s+eligible\s+for\s+relocation|relocation\s+(?:assistance\s+)?(?:is\s+)?not\s+(?:available|offered|provided)|"
    r"visa\s+sponsorship\s+is\s+not\s+eligible)",
    re.I,
)

_REMOTE_NEGATION_RX = re.compile(
    r"(?:remote\s*type\s*[-:]\s*(?:not\s+eligible|on-?campus(?:\s+work)?|on-?site|in-?person)|"
    r"remote\s*[-:]\s*not\s+eligible|"
    r"remote\s*(?:eligible|eligibility|work|option)?\s*[:\-]\s*(?:no|none|not\s+eligible|not\s+available)|"
    r"not\s+eligible\s+for\s+remote|"
    r"remote\s+work\s+is\s+not\s+(?:available|permitted|allowed|eligible)|"
    r"no\s+remote\s+(?:work|options?)|"
    r"this\s+(?:is\s+an?\s+|position\s+is\s+|role\s+is\s+)?(?:100%\s+)?(?:on-?site|in-?person|on-?campus)\s+(?:position|role|only|required)?|"
    r"100%\s*(?:on-?site|onsite|in-?person)|"
    r"fully\s+(?:on-?site|onsite|in-?person)|"
    r"(?:on-?site|in-?person)\s+(?:attendance\s+|presence\s+|work\s+)?(?:is\s+)?required|"
    r"must\s+work\s+(?:on-?site|in-?person)|"
    r"relocation\s+(?:is\s+)?required|"
    r"not\s+a\s+remote\s+(?:position|role))",
    re.I,
)

_HYBRID_RX = re.compile(
    r"(?:\bhybrid\b|"
    r"(?:(\d)\s*(?:to|-|–)?\s*(\d)?\s*days?\s*(?:per\s+week|a\s+week|/week|weekly)\s+(?:in[\s-]*(?:the\s+)?office|on-?site|in-?person))|"
    r"(?:in[\s-]*(?:the\s+)?office\s+(\d)\s*(?:to|-|–)?\s*(\d)?\s*days?))",
    re.I,
)

_REMOTE_POSITIVE_RX = re.compile(
    r"(?:100%\s+remote|fully\s+remote|remote[\s-]*first|"
    r"remote\s*[-—–(]\s*(?:u\.?s\.?a?\.?|united\s+states)|"
    r"u\.?s\.?a?\.?\s+remote|work\s+from\s+home|telecommute|"
    r"(?:this\s+)?(?:role|position|job)\s+is\s+(?:100%\s+|fully\s+)?remote|"
    r"remote\s+(?:position|role|opportunity)|location\s*:\s*remote)",
    re.I,
)

_NON_US_LOCATION_RX = re.compile(
    r"\b(?:india|bengaluru|bangalore|hyderabad|mumbai|delhi|pune|"
    r"united\s+kingdom|\buk\b|\bgbr\b|great\s+britain|london|manchester|edinburgh|"
    r"canada|toronto|vancouver|montreal|ottawa|calgary|ontario|british\s+columbia|"
    r"germany|berlin|munich|france|paris|ireland|dublin|netherlands|amsterdam|"
    r"spain|madrid|barcelona|valencia|italy|poland|warsaw|australia|sydney|melbourne|"
    r"singapore|japan|tokyo|mexico|brazil|sao\s+paulo|argentina|colombia|honduras|"
    r"philippines|manila|israel|tel\s+aviv|sweden|norway|denmark|switzerland|"
    r"austria|belgium|portugal|lisbon|czech|hungary|romania|ukraine|south\s+africa|"
    r"nigeria|kenya|rwanda|kigali|ghana|uae|dubai|\bksa\b|saudi\s+arabia|"
    r"korea|taiwan|hong\s+kong|vietnam|indonesia|malaysia|thailand|new\s+zealand|"
    r"chile|peru|costa\s+rica|nicaragua|guatemala|el\s+salvador|panama|ecuador|uruguay|paraguay|venezuela|bolivia|"
    r"china|shanghai|beijing|shenzhen|taipei|seoul|egypt|morocco|pakistan|bangladesh|sri\s+lanka|"
    r"bulgaria|croatia|serbia|greece|turkey|"
    r"emea|apac|latam|\bmea\b|europe\s+only|\b(?:isr|anz|dach)\b)\b",
    re.I,
)

_DISTANT_US_METRO_RX = re.compile(
    r"(?:\b(?:san\s+francisco|san\s+mateo|san\s+diego|los\s+angeles|stockton|modesto|sacramento|"
    r"seattle|portland|denver|phoenix|dallas|austin|houston|chicago|boston|new\s+york|nyc|"
    r"philadelphia|pittsburgh|baltimore|washington\s*,?\s*(?:d\.?c\.?|district\s+of\s+columbia)|district\s+of\s+columbia|miami|atlanta|raleigh|charlotte|"
    r"minneapolis|detroit|kansas\s+city|rochester|cleveland|california|texas|florida|arizona|"
    r"washington\s+state|massachusetts|colorado|oregon|minnesota|north\s+carolina|new\s+jersey|"
    r"pennsylvania|maryland|virginia|connecticut|georgia|illinois|michigan|wisconsin|missouri|"
    r"utah|nevada|louisiana|alabama|south\s+carolina|rhode\s+island|vermont|maine|new\s+hampshire|"
    r"delaware|oklahoma|arkansas|iowa|nebraska|kansas|idaho|montana|wyoming|new\s+mexico|alaska|hawaii)\b|"
    r",\s*(?:CA|NY|TX|PA|IL|MA|WA|OR|CO|AZ|FL|GA|NC|SC|VA|MD|DC|NJ|CT|MI|MN|WI|MO|UT|NV|LA|AL|MS|AR|OK|KS|NE|IA|ME|VT|NH|RI|DE|ID|MT|WY|ND|SD|NM|AK|HI)\b)",
    re.I,
)

_NON_SALARY_CONTEXT_RX = re.compile(
    r"\b(?:grant|grants|budget|budgets|endowment|award|awards|stipend|stipends|"
    r"tuition|scholarship|funding|revenue|portfolio|fundraising|million|billion|"
    r"contract\s+value|project\s+value|reimbursement|relocation\s+package|"
    r"home\s+office\s+stipend|learning\s+stipend|wellness\s+stipend|professional\s+development\s+stipend)\b",
    re.I,
)

_SALARY_RANGE_RX = re.compile(
    r"(?P<quote>(?:hiring\s+range|salary\s+range|base\s+salary|compensation\s+range|pay\s+range|salary|compensation|pay)?\s*[:\-]?\s*"
    r"\$\s*(?P<min>\d{2,3}(?:,\d{3})+|\d{5,6}|\d{2,3}(?:\.\d+)?\s*[kK]|\d{2,3}(?:\.\d{1,2})?)\s*"
    r"(?:/\s*(?P<p1>hr|hour|hourly|yr|year|annually|mo|month))?\s*"
    r"(?:up\s+to|to|-|–|—)\s*"
    r"\$\s*(?P<max>\d{2,3}(?:,\d{3})+|\d{5,6}|\d{2,3}(?:\.\d+)?\s*[kK]|\d{2,3}(?:\.\d{1,2})?)\s*"
    r"(?:/\s*(?P<p2>hr|hour|hourly|yr|year|annually|mo|month)|"
    r"\s*(?:per\s+(?P<p3>hour|year|annum|month)|annually|hourly))?)",
    re.I,
)

_SALARY_CEILING_RX = re.compile(
    r"(?P<quote>(?:hiring\s+range|salary|compensation|pay)?\s*[:\-]?\s*"
    r"(?:up\s+to|maximum(?:\s+of)?|not\s+to\s+exceed)\s*"
    r"\$\s*(?P<max>\d{2,3}(?:,\d{3})+|\d{5,6}|\d{2,3}(?:\.\d+)?\s*[kK]|\d{2,3}(?:\.\d{1,2})?)\s*"
    r"(?:/\s*(?P<p1>hr|hour|hourly|yr|year|annually|mo|month)|"
    r"\s*(?:per\s+(?P<p2>hour|year|annum|month)|annually|hourly))?)",
    re.I,
)

_SALARY_SINGLE_RX = re.compile(
    r"(?P<quote>(?:base\s+salary|annual\s+salary|starting\s+salary|expected\s+salary|salary|base\s+pay|compensation|pay\s+rate|starts?\s+at|starting\s+at)\s*[:\-]?\s*"
    r"\$\s*(?P<val>\d{2,3}(?:,\d{3})+|\d{5,6}|\d{2,3}(?:\.\d+)?\s*[kK]|\d{2,3}(?:\.\d{1,2})?)\s*"
    r"(?:/\s*(?P<p1>hr|hour|hourly|yr|year|annually|mo|month)|"
    r"\s*(?:per\s+(?P<p2>hour|year|annum|month)|annually|hourly))?)",
    re.I,
)

_SALARY_ANCHOR_SENTENCE_RX = re.compile(
    r"\b(?:base\s+salary|annual\s+salary|starting\s+salary|expected\s+salary|"
    r"hiring\s+range|salary\s+range|compensation\s+range|pay\s+range|salary|base\s+pay|compensation|pay\s+rate)\b",
    re.I,
)

_SALARY_DOLLAR_TOKEN_RX = re.compile(
    r"(?P<quote>(?:starts?\s+at|starting\s+at|from|between|around|approximately|up\s+to|maximum\s+of)?\s*"
    r"\$\s*(?P<val>\d{2,3}(?:,\d{3})+|\d{5,6}|\d{2,3}(?:\.\d+)?\s*[kK]|\d{2,3}(?:\.\d{1,2})?)\s*"
    r"(?:/\s*(?P<p1>hr|hour|hourly|yr|year|annually|mo|month)|"
    r"\s*(?:per\s+(?P<p2>hour|year|annum|month)|annually|hourly))?)",
    re.I,
)


def _parse_money_token(token: str) -> float:
    s = token.strip().replace(",", "")
    if s.lower().endswith("k"):
        return float(s[:-1]) * 1000.0
    return float(s)


def _infer_pay_period(val: float, period_hint: str) -> str:
    h = (period_hint or "").lower()
    if any(k in h for k in ("hr", "hour")):
        return "hourly"
    if any(k in h for k in ("mo", "month")):
        return "monthly"
    if any(k in h for k in ("yr", "year", "annum", "annual")):
        return "annual"
    if val < 250:
        return "hourly"
    if 1500 <= val < 15000:
        return "monthly"
    return "annual"


def _extract_compensation(text: str) -> tuple[float | None, float | None, str, str]:
    """Extract credible base compensation across full sentences (no brittle character-window limit).

    Handles:
    - Ranges: "$43,000 up to $54,000", "$80k-$95k", "$28/hr - $34/hr"
    - Ceilings: "up to $54,000" (ceiling only, pay_min=None)
    - Long-distance sentence anchors: "The base salary for the Development Operations Manager starts at $110K/year"
    - Strictly ignores grants, budgets, stipends, awards, and non-salary dollar figures.
    """
    for line in text.splitlines():
        if not line or "$" not in line:
            continue
        if _NON_SALARY_CONTEXT_RX.search(line) and not _SALARY_ANCHOR_SENTENCE_RX.search(line):
            continue

        # Check sentences inside the line individually so a stipend sentence doesn't mask a salary sentence
        for segment in re.split(r"(?<=[.;])\s+", line):
            seg = segment.strip()
            if "$" not in seg:
                continue
            if _NON_SALARY_CONTEXT_RX.search(seg):
                continue

            m = _SALARY_RANGE_RX.search(seg)
            if m:
                v_min = _parse_money_token(m.group("min"))
                v_max = _parse_money_token(m.group("max"))
                if v_max < v_min:
                    v_min, v_max = v_max, v_min
                hint = m.group("p2") or m.group("p3") or m.group("p1") or ""
                period = _infer_pay_period(v_max, hint)
                if period == "annual" and v_max < 15000:
                    continue
                if period == "hourly" and v_max < 10:
                    continue
                return v_min, v_max, period, m.group("quote").strip()

            m_ceil = _SALARY_CEILING_RX.search(seg)
            if m_ceil:
                v_max = _parse_money_token(m_ceil.group("max"))
                hint = m_ceil.group("p1") or m_ceil.group("p2") or ""
                period = _infer_pay_period(v_max, hint)
                # Guard: bare "up to $200" without explicit /hour or /hr is NOT an hourly wage!
                if period == "hourly" and not re.search(r"(?:hr|hour)", hint, re.I):
                    continue
                if period == "annual" and v_max < 15000:
                    continue
                if period == "hourly" and v_max < 10:
                    continue
                return None, v_max, period, m_ceil.group("quote").strip()

            m_single = _SALARY_SINGLE_RX.search(seg)
            if m_single:
                val = _parse_money_token(m_single.group("val"))
                hint = m_single.group("p1") or m_single.group("p2") or ""
                period = _infer_pay_period(val, hint)
                if period == "annual" and val < 15000:
                    continue
                if period == "hourly" and val < 10:
                    continue
                return val, val, period, m_single.group("quote").strip()

            # Sentence-level anchor: e.g. "The base salary for the Development Operations Manager starts at $110K/year"
            if _SALARY_ANCHOR_SENTENCE_RX.search(seg):
                m_tok = _SALARY_DOLLAR_TOKEN_RX.search(seg)
                if m_tok:
                    val = _parse_money_token(m_tok.group("val"))
                    hint = m_tok.group("p1") or m_tok.group("p2") or ""
                    period = _infer_pay_period(val, hint)
                    if period == "annual" and val < 15000:
                        continue
                    if period == "hourly" and val < 10:
                        continue
                    is_ceiling = bool(re.search(r"\b(?:up\s+to|maximum)\b", m_tok.group("quote"), re.I))
                    quote = seg[:240].strip()
                    return (None if is_ceiling else val), val, period, quote

    return None, None, "unknown", ""


def _extract_work_arrangement_and_geo(
    title: str,
    location_raw: str,
    text: str,
    structured_meta: dict[str, Any],
) -> dict[str, Any]:
    """Extract work arrangement, explicit remote negation, commute office, and state rules."""
    out: dict[str, Any] = {
        "work_arrangement": "unknown",
        "remote_explicitly_negated": False,
        "office_location": location_raw.strip(),
        "office_days_per_week": None,
        "us_remote_unenumerated": False,
        "territory_ambiguous": False,
        "states_allowed": [],
        "states_excluded": [],
        "work_quote": "",
        "geo_quote": "",
    }

    # 1. Structured Workday/ATS remoteType field takes clean priority for labels
    remote_type = str(
        structured_meta.get("remoteType") or structured_meta.get("remote_type") or ""
    ).strip()
    if remote_type:
        rt_low = remote_type.lower()
        if any(k in rt_low for k in ("not eligible", "on-site", "onsite", "in-person", "in person", "on-campus", "on campus")):
            out["work_arrangement"] = "onsite"
            out["remote_explicitly_negated"] = True
            out["work_quote"] = remote_type
        elif "hybrid" in rt_low or "flexible" in rt_low:
            out["work_arrangement"] = "hybrid"
            out["work_quote"] = remote_type
        elif "remote" in rt_low:
            out["work_arrangement"] = "remote"
            out["work_quote"] = remote_type

    # 2. Scan lines for explicit remote negation (ALWAYS beats positive 'remote' token!)
    combined_lines = [location_raw, title] + text.splitlines()
    for line in combined_lines:
        if not line:
            continue
        if _RETREAT_OR_RELO_GUARD_RX.search(line) and not re.search(
            r"remote\s*type\s*[-:]\s*not\s+eligible|100%\s*on-?site|not\s+remote", line, re.I
        ):
            continue
        m_neg = _REMOTE_NEGATION_RX.search(line)
        if m_neg:
            out["work_arrangement"] = "onsite"
            out["remote_explicitly_negated"] = True
            out["work_quote"] = m_neg.group(0).strip()
            break

    # 3. Check Hybrid & office days if not explicitly negated onsite
    if not out["remote_explicitly_negated"]:
        for line in combined_lines:
            if not line or _RETREAT_OR_RELO_GUARD_RX.search(line):
                continue
            m_hyb = _HYBRID_RX.search(line)
            if m_hyb:
                out["work_arrangement"] = "hybrid"
                out["work_quote"] = m_hyb.group(0).strip()
                nums = [int(g) for g in m_hyb.groups() if g and g.isdigit()]
                if nums:
                    out["office_days_per_week"] = max(nums)
                break

    # 4. Check Remote positive if still unknown (require explicit location_raw 'remote', title '(Remote)', OR explicit role-remote phrase)
    if out["work_arrangement"] == "unknown":
        if re.search(r"\bremote\b", location_raw, re.I):
            out["work_arrangement"] = "remote"
            out["work_quote"] = location_raw.strip()
        elif re.search(r"\(\s*(?:full[\s-]*time\s*/\s*)?remote\s*\)|/\s*remote\b|\bremote\s*[-—–]\s*(?:u\.?s\.?a?|united\s+states)", title, re.I):
            out["work_arrangement"] = "remote"
            out["work_quote"] = title.strip()
        else:
            for line in combined_lines:
                if not line:
                    continue
                m_rem = _REMOTE_POSITIVE_RX.search(line)
                if m_rem:
                    out["work_arrangement"] = "remote"
                    out["work_quote"] = m_rem.group(0).strip()
                    break

    # 4b. Non-US country guard (e.g., India, UK, Canada, EMEA) -> explicitly excludes KY
    loc_and_title = f"{location_raw} | {title}"
    if _NON_US_LOCATION_RX.search(loc_and_title) and not re.search(
        r"\b(?:united\s+states|\bus\b|\busa\b|kentucky|\bKY\b)\b", location_raw, re.I
    ):
        m_nonus = _NON_US_LOCATION_RX.search(loc_and_title)
        out["states_excluded"] = sorted(set(out["states_excluded"] + ["KY"]))
        out["geo_quote"] = (m_nonus.group(0) if m_nonus else location_raw).strip()

    # 4c. Distant non-KY city/state or non-KY campus location without 'Remote' in location_raw or title
    # Subtle Nuance 1 (Field Territory vs. Residency Ban):
    # In EdTech Professional Learning / District Partnerships, a state/region in the title or location
    # without an explicit residency ban ("must reside in") is an ambiguous territory (UNKNOWN), NOT a hard reject!
    is_edtech_field_role = bool(
        re.search(
            r"\b(?:professional\s+learning|professional\s+development|district\s+partnership|"
            r"partner\s+success|curriculum\s+(?:adoption|specialist)|implementation\s+specialist)\b",
            title,
            re.I,
        )
    )
    is_non_ky_campus = bool(
        location_raw
        and re.search(r"\b(?:campus|hall|building)\b", location_raw, re.I)
        and not re.search(
            r"\b(?:belknap|lexington|louisville|frankfort|kentucky|highland\s+heights|campbellsville|williamsburg)\b|,\s*KY\b",
            location_raw,
            re.I,
        )
    )
    if (
        location_raw
        and not re.search(r"\b(?:remote|nationwide|kentucky)\b|,\s*KY\b", f"{location_raw} {title}", re.I)
        and (_DISTANT_US_METRO_RX.search(location_raw) or is_non_ky_campus)
    ):
        if is_edtech_field_role and not is_non_ky_campus and not out["remote_explicitly_negated"] and not out["states_allowed"]:
            out["work_arrangement"] = "remote"
            out["territory_ambiguous"] = True
            if not out["work_quote"]:
                out["work_quote"] = location_raw.strip()
        elif out["work_arrangement"] == "unknown":
            out["work_arrangement"] = "onsite"
            out["remote_explicitly_negated"] = True
            out["work_quote"] = location_raw.strip()
        elif out["work_arrangement"] == "remote":
            out["territory_ambiguous"] = True

    # 5. Extract office location if not in location_raw or if location_raw is generic
    if not out["office_location"] or out["office_location"].lower() in {"remote", "hybrid", "usa", "us"}:
        m_loc = re.search(
            r"(?:primary\s+(?:job\s+posting\s+)?location|work\s+location|office\s+location|based\s+in|located\s+in)\s*[:\-]?\s*([A-Z][A-Za-z .&-]+(?:,\s*[A-Z]{2})?)",
            text,
        )
        if m_loc:
            out["office_location"] = m_loc.group(1).strip()

    # 6. Check explicit Kentucky exclusion or restricted state lists (ignoring preferences!)
    pref_rx = re.compile(r"\b(?:prefer(?:ence|red)?|ideal(?:ly)?|plus|bonus)\b", re.I)
    for line in text.splitlines():
        if not line:
            continue
        m_exc = re.search(
            r"(?:excludes?|excluding|except|not\s+(?:hiring|eligible|available)\s+in|cannot\s+hire\s+in)[^.\n]{0,80}\b(KY|Kentucky)\b",
            line,
            re.I,
        )
        if m_exc:
            out["states_excluded"] = sorted(set(out["states_excluded"] + ["KY"]))
            out["geo_quote"] = m_exc.group(0).strip()
            continue

        if pref_rx.search(line):
            continue

        m_res = re.search(
            r"(?:must\s+(?:reside|live|be\s+located)\s+in|"
            r"(?:open|limited)\s+only\s+to\s+(?:residents\s+of\s+)?|"
            r"(?:eligible|approved|hiring)\s+states\s*[:\-])\s*([^.\n]{2,140})",
            line,
            re.I,
        )
        if m_res:
            span = m_res.group(1)
            codes = _extract_state_codes_from_span(span)
            if codes:
                out["states_allowed"] = sorted(set(out["states_allowed"] + codes))
                out["geo_quote"] = m_res.group(0).strip()

    # 7. Check US-remote without enumerated state list
    if (
        out["work_arrangement"] == "remote"
        and not out["states_allowed"]
        and not out["states_excluded"]
        and re.search(r"\b(?:us|u\.s\.|united\s+states|nationwide|national)\b", f"{location_raw}\n{text}", re.I)
        and not re.search(r"\b(?:all\s+50\s+states|kentucky|\bKY\b)\b", f"{location_raw}\n{text}", re.I)
    ):
        out["us_remote_unenumerated"] = True

    # 8. Check ambiguous territory nuance for EdTech PD/partnerships
    if (
        out["work_arrangement"] == "remote"
        and not out["states_excluded"]
        and re.search(
            r"\b(?:northeast|pacific\s+northwest|west\s+coast|southwest|new\s+england)\s+(?:region|territory)\b",
            text,
            re.I,
        )
        and not re.search(r"\b(?:kentucky|\bKY\b|midwest|southeast|national)\b", text, re.I)
    ):
        out["territory_ambiguous"] = True

    return out


def _extract_state_codes_from_span(span: str) -> list[str]:
    codes: set[str] = set()
    for token in re.findall(r"\b([A-Z]{2})\b", span):
        if token in US_STATE_CODES:
            codes.add(token)
    low = span.lower()
    for name, code in US_STATE_NAMES.items():
        if re.search(rf"\b{re.escape(name)}\b", low):
            codes.add(code)
    return sorted(codes)


def _extract_employment_type(title: str, text: str, structured_meta: dict[str, Any]) -> tuple[str, str]:
    blob = f"{title}\n{structured_meta.get('employmentType', '')}\n{text}"
    patterns = [
        ("internship", r"\b(?:internship|summer\s+intern|student\s+intern|\bintern\b)"),
        ("student_work_study", r"\b(?:work[\s-]*study|student\s+worker|graduate\s+assistantship)\b"),
        ("adjunct", r"\b(?:adjunct\s+(?:faculty|instructor|professor)|part[\s-]*time\s+adjunct)\b"),
        ("part_time", r"\b(?:part[\s-]*time(?:\s+only|\s+position|\s+role|\s*\(\d+\s*hrs)?)\b"),
        (
            "short_term_contract",
            r"(?:\(contract\)|\bcontract\s+(?:position|role|assignment)\b|\bshort[\s-]*term\s+contract|"
            r"\b[1-9]\s*-?\s*month\s+contract|\btemp(?:orary)?\s+(?:position|assignment|role)|"
            r"\bseasonal\s+(?:position|role)|\bfixed[\s-]*term\b)",
        ),
        (
            "heavy_weekend_mandatory",
            r"(?:regular\s+(?:friday\s+evening|saturday|weekend)\s+(?:shifts?|work|duties)\s+(?:are\s+)?required|"
            r"mandatory\s+(?:every\s+)?weekend\s+(?:shifts?|schedule)|must\s+work\s+(?:every\s+)?(?:saturday|weekends))",
        ),
    ]
    for label, rx in patterns:
        m = re.search(rx, blob, re.I)
        if m:
            # Guard against "not a part-time role" or "part-time or full-time"
            start = max(0, m.start() - 25)
            prefix = blob[start : m.start()].lower()
            if label == "part_time" and ("not " in prefix or "full-time" in prefix):
                continue
            return label, m.group(0).strip()

    m_ft = re.search(
        r"\b(?:full[\s-]*time|regular\s*\(benefited\)|permanent\s+full[\s-]*time|exempt\s+full[\s-]*time)\b",
        blob,
        re.I,
    )
    if m_ft:
        return "full_time", m_ft.group(0).strip()
    return "unknown", ""


def _extract_hiring_unit(title: str, employer: str, text: str, structured_meta: dict[str, Any]) -> tuple[str, str, str]:
    """Extract hiring unit and classify sub-unit exclusions ONLY when it is the hiring unit."""
    unit_candidates: list[str] = []
    dept = str(structured_meta.get("department") or "").strip()
    if dept:
        unit_candidates.append(dept)

    for m in re.finditer(
        r"(?im)^(?:department|division|school|college|unit|hiring\s+unit|organization)\s*[:\-]\s*(.+)$",
        text,
    ):
        unit_candidates.append(m.group(1).strip())

    # Hiring-unit lead-in phrases (excludes partner/collaborate phrases!)
    partner_guard = re.compile(
        r"(?:partner(?:s|ing)?\s+with|collaborat(?:e|ing)\s+with|work\s+alongside|"
        r"support(?:s|ing)?\s+all\s+(?:colleges|schools)|including\s+the\s+(?:school|college)\s+of)",
        re.I,
    )
    for line in text.splitlines()[:45]:
        if partner_guard.search(line):
            continue
        m_lead = re.search(
            r"(?:the\s+)?((?:school|college)\s+of\s+[A-Za-z &/-]{3,45}|"
            r"center\s+for\s+teaching(?:\s+(?:and|&)\s+learning)?|"
            r"[A-Z]{2,6}\s+Med(?:\b|\s+School\s+of\s+Medicine)|"
            r"office\s+of\s+(?:online\s+learning|academic\s+affairs|educational\s+development)|"
            r"academic\s+medical\s+center|"
            r"graduate\s+medical\s+education|"
            r"TRM\s+Academy(?:\s*[-–—]\s*Compliance)?)",
            line,
            re.I,
        )
        if m_lead:
            unit_candidates.append(m_lead.group(1).strip())

    # Check employer & title & location for explicit medical/nursing school or medical center sub-unit naming
    loc_str = str(structured_meta.get("location_raw") or "")
    combined_header = f"{employer} | {title} | {loc_str}"
    for rx in (
        r"(?:school|college)\s+of\s+(?:medicine|nursing|pharmacy|dentistry|veterinary\s+medicine|law|engineering|aviation)",
        r"\b[A-Z]{2,6}\s+Med\b",
        r"\b(?:medical\s+center|health\s+sciences\s+center|disease\s+group|clinic\s+care)\b",
        r"center\s+for\s+teaching(?:\s+(?:and|&)\s+learning)?",
        r"TRM\s+Academy",
    ):
        m = re.search(rx, combined_header, re.I)
        if m:
            unit_candidates.insert(0, m.group(0).strip())

    hiring_unit = unit_candidates[0] if unit_candidates else ""
    unit_blob = " | ".join(unit_candidates)

    sub_rules: tuple[tuple[str, str], ...] = (
        ("school_of_medicine", r"\b(?:school\s+of\s+medicine|college\s+of\s+medicine|medical\s+school|[A-Z]{2,6}\s+Med|disease\s+group)\b"),
        ("college_of_nursing", r"\b(?:school\s+of\s+nursing|college\s+of\s+nursing|nursing\s+school)\b"),
        ("pharmacy_dentistry_vet", r"\b(?:school|college)\s+of\s+(?:pharmacy|dentistry|dental|veterinary)\b"),
        ("gme_ume_lcme", r"\b(?:graduate\s+medical\s+education|undergraduate\s+medical\s+education|\bgme\b|\bume\b|\blcme\b|medical\s+clerkships?)\b"),
        ("clinical_allied_health", r"\b(?:school|college)\s+of\s+(?:allied\s+health|health\s+sciences|clinical\s+sciences)|health\s+sciences\s+center|clinic\s+care\b"),
        ("academic_medical_center", r"\b(?:academic\s+medical\s+center|medical\s+center|university\s+hospital|health\s+system)\b"),
        ("college_of_engineering_aviation", r"\b(?:college|school)\s+of\s+(?:engineering|aviation|aeronautics)\b"),
        ("law_school", r"\b(?:school\s+of\s+law|college\s+of\s+law|law\s+school)\b"),
    )
    for cat, rx in sub_rules:
        m = re.search(rx, unit_blob, re.I)
        if m:
            return hiring_unit or m.group(0).strip(), cat, m.group(0).strip()

    # Also check body for explicit medical-education hiring context if not partnered
    for line in text.splitlines()[:40]:
        if partner_guard.search(line):
            continue
        m_gme = re.search(
            r"\b(?:school\s+of\s+medicine\s+seeks|join\s+(?:the\s+)?(?:school|college)\s+of\s+(?:medicine|nursing)|"
            r"lcme\s+accreditation|gme\s+residency\s+program|medical\s+students?\s+and\s+residents)\b",
            line,
            re.I,
        )
        if m_gme:
            cat = "college_of_nursing" if "nursing" in m_gme.group(0).lower() else "school_of_medicine"
            return hiring_unit or m_gme.group(0).strip(), cat, m_gme.group(0).strip()

    if hiring_unit:
        return hiring_unit, "general_higher_ed_unit", hiring_unit
    return "", "general", ""


def _classify_domain(
    employer: str,
    title: str,
    hiring_unit: str,
    text: str,
    segment_hint: str = "",
) -> tuple[str, bool, str]:
    """Classify two-tier employer + role domain cleanly with explicit boundary nuances."""
    emp_low = employer.lower()
    title_low = title.lower()
    intro = "\n".join(text.splitlines()[:25])
    emp_and_intro = f"{employer}\n{title}\n{intro}"

    is_ky_public = bool(
        re.search(
            r"\b(?:commonwealth\s+of\s+kentucky|kentucky\s+department|kentucky\s+public\s+protection|"
            r"kentucky\s+cabinet|university\s+of\s+kentucky|morehead\s+state|eastern\s+kentucky\s+university|"
            r"western\s+kentucky\s+university|northern\s+kentucky\s+university|kentucky\s+state\s+university|"
            r"kctcs|kentucky\s+community\s+and\s+technical)\b",
            emp_and_intro,
            re.I,
        )
    )

    # 1. Special boundary: Non-banking compliance/tech training academy Instructional Designer (e.g. TRM Labs / TRM Academy)
    is_learning_design_role = bool(
        re.search(
            r"\b(?:instructional\s+designer|learning\s+designer|educational\s+developer|"
            r"curriculum\s+(?:designer|developer|manager)|academy\s+(?:instructor|designer|manager))\b",
            title_low,
        )
    )
    if is_learning_design_role and re.search(
        r"\b(?:trm\s+labs|trm\s+academy|compliance\s+academy|blockchain\s+intelligence\s+academy|"
        r"academy\s*[-–—]\s*compliance|training\s+academy|regulatory\s+compliance\s+training|"
        r"compliance\s+training\s+(?:program|academy|curriculum))\b",
        emp_and_intro,
        re.I,
    ) and not re.search(
        r"\b(?:bank|credit\s+union|mortgage\s+lender|consumer\s+lending|insurance\s+(?:group|company|carrier)|hospital)\b",
        employer,
        re.I,
    ):
        m = re.search(
            r"(?:trm\s+labs|trm\s+academy|compliance\s+academy|training\s+academy|regulatory\s+compliance\s+training)",
            emp_and_intro,
            re.I,
        )
        return "tech_compliance_academy", is_ky_public, (m.group(0) if m else employer)

    # 2. K-12 Classroom / Campus-Bound School Roles (permanent exclusion)
    is_corporate_principal = bool(
        re.search(
            r"\bprincipal\s+(?:instructional|learning|program|project|curriculum|solutions?|product|operations)\b",
            title_low,
        )
    )
    if not is_corporate_principal:
        m_k12 = re.search(
            r"\b(?:high\s+school\s+[\w\s]{0,25}teacher|middle\s+school\s+[\w\s]{0,25}teacher|"
            r"elementary\s+(?:school\s+)?teacher|classroom\s+teacher|substitute\s+teacher|"
            r"interim\s+teacher|virtual\s+(?:k-?12\s+)?teacher|online\s+teacher|"
            r"special\s+education\s+teacher|paraprofessional|instructional\s+aide|"
            r"school\s+counselor|assistant\s+principal|associate\s+principal|vice\s+principal|"
            r"school\s+principal|academic\s+dean|dean\s+of\s+(?:students|culture|academics|instruction)|"
            r"\b(?:social\s+studies|math|english|science|history)\s+teacher\b)\b",
            title,
            re.I,
        )
        if m_k12 and not re.search(r"\b(?:university|college)\b", emp_low):
            return "k12_classroom_school", is_ky_public, m_k12.group(0).strip()

    # 3. Customer-Service-Facing Roles (Hard-excluded across ALL employers including EdTech/Public Sector)
    # Excludes Customer Success (CSM), Client Success, Customer Service, Customer/Client Support,
    # Client Services, Help/Service Desk, Call Center, and Customer Care/Experience/Operations.
    # Preserves curriculum/training ("Customer Education") and institutional District/Partner Partnerships.
    m_cs = re.search(
        r"\b(?:(?:enterprise\s+|senior\s+|principal\s+|associate\s+|strategic\s+|inside\s+)?(?:customer|client)\s+"
        r"(?:success|service|services|support|care|experience|advocacy|relations|operations)|"
        r"(?:technical|product|application|desktop|tier\s*[123])\s+support|"
        r"help\s*desk|service\s*desk|call\s+center|contact\s+center|"
        r"(?:customer|client|member|account)\s+support\s*(?:specialist|representative|agent|associate|engineer|lead|manager|analyst)?|"
        r"member\s+services|\bcsm\b)\b",
        title,
        re.I,
    )
    if m_cs:
        return "customer_service_facing", is_ky_public, m_cs.group(0).strip()

    # 3b. Cold Quota Commercial Sales & Corporate SaaS BizOps/RevOps/GTM
    # Consultative Institutional District/Partner Partnerships remain eligible ONLY in Education/EdTech/Higher Ed/Nonprofit/Civic/Workforce.
    is_edu_or_civic_context = bool(
        segment_hint in {
            "higher_ed_general",
            "edtech_curriculum_assessment",
            "civic_workforce_nonprofit",
            "ky_public_and_adult_ed",
        }
        or re.search(
            r"\b(?:school\s+district|k-?12|higher\s+ed(?:ucation)?|university|college|educator|teachers?|"
            r"curriculum|classroom|students?|nonprofit|501\(c\)\(3\)|civic|municipality|local\s+government|"
            r"public\s+sector|workforce\s+development|edtech|commonlit|newsela|goguardian|cengage|"
            r"curriculum\s+associates|cambium|air\s+reading|lena\s+foundation|committee\s+for\s+children|"
            r"cleargov|college\s+board|leading\s+educators|edreports|instructure|amplify|coursera|"
            r"khan\s+academy|peoplegrove|12twenty|symplicity|donorschoose|360learning|brilliant|maven)\b",
            f"{employer}\n{title}\n{intro[:1400]}",
            re.I,
        )
    )
    m_bizops = re.search(
        r"\b(?:revenue\s+operations|\brevops\b|commercial\s+operations|business\s+operations|\bbizops\b|"
        r"gtm\s+enablement|go-?to-?market\s+(?:enablement|operations|strategy)|sales\s+operations|"
        r"sales\s+(?:enablement|learning|training|performance)|deal\s+desk|revenue\s+enablement|deposit\s+products)\b",
        f"{employer}\n{title}",
        re.I,
    )
    if m_bizops:
        return "cold_commercial_sales", is_ky_public, m_bizops.group(0).strip()

    is_edtech_consultative = bool(
        is_edu_or_civic_context
        and re.search(
            r"\b(?:district\s+partnership|partner\s+success|"
            r"school\s+partnership|education\s+partnership|curriculum\s+adoption|implementation\s+success)\b",
            title_low,
        )
    )
    # Non-Education Hospitality/Commercial Enablement -> reject
    if not is_edu_or_civic_context and re.search(
        r"\bmanager,\s*training\s+and\s+enablement\b",
        title_low,
    ):
        return "cold_commercial_sales", is_ky_public, title.strip()

    dept_is_sales = bool(re.search(r"\b(?:sales|account\s+management|revenue\s+sales)\b", hiring_unit or "", re.I))
    if not is_edtech_consultative:
        m_sales = re.search(
            r"\b(?:account\s+executive|account\s+director|sales\s+consultant|demand\s+generation|"
            r"sales\s+development\s+representative|\bsdr\b|\bbdr\b|pre-?sales|"
            r"business\s+development\s+representative|inside\s+sales\s+rep|regional\s+sales|"
            r"territory\s+sales|enterprise\s+sales|quota[\s-]*carrying\s+sales|"
            r"outbound\s+cold\s+calling|commission[\s-]*based\s+sales|"
            r"annual\s+giving|major\s+gifts|planned\s+giving|donor\s+relations)\b",
            f"{title}\n{intro}",
            re.I,
        )
        if m_sales:
            return "cold_commercial_sales", is_ky_public, m_sales.group(0).strip()
        if dept_is_sales and re.search(r"\b(?:sales|account|quota|pipeline)\b", f"{title}\n{intro}", re.I):
            return "cold_commercial_sales", is_ky_public, hiring_unit or title

    # 4. Employer-level excluded domains (checked on employer name + employer self-description)
    # Public agencies / broad general universities are NOT auto-banned by healthcare words inside benefits sections.
    employer_excl_rules: tuple[tuple[str, str], ...] = (
        (
            "health_plan_pbm",
            r"\b(?:smithrx|scan\s+health\s+plan|humana|pharmacy\s+benefit\s+manager|\bpbm\b|"
            r"health\s+plan|medicare\s+advantage|managed\s+care\s+plan|blue\s+cross|aetna|cigna|unitedhealthcare)\b",
        ),
        (
            "healthcare_clinical",
            r"\b(?:gohealth|urgent\s+care|dana-?farber|hone\s+health|commonspirit|upmc|stepful|"
            r"hospital\s+system|health\s+system|medical\s+center|clinical\s+operations|"
            r"patient\s+care\s+delivery|behavioral\s+health\s+clinic|telehealth\s+clinic|cancer\s+institute|"
            r"health\s+technology\s+company|healthtech|clinical\s+and\s+diagnostics|"
            r"disease\s+group|sterile\s+processing|surgical\s+technologist|patient\s+experience|"
            r"medical\s+assistant\s+(?:training|certification)|pharmacy\s+technician\s+training)\b",
        ),
        (
            "pharma_biotech",
            r"\b(?:pharmaceuticals?|biotech(?:nology)?|biopharma|life\s+sciences|drug\s+discovery|"
            r"lab\s+informatics|clinical\s+trials\s+sponsor|"
            r"medical\s+device\s+manufacturer|fda\s+regulatory\s+affairs|ectd\s+submissions)\b",
        ),
        (
            "medical_staffing",
            r"\b(?:jackson\s+healthcare|medical\s+staffing|nurse\s+staffing|healthcare\s+staffing|locum\s+tenens)\b",
        ),
        (
            "banking_lending",
            r"\b(?:american\s+bankers\s+association|bankers\s+association|\baffirm\b|rocket\s+money|"
            r"deposit\s+products|personal\s+finance\s+app|consumer\s+finance|neobank|fintech\s+lending|"
            r"consumer\s+lending|buy\s+now\s+pay\s+later|commercial\s+bank(?:ing)?|retail\s+bank(?:ing)?|"
            r"credit\s+union|mortgage\s+lender|loan\s+origination|banking\s+industry|bsa/aml|"
            r"financial\s+institutions|midwest\s+bank|national\s+bank|"
            r"pnc\s+bank|wells\s+fargo|jpmorgan|capital\s+one|state\s+street)\b",
        ),
        (
            "accounting_investment",
            r"\b(?:alliancebernstein|investment\s+management|wealth\s+management|asset\s+management|"
            r"hedge\s+fund|private\s+equity\s+firm|cpa\s+firm|public\s+accounting\s+firm|tax\s+advisory\s+firm|"
            r"fp&a|order\s+to\s+cash|record\s+to\s+report|internal\s+audit|finance\s+transformation|"
            r"professor\s+of\s+accounting(?:/finance)?)\b",
        ),
        (
            "insurance",
            r"\b(?:farmers\s+insurance|national\s+general\s+insurance|insurance\s+group|"
            r"insurance\s+company|insurance\s+carrier|property\s+(?:and|&)\s+casualty\s+insurance|"
            r"auto\s+insurance|life\s+insurance|claims\s+underwriting|actuarial\s+services)\b",
        ),
        (
            "aviation_aerospace_defense",
            r"\b(?:embry-?riddle|aeronautical\s+university|aerospace\s+(?:corporation|systems|defense)|"
            r"defense\s+contractor|weapons\s+systems|lockheed\s+martin|raytheon|northrop\s+grumman|"
            r"boeing|security\s+clearance\s+required|clearance\s*:\s*(?:dod|secret|top\s+secret|ts/sci)|"
            r"dod\s+secret|active\s+(?:secret|top\s+secret)\s+clearance|"
            r"airline\s+operations|aviation\s+maintenance)\b",
        ),
        (
            "heavy_engineering_oil_construction",
            r"\b(?:oil\s+(?:and|&)\s+gas|petroleum\s+refin|heavy\s+construction|civil\s+engineering\s+firm|"
            r"chemical\s+manufacturing|mining\s+operations|fedramp|ping\s+identity|power\s+systems\s+manager|"
            r"identity\s+(?:and|&)\s+access\s+management|threat\s+hunting|professor\s+of\s+(?:mechanical|electrical|civil)\s+engineering)\b",
        ),
        (
            "law_firm_legal_practice",
            r"\b(?:law\s+firm|immigration\s+law\s+firm|litigation\s+practice|attorneys\s+at\s+law|legal\s+practice\s+llp)\b",
        ),
    )

    # Check employer name + title first (authoritative), then intro self-description
    for cat, rx in employer_excl_rules:
        m = re.search(rx, f"{employer}\n{title}", re.I)
        if m:
            return cat, is_ky_public, m.group(0).strip()

    # Do not let a broad university's mention of an on-campus medical center trigger employer-level healthcare ban
    is_broad_university = bool(
        re.search(r"\b(?:university|college|community\s+college)\b", emp_low)
        and not re.search(r"\b(?:aeronautical|medical\s+university|health\s+sciences\s+university|nursing)\b", emp_low)
    )
    if not is_broad_university and not is_ky_public:
        for cat, rx in employer_excl_rules:
            m = re.search(rx, intro, re.I)
            if m:
                return cat, is_ky_public, m.group(0).strip()

    # 5. Positive target domain classification
    if is_ky_public:
        return "ky_public_agency", True, employer
    if is_broad_university or segment_hint == "higher_ed_general":
        return "higher_ed", is_ky_public, employer
    if re.search(
        r"\b(?:commonlit|newsela|curriculum\s+associates|cambium|air\s+reading|lena\s+foundation|"
        r"instructure|amplify|coursera|clever|khan\s+academy|edmentum|great\s+minds|ixl|nwea|"
        r"edreports|teaching\s+lab|leading\s+educators|goguardian|d2l|articulate|brainpop|seesaw|"
        r"schoolstatus|teachstone|classdojo|outschool|amira|magicschool|brightwheel|edpuzzle|"
        r"skillsoft|udemy|degreed|docebo|betterup|learneo|thinkific|360learning|learnupon|"
        r"absorb\s+lms|litmos|walkme|mindtickle|allego|opensesame|vector\s+solutions|"
        r"college\s+board|cengage|scholastic|committee\s+for\s+children|brilliant\.org|maven|"
        r"peoplegrove|12twenty|symplicity|donorschoose|cleargov|circle\.so|mighty\s+networks|"
        r"education\s+development\s+center|american\s+institutes\s+for\s+research|edtech|schoolytics)\b",
        emp_and_intro,
        re.I,
    ) or segment_hint in {"edtech_curriculum_assessment", "edtech_partnerships_solutions"}:
        return "edtech", is_ky_public, employer
    if re.search(
        r"\b(?:equus|workforce\s+development|workforce\s+solutions|jobs\s+for\s+the\s+future|"
        r"merit\s+america|guild|multiverse|springboard|general\s+assembly|correlation\s+one|"
        r"pathstream|udacity|pursuit|educationsuperhighway|nava\s+pbc|code\s+for\s+america|civicactions)\b",
        emp_and_intro,
        re.I,
    ):
        return "workforce_services", is_ky_public, employer
    if re.search(
        r"\b(?:boxing|wrestling|athletic\s+commission|sports\s+governance|ncaa|hudl|teamworks|playon|"
        r"riot\s+games|epic\s+games|roblox|twitch|gamechanger|the\s+athletic|esports|e-?sports)\b",
        emp_and_intro,
        re.I,
    ):
        return "sports_governance", is_ky_public, employer
    if re.search(
        r"\b(?:jump\s+450|digital\s+media|creative\s+agency|media\s+operations|wikimedia|mozilla|gitlab|zapier|"
        r"power\s+digital|vaynermedia|bounteous|wpromote|brainlabs|r/ga|jellyfish|instrument|"
        r"mubi|neon|wistia|patreon|vimeo|descript|heygen|synthesia|elevenlabs)\b",
        emp_and_intro,
        re.I,
    ):
        return "media_digital_ops", is_ky_public, employer
    if re.search(r"\b(?:nonprofit|501\(c\)\(3\)|foundation|civic|public\s+benefit|policy\s+institute)\b", intro, re.I):
        return "civic_nonprofit", is_ky_public, employer

    return "general_business", is_ky_public, employer


def _extract_qualifications(title: str, text: str) -> tuple[list[str], list[str], dict[str, int], str]:
    """Extract ONLY confirmed mandatory hard disqualifiers (never preferred/learnable skills)."""
    required_creds: list[str] = []
    preferred: list[str] = []
    years_by_fn: dict[str, int] = {}
    cred_quote = ""

    # Split text into required vs preferred sections heuristically
    in_preferred = False
    for line in text.splitlines():
        low = line.lower().strip()
        if re.match(r"^(?:preferred|desired|nice\s+to\s+have|bonus|pluses)\b", low):
            in_preferred = True
            continue
        if re.match(r"^(?:required|minimum|basic\s+qualifications|what\s+you\s+bring|must\s+have|responsibilities|duties)\b", low):
            in_preferred = False
            continue

        # Capture learnable tools into preferred_qualifications (NEVER hard disqualifiers)
        for skill in ("canvas", "storyline", "articulate", "wcag", "salesforce", "tableau", "sql", "d2l", "blackboard"):
            if re.search(rf"\b{skill}\b", low) and skill not in preferred:
                preferred.append(skill)

        # Capture years of experience
        m_yrs = re.search(r"\b(\d{1,2})\+?\s*(?:to\s*\d{1,2}\s*)?years?\s+(?:of\s+)?([a-z /&-]{3,35})", low)
        if m_yrs and not in_preferred:
            yrs = int(m_yrs.group(1))
            fn_label = m_yrs.group(2).strip()[:30]
            years_by_fn[fn_label] = max(yrs, years_by_fn.get(fn_label, 0))

        if in_preferred or re.search(r"\b(?:preferred|desired|nice\s+to\s+have|a\s+plus|bonus|or\s+equivalent)\b", low):
            continue

        hard_patterns = (
            ("mandatory_phd", r"\b(?:ph\.?d\.?|doctorate|doctoral\s+degree)\s+(?:is\s+)?(?:required|mandatory|must\s+hold)\b|\brequired\s*:\s*.*(?:ph\.?d\.?|doctorate)\b"),
            ("mandatory_jd", r"\b(?:j\.?d\.?|juris\s+doctor)\s+(?:is\s+)?(?:required|mandatory)|\blicensed\s+attorney\s+required\b"),
            ("mandatory_rn_md_clinical_license", r"\b(?:active\s+rn\s+license|registered\s+nurse\s+license|m\.?d\.?/d\.?o\.?\s+required|clinical\s+licensure\s+required|active\s+lcsw)\b"),
            ("mandatory_cpa", r"\b(?:active\s+cpa\s+license|cpa\s+(?:certification\s+)?(?:is\s+)?required)\b"),
            ("mandatory_cs_se_degree", r"\b(?:bachelor'?s|master'?s|b\.?s\.?)\s+(?:degree\s+)?in\s+(?:computer\s+science|software\s+engineering)\s+(?:is\s+)?required\b"),
        )
        for code, rx in hard_patterns:
            m = re.search(rx, line, re.I)
            if m and code not in required_creds:
                required_creds.append(code)
                if not cred_quote:
                    cred_quote = m.group(0).strip()

    # Pure cloud/backend infrastructure TPM, ML/AI Research Scientist, QA/Cloud/SWE Engineer, or IT Helpdesk Support
    if re.search(
        r"\b(?:technical\s+program\s+manager[,\s\-]+(?:infrastructure|core\s+infra|platform\s+infra|ml\s+infra)|"
        r"curriculum\s+manager\s*[-–—]\s*software\s+engineering|"
        r"applied\s+researcher|research\s+scientist|machine\s+learning\s+researcher|continual\s+learning|"
        r"qa\s+lead|quality\s+assurance\s+(?:lead|engineer)|software\s+test\s+engineer|\bsdet\b|"
        r"cloud\s+engineer|software\s+engineer|data\s+engineer|devops\s+engineer|site\s+reliability\s+engineer|"
        r"ml\s+engineer|platform\s+engineer|information\s+technology\s+support\s+specialist|it\s+support\s+specialist)\b",
        title,
        re.I,
    ) and "mandatory_cs_se_degree" not in required_creds:
        required_creds.append("mandatory_cs_se_degree")
        if not cred_quote:
            cred_quote = title.strip()

    # Check executive VP / Dean / Provost / Graduate Faculty titles
    if re.search(
        r"\b(?:dean\s+of\s+(?:academic\s+affairs|faculty|students|college|school|arts|sciences)|"
        r"academic\s+dean|associate\s+dean|vice\s+provost|provost|chief\s+academic\s+officer)\b",
        title,
        re.I,
    ):
        if "executive_vp_dean_10plus_years" not in required_creds:
            required_creds.append("executive_vp_dean_10plus_years")
            if not cred_quote:
                cred_quote = title.strip()
    elif re.search(r"\b(?:vice\s+president|\bvp\b|dean\s+of)\b", title, re.I):
        m_exec = re.search(r"\b(?:1[0-9]|20)\+?\s*years?\b[^.\n]{0,60}\b(?:executive|senior\s+leadership|senior\s+administrative|higher\s+education\s+administration)\b", text, re.I)
        if m_exec:
            required_creds.append("executive_vp_dean_10plus_years")
            if not cred_quote:
                cred_quote = m_exec.group(0).strip()

    if re.search(
        r"\b(?:faculty\s+for\s+(?:m\.?s\.?|ph\.?d\.?)|core\s+faculty|tenure-?track\s+faculty|"
        r"assistant\s+professor|associate\s+professor)\b",
        title,
        re.I,
    ) and "mandatory_phd" not in required_creds:
        required_creds.append("mandatory_phd")
        if not cred_quote:
            cred_quote = title.strip()

    return required_creds, preferred, years_by_fn, cred_quote


def _extract_core_functions(title: str, text: str) -> list[str]:
    blob = f"{title}\n{text[:3500]}".lower()
    fn_map = {
        "instructional_design": r"\b(?:instructional\s+design|educational\s+developer|course\s+design|learning\s+experience|lms|pedagogy)\b",
        "curriculum_and_assessment": r"\b(?:curriculum|standards\s+alignment|assessment\s+design|instructional\s+materials|curriculum\s+adoption)\b",
        "adult_professional_learning": r"\b(?:professional\s+learning|professional\s+development|learning\s+operations|faculty\s+development|educator\s+training|adult\s+learning|coaching\s+specialist|design\s+and\s+coaching)\b",
        "district_partnerships": r"\b(?:district\s+partnership|partner\s+success|school\s+partnership|district\s+onboarding|district\s+relationship)\b",
        "edtech_solutions_analytics": r"\b(?:solution\s+architect|solutions\s+architect|learning\s+analytics|schoolytics|technical\s+implementation|edtech\s+implementation|(?<!curriculum\s)implementation\s+manager|outcomes\s+technology|learning\s+product|product\s+management)\b",
        "pmo_program_management": r"\b(?:program\s+management\s+office|\bpmo\b|project\s+manager|program\s+manager|program\s+director|director\s+of\s+programs|student\s+activation|credit\s+mobility|program\s+coordinator|strategic\s+projects|cross-?functional\s+deliverables)\b",
        "people_culture_workforce": r"\b(?:people\s+and\s+culture|people\s+partner|hr\s+business\s+partner|human\s+resources|workforce\s+development|talent\s+development|organizational\s+development)\b",
        "regulatory_compliance_admin": r"\b(?:regulatory\s+compliance|state\s+licensing|commission|compliance\s+academy|compliance\s+training|public\s+protection|sports\s+governance)\b",
    }
    found: list[str] = []
    for fn_name, rx in fn_map.items():
        if re.search(rx, blob):
            found.append(fn_name)
    return found


def _check_source_integrity(employer: str, title: str, clean_text: str) -> list[str]:
    issues: list[str] = []
    emp_clean = employer.strip()
    title_clean = title.strip()

    if not emp_clean or emp_clean.lower() in {
        "unknown", "confidential", "n/a", "none", "employer", "company", "hiring company", "undisclosed"
    }:
        issues.append("missing_employer")
    elif title_clean and (
        emp_clean.lower() == title_clean.lower() or _TITLE_FRAGMENT_EMPLOYER_RX.match(emp_clean)
    ):
        issues.append("employer_equals_title_fragment")

    if _SPA_SHELL_RX.search(clean_text[:600]):
        issues.append("spa_or_blocked_shell")

    # Repeated-title junk check (e.g., "Project Manager III Project Manager III ...")
    tokens = re.findall(r"[a-z0-9]+", clean_text.lower())
    meaningful_len = len(clean_text.strip())
    if meaningful_len < 400:
        issues.append("truncated_text_under_400_chars")
    elif len(tokens) >= 12:
        unique_ratio = len(set(tokens)) / len(tokens)
        if unique_ratio < 0.22:
            issues.append("repeated_title_or_boilerplate_junk")

    return issues


def extract_facts_deterministic(
    posting: dict[str, Any],
    segment_hint: str = "",
) -> PostingFacts:
    """Fast, zero-cost deterministic baseline extractor with verified verbatim quotes."""
    title = str(posting.get("title", "")).strip()
    raw_employer = str(posting.get("raw_employer_name", "")).strip()
    location_raw = str(posting.get("location_raw", "")).strip()
    structured_meta = posting.get("structured_meta") or {}
    if isinstance(structured_meta, str):
        try:
            structured_meta = json.loads(structured_meta)
        except json.JSONDecodeError:
            structured_meta = {}

    raw_text = html_to_clean_text(str(posting.get("clean_text", "")))
    safe_text = sanitize_prompt_injections(raw_text)
    source_corpus = build_source_corpus(title, raw_employer, location_raw, safe_text, structured_meta)

    integrity_issues = _check_source_integrity(raw_employer, title, safe_text)
    pay_min, pay_max, pay_period, comp_quote = _extract_compensation(safe_text)
    geo = _extract_work_arrangement_and_geo(title, location_raw, safe_text, structured_meta)
    emp_type, emp_type_quote = _extract_employment_type(title, safe_text, structured_meta)
    hiring_unit, hiring_unit_cat, unit_quote = _extract_hiring_unit(
        title, raw_employer, safe_text, {**structured_meta, "location_raw": location_raw}
    )
    domain_cat, is_ky_public, domain_quote = _classify_domain(
        raw_employer, title, hiring_unit, safe_text, segment_hint=segment_hint
    )
    req_creds, pref_quals, yrs_by_fn, cred_quote = _extract_qualifications(title, safe_text)
    core_fns = _extract_core_functions(title, safe_text)

    # STRICT posted_at discipline: ONLY employer-provided posted_at, NEVER discovered_at!
    posted_at = posting.get("posted_at") or None
    if posted_at is not None:
        posted_at = _normalize_iso_date(str(posted_at))

    quotes: dict[str, str] = {}
    if raw_employer:
        quotes["employer_name"] = raw_employer
    if comp_quote:
        quotes["compensation"] = comp_quote
    if geo["work_quote"]:
        quotes["work_arrangement"] = geo["work_quote"]
    if geo["geo_quote"]:
        quotes["geography"] = geo["geo_quote"]
    if emp_type_quote:
        quotes["employment_type"] = emp_type_quote
    if unit_quote:
        quotes["hiring_unit"] = unit_quote
    if domain_quote:
        quotes["domain"] = domain_quote
    if cred_quote:
        quotes["required_credentials"] = cred_quote

    facts = PostingFacts(
        employer_name=raw_employer,
        title=title,
        hiring_unit=hiring_unit,
        hiring_unit_category=hiring_unit_cat,
        domain_category=domain_cat,
        is_ky_public=is_ky_public,
        work_arrangement=geo["work_arrangement"],
        remote_explicitly_negated=geo["remote_explicitly_negated"],
        office_location=geo["office_location"],
        office_days_per_week=geo["office_days_per_week"],
        us_remote_unenumerated=geo["us_remote_unenumerated"],
        territory_ambiguous=geo["territory_ambiguous"],
        states_allowed=geo["states_allowed"],
        states_excluded=geo["states_excluded"],
        pay_min=pay_min,
        pay_max=pay_max,
        pay_period=pay_period,
        employment_type=emp_type,
        required_years_by_function=yrs_by_fn,
        required_credentials=req_creds,
        preferred_qualifications=pref_quals,
        core_functions=core_fns,
        posted_at=posted_at,
        meaningful_char_count=len(safe_text),
        source_integrity_issues=integrity_issues,
        evidence_quotes=quotes,
    )
    return verify_evidence_quotes(facts, source_corpus, strict_null_unverified=True)


def _normalize_iso_date(raw: str) -> str | None:
    s = raw.strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        m = re.search(r"(\d{4}-\d{2}-\d{2})", s)
        if m:
            return f"{m.group(1)}T00:00:00Z"
    return None


# ---------------------------------------------------------------------------
# Pluggable Free-Tier LLM Reader (Strictly Extraction, NEVER Policy Judging)
# ---------------------------------------------------------------------------

def merge_llm_extraction_with_quote_verification(
    baseline: PostingFacts,
    llm_payload: dict[str, Any],
    source_corpus: str,
) -> PostingFacts:
    """Safely merge an optional free-tier LLM structured JSON extraction into baseline facts.

    Every LLM-claimed field MUST carry an exact verbatim evidence quote present in source_corpus;
    any unverified or hallucinated quote causes that field to be rejected and recorded in rejected_quotes.
    """
    norm_source = normalize_for_quote_match(source_corpus)
    llm_quotes = llm_payload.get("evidence_quotes") or {}
    merged = PostingFacts.from_dict(baseline.to_dict())

    def _quote_is_valid(key: str) -> str | None:
        q = str(llm_quotes.get(key) or "").strip()
        if not q:
            return None
        if len(normalize_for_quote_match(q)) >= 3 and normalize_for_quote_match(q) in norm_source:
            return q
        merged.rejected_quotes[f"llm:{key}"] = q
        return None

    # Compensation
    if "pay_max" in llm_payload and llm_payload["pay_max"] is not None:
        q = _quote_is_valid("compensation")
        if q:
            merged.pay_min = llm_payload.get("pay_min")
            merged.pay_max = float(llm_payload["pay_max"])
            merged.pay_period = str(llm_payload.get("pay_period") or "annual")
            merged.evidence_quotes["compensation"] = q

    # Work arrangement (never allow LLM to undo a verified deterministic explicit negation)
    if (
        "work_arrangement" in llm_payload
        and llm_payload["work_arrangement"] in {"remote", "hybrid", "onsite"}
        and not baseline.remote_explicitly_negated
    ):
        q = _quote_is_valid("work_arrangement")
        if q:
            merged.work_arrangement = llm_payload["work_arrangement"]
            merged.evidence_quotes["work_arrangement"] = q
            if llm_payload["work_arrangement"] == "onsite":
                merged.remote_explicitly_negated = True

    # Hiring unit
    if llm_payload.get("hiring_unit"):
        q = _quote_is_valid("hiring_unit")
        if q:
            merged.hiring_unit = str(llm_payload["hiring_unit"])
            merged.evidence_quotes["hiring_unit"] = q

    return verify_evidence_quotes(merged, source_corpus, strict_null_unverified=True)


def call_free_tier_llm_reader(
    posting_text: str,
    provider: str,
    api_key: str,
    timeout: float = 20.0,
) -> dict[str, Any] | None:
    """Optional free-tier Gemini or Groq reader strictly for JSON PostingFacts extraction."""
    if not api_key:
        return None
    prompt = (
        "Extract ONLY factual fields from the job posting below into strict JSON with keys: "
        "pay_min, pay_max, pay_period, work_arrangement, hiring_unit, evidence_quotes (object mapping "
        "field name to EXACT verbatim substring copied from the posting). Never judge fit or invent text.\n\n"
        f"{sanitize_prompt_injections(posting_text)[:8000]}"
    )
    try:
        if provider == "gemini":
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                f"gemini-2.0-flash:generateContent?key={api_key}"
            )
            body = {
                "contents": [{"parts": [{"text": prompt}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
            }
            resp = httpx.post(url, json=body, timeout=timeout)
            resp.raise_for_status()
            txt = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
            return json.loads(txt)
        if provider == "groq":
            resp = httpx.post(
                "https://api.groq.com/openai/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": "llama-3.1-8b-instant",
                    "temperature": 0.0,
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "user", "content": prompt}],
                },
                timeout=timeout,
            )
            resp.raise_for_status()
            txt = resp.json()["choices"][0]["message"]["content"]
            return json.loads(txt)
    except Exception:
        return None
    return None
