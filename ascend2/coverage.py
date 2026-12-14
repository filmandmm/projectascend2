"""Coverage-driven polite home-PC collection, lead resolution & budgeted sessions (Owner: coverage).

Design invariants (ADR-005 & mistakestoavoid.txt):
- Curated 6-track employer universe (config/universe.yaml) — NOT unfocused crawling of 11k sites.
- Positive-relevance intake filter targeting the 6 validated tracks so we don't ingest 99% junk.
- Strict polite public HTTP behavior: Retry-After backoff, jitter, per-tenant concurrency=1 on Workday
  (limit <= 20), clean fail-closed 'blocked' status on 403/429 (NEVER bypass Cloudflare/blocks).
- Honest freshness: Greenhouse reads first_published ONLY (NEVER updated_at); missing dates stay None.
- Guaranteed 4-stage session budgeting: Discovery -> Lead Resolution -> Policy/EV Eval -> Health/Snapshot.
"""

from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx
import yaml

from ascend2.config import Settings
from ascend2.extract import (
    EXTRACTOR_VERSION,
    PostingFacts,
    extract_facts_deterministic,
    html_to_clean_text,
)
from ascend2.policy import load_policy
from ascend2.rank import evaluate_and_rank_posting
from ascend2.storage import (
    acquire_session_lock,
    get_base_rates,
    get_taste_affinities,
    release_session_lock,
    save_evaluation,
    save_posting_facts,
    upsert_employer,
    upsert_posting,
    utc_now_iso,
)

DEFAULT_UNIVERSE_PATH = Path(__file__).resolve().parent.parent / "config" / "universe.yaml"

# Positive-relevance intake signals across the 6 validated tracks (prevents ingesting unrelated engineering/sales junk)
INTAKE_POSITIVE_TITLE_RX = re.compile(
    r"\b(?:instructional|curriculum|learning|educational|education|faculty|academic|assessment|"
    r"accreditation|professional\s+development|professional\s+learning|learning\s+operations|"
    r"coaching\s+specialist|design\s+and\s+coaching|partner\s+success|"
    r"district\s+partnership|school\s+partnership|implementation|onboarding|solution\s+architect|"
    r"solutions\s+architect|solutions\s+consultant|product\s+manage(?:r|ment)|outcomes\s+technology|"
    r"student\s+activation|credit\s+mobility|program\s+manage(?:r|ment)|project\s+manage(?:r|ment)|"
    r"strategic\s+projects|program\s+coordinator|program\s+director|director.*programs?|"
    r"pmo|people\s+(?:and|&)\s+culture|people\s+partner|hr\s+business\s+partner|"
    r"human\s+resources|talent\s+development|workforce|operations\s+manager|regulatory|licensing|"
    r"compliance\s+training|academy|enablement|student\s+success|policy\s+coordinator|"
    r"sports\s+operations|event\s+operations|training\s+(?:manager|specialist|coordinator))\b",
    re.I,
)

INTAKE_OBVIOUS_NON_TARGET_RX = re.compile(
    r"\b(?:software\s+engineer|backend\s+engineer|frontend\s+engineer|devops|site\s+reliability|"
    r"machine\s+learning\s+engineer|ios\s+engineer|android\s+engineer|data\s+engineer|"
    r"account\s+executive|account\s+director|sales\s+consultant|sales\s+development\s+representative|"
    r"demand\s+generation|\bsdr\b|\bbdr\b|registered\s+nurse|nurse\s+practitioner|physician|pharmacist|dentist|"
    r"clinical\s+trial|general\s+counsel|paralegal|staff\s+accountant|tax\s+manager|actuary|"
    r"customer\s+success|client\s+success|customer\s+service|customer\s+support|client\s+services|"
    r"help\s*desk|service\s*desk|call\s+center|technical\s+support|"
    r"underwriter|warehouse\s+associate|forklift|custodian|janitor)\b",
    re.I,
)


def load_universe(universe_path: Path | None = None) -> dict[str, Any]:
    path = universe_path or DEFAULT_UNIVERSE_PATH
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid universe config: {path}")
    return data


def seed_universe(conn: sqlite3.Connection, universe: dict[str, Any]) -> int:
    count = 0
    for emp in universe.get("employers", []):
        emp_id = _make_id(f"{emp['ats']}:{emp['slug']}")
        extra = {k: v for k, v in emp.items() if k not in {"name", "segment", "ats", "slug"}}
        upsert_employer(
            conn,
            employer_id=emp_id,
            name=emp["name"],
            segment=emp["segment"],
            ats=emp["ats"],
            slug=emp["slug"],
            config=extra,
        )
        count += 1
    conn.commit()
    return count


def _make_id(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def passes_positive_intake_filter(title: str, segment: str) -> bool:
    """Keep roles aligned with our 6 validated tracks while skipping unrelated SWE/sales/clinical noise."""
    if INTAKE_OBVIOUS_NON_TARGET_RX.search(title):
        return False
    if INTAKE_POSITIVE_TITLE_RX.search(title):
        return True
    # Allow general titles from higher-ed/edtech/KY public segments only if not obviously excluded
    return segment in {"higher_ed_general", "ky_public_and_adult_ed"} and bool(
        re.search(r"\b(?:manager|director|specialist|coordinator|lead|designer|advisor|consultant)\b", title, re.I)
    )


def _polite_get(
    client: httpx.Client,
    url: str,
    headers: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[httpx.Response | None, str, int | None]:
    """Polite GET respecting Retry-After and failing closed cleanly on 403/429."""
    try:
        resp = client.get(url, headers=headers, params=params, follow_redirects=True)
        if resp.status_code in {403, 429}:
            retry_after = resp.headers.get("Retry-After")
            if resp.status_code == 429 and retry_after and retry_after.isdigit():
                wait = min(3.0, float(retry_after))
                time.sleep(wait)
            return None, "blocked", resp.status_code
        if resp.status_code >= 400:
            return None, "error", resp.status_code
        return resp, "readable", resp.status_code
    except httpx.HTTPError:
        return None, "error", None


def _parse_iso_or_rfc2822(raw: str | None) -> str | None:
    if not raw:
        return None
    s = str(raw).strip()
    if not s:
        return None
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        pass
    try:
        dt2 = parsedate_to_datetime(s)
        if dt2.tzinfo is None:
            dt2 = dt2.replace(tzinfo=UTC)
        return dt2.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def _epoch_ms_to_iso(val: Any) -> str | None:
    try:
        ms = float(val)
        if ms > 1e11:
            ms = ms / 1000.0
        dt = datetime.fromtimestamp(ms, tz=UTC)
        return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    except Exception:
        return None


def _safe_json(resp: httpx.Response) -> Any | None:
    """Parse JSON response safely, returning None on HTML/empty/malformed bodies."""
    try:
        return resp.json()
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# Structured ATS & Public Feed Adapters
# ---------------------------------------------------------------------------

def fetch_greenhouse(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Greenhouse public board API. STRICTLY reads first_published (NEVER updated_at!) for posted_at."""
    slug = emp["slug"]
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs"
    resp, status, code = _polite_get(client, url, params={"content": "true"})
    if resp is None:
        return [], status, code
    data = _safe_json(resp)
    if not isinstance(data, dict):
        return [], "error", code
    jobs = data.get("jobs") or []
    out: list[dict[str, Any]] = []
    for j in jobs:
        title = str(j.get("title") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        # CRITICAL HONEST FRESHNESS: Greenhouse updated_at is NEVER used as posted_at!
        posted_at = _parse_iso_or_rfc2822(j.get("first_published"))
        updated_at = _parse_iso_or_rfc2822(j.get("updated_at"))
        loc = (j.get("location") or {}).get("name") or ""
        depts = [d.get("name", "") for d in (j.get("departments") or []) if d.get("name")]
        clean_text = html_to_clean_text(str(j.get("content") or ""))
        job_url = str(j.get("absolute_url") or f"https://boards.greenhouse.io/{slug}/jobs/{j.get('id')}")
        out.append(
            {
                "posting_id": _make_id(f"gh:{slug}:{j.get('id')}"),
                "source_key": f"greenhouse:{slug}:{j.get('id')}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc,
                "url": job_url,
                "apply_url": job_url,
                "source_type": "greenhouse",
                "is_lead_only": False,
                "posted_at": posted_at,
                "posted_at_source": "greenhouse.first_published" if posted_at else "unknown",
                "updated_at": updated_at,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": ", ".join(depts),
                    "ats_id": str(j.get("id") or ""),
                },
            }
        )
    return out, "readable", code


def fetch_ashby(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    slug = emp["slug"]
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    resp, status, code = _polite_get(client, url, params={"includeCompensation": "true"})
    if resp is None:
        return [], status, code
    data = _safe_json(resp)
    if not isinstance(data, dict):
        return [], "error", code
    jobs = data.get("jobs") or []
    out: list[dict[str, Any]] = []
    for j in jobs:
        title = str(j.get("title") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        posted_at = _parse_iso_or_rfc2822(j.get("publishedAt"))
        loc = str(j.get("location") or "")
        is_remote = j.get("isRemote")
        workplace = str(j.get("workplaceType") or "")
        comp_summary = ""
        comp_obj = j.get("compensation") or {}
        if isinstance(comp_obj, dict) and comp_obj.get("compensationTierSummary"):
            comp_summary = f"\nCompensation: {comp_obj['compensationTierSummary']}"
        clean_text = html_to_clean_text(str(j.get("descriptionHtml") or j.get("descriptionPlain") or "")) + comp_summary
        job_url = str(j.get("jobUrl") or j.get("applyUrl") or f"https://jobs.ashbyhq.com/{slug}/{j.get('id')}")
        remote_type = "Remote" if is_remote is True else workplace
        out.append(
            {
                "posting_id": _make_id(f"ashby:{slug}:{j.get('id')}"),
                "source_key": f"ashby:{slug}:{j.get('id')}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc,
                "url": job_url,
                "apply_url": str(j.get("applyUrl") or job_url),
                "source_type": "ashby",
                "is_lead_only": False,
                "posted_at": posted_at,
                "posted_at_source": "ashby.publishedAt" if posted_at else "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": str(j.get("department") or j.get("team") or ""),
                    "employmentType": str(j.get("employmentType") or ""),
                    "remoteType": remote_type,
                },
            }
        )
    return out, "readable", code


def fetch_lever(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    slug = emp["slug"]
    url = f"https://api.lever.co/v0/postings/{slug}"
    resp, status, code = _polite_get(client, url, params={"mode": "json"})
    if resp is None:
        return [], status, code
    parsed = _safe_json(resp)
    if parsed is None:
        return [], "error", code
    jobs = parsed if isinstance(parsed, list) else []
    out: list[dict[str, Any]] = []
    for j in jobs:
        title = str(j.get("text") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        cats = j.get("categories") or {}
        posted_at = _epoch_ms_to_iso(j.get("createdAt"))
        lists_txt = "\n".join(
            f"{lst.get('text', '')}\n{html_to_clean_text(lst.get('content', ''))}"
            for lst in (j.get("lists") or [])
        )
        clean_text = "\n".join(
            p for p in [html_to_clean_text(j.get("description") or ""), lists_txt, html_to_clean_text(j.get("additional") or "")] if p
        )
        job_url = str(j.get("hostedUrl") or j.get("applyUrl") or "")
        out.append(
            {
                "posting_id": _make_id(f"lever:{slug}:{j.get('id')}"),
                "source_key": f"lever:{slug}:{j.get('id')}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": str(cats.get("location") or ""),
                "url": job_url,
                "apply_url": str(j.get("applyUrl") or job_url),
                "source_type": "lever",
                "is_lead_only": False,
                "posted_at": posted_at,
                "posted_at_source": "lever.createdAt" if posted_at else "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": str(cats.get("department") or cats.get("team") or ""),
                    "employmentType": str(cats.get("commitment") or ""),
                    "remoteType": str(j.get("workplaceType") or ""),
                },
            }
        )
    return out, "readable", code


def fetch_smartrecruiters(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    slug = emp["slug"]
    url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings"
    resp, status, code = _polite_get(client, url, params={"limit": 50})
    if resp is None:
        return [], status, code
    payload = _safe_json(resp)
    if not isinstance(payload, dict):
        return [], "error", code
    items = payload.get("content") or []
    out: list[dict[str, Any]] = []
    for item in items:
        title = str(item.get("name") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        pid = str(item.get("id") or "")
        detail_url = f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{pid}"
        d_resp, _, _ = _polite_get(client, detail_url)
        clean_text = ""
        apply_url = f"https://jobs.smartrecruiters.com/{slug}/{pid}"
        if d_resp is not None:
            dj = _safe_json(d_resp)
            if isinstance(dj, dict):
                apply_url = str(dj.get("applyUrl") or apply_url)
                secs = ((dj.get("jobAd") or {}).get("sections") or {})
                clean_text = "\n".join(
                    html_to_clean_text(str((secs.get(k) or {}).get("text") or ""))
                    for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")
                ).strip()
        loc_obj = item.get("location") or {}
        loc_raw = ", ".join(p for p in [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")] if p)
        if loc_obj.get("remote"):
            loc_raw = f"Remote - {loc_raw}" if loc_raw else "Remote"
        posted_at = _parse_iso_or_rfc2822(item.get("releasedDate"))
        out.append(
            {
                "posting_id": _make_id(f"sr:{slug}:{pid}"),
                "source_key": f"smartrecruiters:{slug}:{pid}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc_raw,
                "url": f"https://jobs.smartrecruiters.com/{slug}/{pid}",
                "apply_url": apply_url,
                "source_type": "smartrecruiters",
                "is_lead_only": False,
                "posted_at": posted_at,
                "posted_at_source": "smartrecruiters.releasedDate" if posted_at else "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": str((item.get("department") or {}).get("label") or ""),
                    "remoteType": "Remote" if loc_obj.get("remote") else "",
                },
            }
        )
    return out, "readable", code


def fetch_pinpoint(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    slug = emp["slug"]
    url = f"https://{slug}.pinpointhq.com/postings.json"
    resp, status, code = _polite_get(client, url)
    if resp is None:
        return [], status, code
    payload = _safe_json(resp)
    if not isinstance(payload, dict):
        return [], "error", code
    jobs = payload.get("data") or []
    out: list[dict[str, Any]] = []
    for j in jobs:
        title = str(j.get("title") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        loc = str((j.get("location") or {}).get("name") or j.get("workplace_type") or "")
        clean_text = "\n".join(
            html_to_clean_text(str(j.get(k) or ""))
            for k in ("description", "key_responsibilities", "skills_knowledge_expertise", "benefits")
        ).strip()
        job_url = str(j.get("url") or "")
        out.append(
            {
                "posting_id": _make_id(f"pinpoint:{slug}:{j.get('id')}"),
                "source_key": f"pinpoint:{slug}:{j.get('id')}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc,
                "url": job_url,
                "apply_url": job_url,
                "source_type": "pinpoint",
                "is_lead_only": False,
                "posted_at": None,
                "posted_at_source": "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "employmentType": str(j.get("employment_type_text") or ""),
                    "remoteType": str(j.get("workplace_type_text") or j.get("workplace_type") or ""),
                },
            }
        )
    return out, "readable", code


def fetch_workable(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    slug = emp["slug"]
    url = f"https://apply.workable.com/api/v3/accounts/{slug}/jobs"
    try:
        resp = client.post(url, json={"query": "", "department": [], "location": []})
        if resp.status_code in {403, 429}:
            return [], "blocked", resp.status_code
        if resp.status_code >= 400:
            return [], "error", resp.status_code
    except httpx.HTTPError:
        return [], "error", None
    payload = _safe_json(resp)
    if not isinstance(payload, dict):
        return [], "error", resp.status_code
    results = payload.get("results") or []
    out: list[dict[str, Any]] = []
    for j in results[:40]:
        title = str(j.get("title") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        shortcode = str(j.get("shortcode") or "")
        job_url = f"https://apply.workable.com/{slug}/j/{shortcode}/"
        posted_at = _parse_iso_or_rfc2822(j.get("published"))
        loc_obj = j.get("location") or {}
        loc_raw = ", ".join(p for p in [loc_obj.get("city"), loc_obj.get("region"), loc_obj.get("country")] if p)
        remote_type = "Remote" if j.get("remote") else str(j.get("workplace") or "")
        # Fetch full detail politely
        d_resp, _, _ = _polite_get(client, f"https://apply.workable.com/api/v2/accounts/{slug}/jobs/{shortcode}")
        clean_text = ""
        if d_resp is not None:
            dj = _safe_json(d_resp)
            if isinstance(dj, dict):
                clean_text = "\n".join(
                    html_to_clean_text(str(dj.get(k) or "")) for k in ("description", "requirements", "benefits")
                ).strip()
        out.append(
            {
                "posting_id": _make_id(f"workable:{slug}:{shortcode}"),
                "source_key": f"workable:{slug}:{shortcode}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc_raw,
                "url": job_url,
                "apply_url": job_url,
                "source_type": "workable",
                "is_lead_only": False,
                "posted_at": posted_at,
                "posted_at_source": "workable.published" if posted_at else "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": ", ".join(j.get("department") or []),
                    "employmentType": str(j.get("type") or ""),
                    "remoteType": remote_type,
                },
            }
        )
    return out, "readable", resp.status_code


def fetch_bamboohr(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Polite BambooHR public careers JSON API."""
    slug = emp["slug"]
    url = f"https://{slug}.bamboohr.com/careers/list"
    resp, status, code = _polite_get(client, url, headers={"Accept": "application/json"})
    if resp is None:
        return [], status, code
    payload = _safe_json(resp)
    if not isinstance(payload, dict):
        return [], "error", code
    items = payload.get("result") or []
    out: list[dict[str, Any]] = []
    for j in items[:40]:
        title = str(j.get("jobOpeningName") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        jid = str(j.get("id") or "")
        detail_url = f"https://{slug}.bamboohr.com/careers/{jid}/detail"
        d_resp, _, _ = _polite_get(client, detail_url, headers={"Accept": "application/json"})
        clean_text = ""
        if d_resp is not None:
            d_payload = _safe_json(d_resp)
            dj = (d_payload.get("result", {}) if isinstance(d_payload, dict) else {}).get("jobOpening") or {}
            clean_text = html_to_clean_text(str(dj.get("description") or ""))
        loc_obj = j.get("location") or {}
        loc_raw = ", ".join(p for p in [loc_obj.get("city"), loc_obj.get("state")] if p)
        if j.get("isRemote"):
            loc_raw = f"Remote - {loc_raw}" if loc_raw else "Remote - US"
        job_url = f"https://{slug}.bamboohr.com/careers/{jid}"
        out.append(
            {
                "posting_id": _make_id(f"bamboohr:{slug}:{jid}"),
                "source_key": f"bamboohr:{slug}:{jid}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc_raw,
                "url": job_url,
                "apply_url": job_url,
                "source_type": "bamboohr",
                "is_lead_only": False,
                "posted_at": None,
                "posted_at_source": "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": str(j.get("departmentLabel") or ""),
                    "employmentType": str(j.get("employmentStatusLabel") or ""),
                    "remoteType": "Remote" if j.get("isRemote") else "",
                },
            }
        )
    return out, "readable", code


def fetch_breezy(
    client: httpx.Client, emp: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Polite BreezyHR public careers JSON API."""
    slug = emp["slug"]
    url = f"https://{slug}.breezy.hr/json"
    resp, status, code = _polite_get(client, url, headers={"Accept": "application/json"})
    if resp is None:
        return [], status, code
    parsed = _safe_json(resp)
    if parsed is None:
        return [], "error", code
    items = parsed if isinstance(parsed, list) else []
    out: list[dict[str, Any]] = []
    for j in items[:40]:
        title = str(j.get("name") or "").strip()
        if not title or not passes_positive_intake_filter(title, emp["segment"]):
            continue
        loc_obj = j.get("location") or {}
        loc_raw = str(loc_obj.get("name") or "")
        if loc_obj.get("is_remote"):
            loc_raw = f"Remote - {loc_raw}" if loc_raw else "Remote - US"
        job_url = str(j.get("url") or "")
        # Fetch full posting page cleanly
        clean_text = ""
        if job_url:
            p_resp, _, _ = _polite_get(client, job_url)
            if p_resp is not None:
                clean_text = html_to_clean_text(p_resp.text)
        out.append(
            {
                "posting_id": _make_id(f"breezy:{slug}:{j.get('id')}"),
                "source_key": f"breezy:{slug}:{j.get('id')}",
                "raw_employer_name": emp["name"],
                "title": title,
                "location_raw": loc_raw,
                "url": job_url,
                "apply_url": job_url,
                "source_type": "breezy",
                "is_lead_only": False,
                "posted_at": _parse_iso_or_rfc2822(j.get("published_date")),
                "posted_at_source": "breezy.published_date" if j.get("published_date") else "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "department": str(j.get("department") or ""),
                    "employmentType": str((j.get("type") or {}).get("name") or ""),
                    "remoteType": "Remote" if loc_obj.get("is_remote") else "",
                },
            }
        )
    return out, "readable", code


def fetch_workday_cxs(
    client: httpx.Client,
    emp: dict[str, Any],
    search_text: str = "",
    limit: int = 20,
    max_details: int = 8,
    search_queries: tuple[str, ...] | None = None,
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Polite Workday CXS JSON reader: limit <= 20, concurrency=1, jittered pacing, fail-closed on 403/429."""
    host = emp.get("workday_host") or ""
    tenant = emp.get("workday_tenant") or ""
    site = emp.get("workday_site") or ""
    if not (host and tenant and site):
        return [], "error", None

    safe_limit = min(20, max(1, int(limit)))
    list_url = f"https://{host}/wday/cxs/{tenant}/{site}/jobs"
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Referer": f"https://{host}/en-US/{site}",
    }
    queries = search_queries if search_queries is not None else (search_text,)
    candidate_items: list[dict[str, Any]] = []
    seen_paths: set[str] = set()
    last_code: int | None = None
    any_readable = False

    for q in queries:
        try:
            resp = client.post(
                list_url,
                headers=headers,
                json={"appliedFacets": {}, "limit": safe_limit, "offset": 0, "searchText": q},
            )
            last_code = resp.status_code
            if resp.status_code in {403, 429}:
                return [], "blocked", resp.status_code
            if resp.status_code >= 400:
                continue
        except httpx.HTTPError:
            continue
        data = _safe_json(resp)
        if not isinstance(data, dict):
            continue
        any_readable = True
        for item in data.get("jobPostings") or []:
            ext_path = str(item.get("externalPath") or "").strip()
            title = str(item.get("title") or "").strip()
            if not title or not ext_path or ext_path in seen_paths:
                continue
            if not passes_positive_intake_filter(title, emp["segment"]):
                continue
            seen_paths.add(ext_path)
            candidate_items.append(item)

    if not any_readable:
        return [], "error", last_code

    out: list[dict[str, Any]] = []
    details_fetched = 0

    for item in candidate_items:
        if details_fetched >= max_details:
            break
        title = str(item.get("title") or "").strip()
        ext_path = str(item.get("externalPath") or "").strip()

        # Polite jitter between per-tenant detail requests (concurrency = 1)
        time.sleep(random.uniform(0.15, 0.30))
        detail_url = f"https://{host}/wday/cxs/{tenant}/{site}{ext_path}"
        d_resp, d_status, d_code = _polite_get(client, detail_url, headers={"Accept": "application/json"})
        details_fetched += 1
        if d_status == "blocked":
            return out, "blocked", d_code
        if d_resp is None:
            continue

        d_payload = _safe_json(d_resp)
        dj = (d_payload if isinstance(d_payload, dict) else {}).get("jobPostingInfo") or {}
        req_id = str(dj.get("jobReqId") or item.get("bulletFields", [""])[0] or _make_id(ext_path))
        remote_type = str(dj.get("remoteType") or "")
        desc_html = str(dj.get("jobDescription") or "")
        clean_text = html_to_clean_text(desc_html)
        if remote_type:
            clean_text = f"Remote Type - {remote_type}\n{clean_text}"
        posted_at = _parse_iso_or_rfc2822(dj.get("startDate"))
        job_url = f"https://{host}/en-US/{site}{ext_path}"
        out.append(
            {
                "posting_id": _make_id(f"wd:{tenant}:{req_id}"),
                "source_key": f"workday:{tenant}:{req_id}",
                "raw_employer_name": emp["name"].replace(" (Workday Negative/Sub-unit Canary)", ""),
                "title": title,
                "location_raw": str(dj.get("location") or item.get("locationsText") or ""),
                "url": job_url,
                "apply_url": str(dj.get("externalUrl") or job_url),
                "source_type": "workday",
                "is_lead_only": False,
                "posted_at": posted_at,
                "posted_at_source": "workday.startDate" if posted_at else "unknown",
                "updated_at": None,
                "clean_text": clean_text,
                "structured_meta": {
                    "reqId": req_id,
                    "remoteType": remote_type,
                    "employmentType": str(dj.get("timeType") or ""),
                },
            }
        )
    return out, "readable", last_code


def fetch_rss_feed(
    client: httpx.Client, feed: dict[str, Any]
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Fetch public RSS/Atom education job feeds as aggregator leads."""
    resp, status, code = _polite_get(client, feed["url"])
    if resp is None:
        return [], status, code
    out: list[dict[str, Any]] = []
    try:
        root = ET.fromstring(resp.text)
    except ET.ParseError:
        return [], "error", code

    for item in root.findall(".//item")[:40]:
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        desc = html_to_clean_text(item.findtext("description") or "")
        pub_date = _parse_iso_or_rfc2822(item.findtext("pubDate"))
        if not title or not link:
            continue
        if not passes_positive_intake_filter(title, feed["segment"]):
            continue
        # Try to split "Title - Employer" if present
        employer = ""
        if " - " in title:
            parts = title.rsplit(" - ", 1)
            if len(parts[1]) >= 3:
                title, employer = parts[0].strip(), parts[1].strip()
        out.append(
            {
                "posting_id": _make_id(f"rss:{link}"),
                "source_key": f"rss:{link}",
                "raw_employer_name": employer,
                "title": title,
                "location_raw": "",
                "url": link,
                "apply_url": link,
                "source_type": "rss",
                "is_lead_only": True,
                "posted_at": pub_date,
                "posted_at_source": "rss.pubDate" if pub_date else "unknown",
                "updated_at": None,
                "clean_text": desc,
                "structured_meta": {"feed_name": feed["name"]},
            }
        )
    return out, "readable", code


def fetch_jobicy(client: httpx.Client) -> tuple[list[dict[str, Any]], str, int | None]:
    """Polite free public Jobicy USA remote JSON API (zero API key required)."""
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    tags = (
        "education",
        "project-management",
        "hr",
        "training",
        "learning",
        "operations",
        "nonprofit",
        "management",
        "support",
        "program",
    )
    last_code: int | None = None
    for tag in tags:
        url = f"https://jobicy.com/api/v2/remote-jobs?count=50&geo=usa&tag={tag}"
        resp, st, code = _polite_get(client, url)
        last_code = code
        if st == "blocked":
            return out, "blocked", code
        if resp is None:
            continue
        jc_payload = _safe_json(resp)
        for j in (jc_payload if isinstance(jc_payload, dict) else {}).get("jobs") or []:
            jid = str(j.get("id") or j.get("url") or "")
            if not jid or jid in seen_ids:
                continue
            seen_ids.add(jid)
            title = html_to_clean_text(str(j.get("jobTitle") or "")).strip()
            employer = html_to_clean_text(str(j.get("companyName") or "")).strip()
            if not title or not passes_positive_intake_filter(title, "edtech_curriculum_assessment"):
                continue
            desc = html_to_clean_text(str(j.get("jobDescription") or j.get("jobExcerpt") or ""))
            sal_min = j.get("salaryMin") or j.get("annualSalaryMin")
            sal_max = j.get("salaryMax") or j.get("annualSalaryMax")
            if sal_min and sal_max:
                desc = f"{desc}\nSalary Range: ${sal_min} - ${sal_max}/year"
            loc = str(j.get("jobGeo") or "Remote - USA")
            if "remote" not in loc.lower():
                loc = f"Remote - {loc}"
            j_url = str(j.get("url") or "")
            out.append(
                {
                    "posting_id": _make_id(f"jobicy:{jid}"),
                    "source_key": f"jobicy:{jid}",
                    "raw_employer_name": employer,
                    "title": title,
                    "location_raw": loc,
                    "url": j_url,
                    "apply_url": j_url,
                    "source_type": "jobicy",
                    "is_lead_only": False,
                    "posted_at": _parse_iso_or_rfc2822(j.get("pubDate")),
                    "posted_at_source": "jobicy.pubDate",
                    "updated_at": None,
                    "clean_text": desc,
                    "structured_meta": {
                        "remoteType": "Remote",
                        "employmentType": ", ".join(j.get("jobType") or []) if isinstance(j.get("jobType"), list) else str(j.get("jobType") or ""),
                    },
                }
            )
    return out, "readable", last_code


def fetch_remotive(client: httpx.Client) -> tuple[list[dict[str, Any]], str, int | None]:
    """Polite free public Remotive remote-jobs JSON API (zero API key required)."""
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    queries = (
        {"search": "instructional"},
        {"search": "curriculum"},
        {"search": "education"},
        {"search": "learning"},
        {"search": "implementation manager"},
        {"search": "program manager"},
        {"search": "project manager"},
        {"search": "people partner"},
        {"search": "partner success"},
        {"search": "product manager education"},
    )
    last_code: int | None = None
    for q in queries:
        resp, st, code = _polite_get(client, "https://remotive.com/api/remote-jobs", params=q)
        last_code = code
        if st == "blocked":
            return out, "blocked", code
        if resp is None:
            continue
        jc_payload = _safe_json(resp)
        for j in (jc_payload if isinstance(jc_payload, dict) else {}).get("jobs") or []:
            jid = str(j.get("id") or j.get("url") or "")
            if not jid or jid in seen_ids:
                continue
            seen_ids.add(jid)
            title = html_to_clean_text(str(j.get("title") or "")).strip()
            employer = html_to_clean_text(str(j.get("company_name") or "")).strip()
            if not title or not passes_positive_intake_filter(title, "edtech_curriculum_assessment"):
                continue
            loc = str(j.get("candidate_required_location") or "Remote - USA").strip()
            if loc and not re.search(r"\b(?:usa|u\.s\.|united\s+states|worldwide|americas|north\s+america|anywhere)\b", loc, re.I):
                continue
            if "remote" not in loc.lower():
                loc = f"Remote - {loc}"
            desc = html_to_clean_text(str(j.get("description") or ""))
            sal = str(j.get("salary") or "").strip()
            if sal:
                desc = f"{desc}\nSalary Range: {sal}"
            j_url = str(j.get("url") or "")
            out.append(
                {
                    "posting_id": _make_id(f"remotive:{jid}"),
                    "source_key": f"remotive:{jid}",
                    "raw_employer_name": employer,
                    "title": title,
                    "location_raw": loc,
                    "url": j_url,
                    "apply_url": j_url,
                    "source_type": "remotive",
                    "is_lead_only": False,
                    "posted_at": _parse_iso_or_rfc2822(j.get("publication_date")),
                    "posted_at_source": "remotive.publication_date",
                    "updated_at": None,
                    "clean_text": desc,
                    "structured_meta": {
                        "remoteType": "Remote",
                        "employmentType": str(j.get("job_type") or ""),
                        "department": str(j.get("category") or ""),
                    },
                }
            )
    return out, "readable", last_code


def fetch_himalayas(
    client: httpx.Client, max_pages: int = 6
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Polite free public Himalayas remote-jobs cursor JSON API (skips expired & non-US-only)."""
    out: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    cursor: str | None = None
    last_code: int | None = None
    now_ts = time.time()

    for _ in range(max_pages):
        params: dict[str, Any] = {"limit": 50}
        if cursor:
            params["cursor"] = cursor
        resp, st, code = _polite_get(client, "https://himalayas.app/jobs/api", params=params)
        last_code = code
        if st == "blocked":
            return out, "blocked", code
        if resp is None:
            break
        payload = _safe_json(resp)
        if not isinstance(payload, dict):
            break
        jobs = payload.get("jobs") or []
        if not jobs:
            break
        for j in jobs:
            exp = j.get("expiryDate")
            if isinstance(exp, (int, float)) and exp > 0 and exp < now_ts:
                continue
            guid = str(j.get("guid") or j.get("applicationLink") or "")
            if not guid or guid in seen_ids:
                continue
            seen_ids.add(guid)
            title = html_to_clean_text(str(j.get("title") or "")).strip()
            employer = html_to_clean_text(str(j.get("companyName") or "")).strip()
            if not title or not passes_positive_intake_filter(title, "edtech_curriculum_assessment"):
                continue
            loc_list = j.get("locationRestrictions") or []
            if isinstance(loc_list, list) and loc_list:
                loc_joined = ", ".join(str(x) for x in loc_list)
                if not re.search(r"\b(?:united\s+states|\bus\b|\busa\b|north\s+america|worldwide|remote)\b", loc_joined, re.I):
                    continue
                loc = f"Remote - {loc_joined}"
            else:
                loc = "Remote - Worldwide"
            desc = html_to_clean_text(str(j.get("description") or j.get("excerpt") or ""))
            s_min, s_max = j.get("minSalary"), j.get("maxSalary")
            curr = str(j.get("currency") or "USD").upper()
            if curr == "USD" and s_min and s_max:
                period = str(j.get("salaryPeriod") or "year")
                desc = f"{desc}\nSalary Range: ${s_min} - ${s_max}/{period}"
            pub = j.get("pubDate")
            posted_at = (
                datetime.fromtimestamp(float(pub), tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
                if isinstance(pub, (int, float)) and pub > 0
                else None
            )
            app_url = str(j.get("applicationLink") or guid)
            out.append(
                {
                    "posting_id": _make_id(f"himalayas:{guid}"),
                    "source_key": f"himalayas:{guid}",
                    "raw_employer_name": employer,
                    "title": title,
                    "location_raw": loc,
                    "url": app_url,
                    "apply_url": app_url,
                    "source_type": "himalayas",
                    "is_lead_only": False,
                    "posted_at": posted_at,
                    "posted_at_source": "himalayas.pubDate" if posted_at else "unknown",
                    "updated_at": None,
                    "clean_text": desc,
                    "structured_meta": {
                        "remoteType": "Remote",
                        "employmentType": str(j.get("employmentType") or ""),
                    },
                }
            )
        cursor = payload.get("nextCursor")
        if not cursor:
            break
    return out, "readable", last_code


_CLOSED_POSTING_RX = re.compile(
    r"(?:this\s+job\s+is\s+no\s+longer\s+available|"
    r"no\s+longer\s+accepting\s+applications|"
    r"this\s+position\s+has\s+been\s+filled|"
    r"position\s+is\s+(?:now\s+)?closed|"
    r"job\s+posting\s+(?:has\s+)?expired|"
    r"the\s+job\s+you\s+are\s+looking\s+for\s+(?:is\s+no\s+longer\s+open|does\s+not\s+exist)|"
    r"sorry,\s*this\s+job\s+(?:has\s+closed|is\s+closed))",
    re.I,
)


def verify_active_urls(
    conn: sqlite3.Connection,
    client: httpx.Client,
    max_checks: int = 60,
) -> dict[str, int]:
    """Politely verify live HTTP liveness of Apply Now postings and close 404/410/filled jobs."""
    rows = conn.execute(
        """
        SELECT p.posting_id, p.url, p.source_type
        FROM postings p
        JOIN evaluations e ON e.posting_id = p.posting_id
        WHERE p.status = 'active' AND e.bucket = 'apply_now'
        ORDER BY e.ev_score DESC
        LIMIT ?
        """,
        (max_checks,),
    ).fetchall()
    stats = {"checked": 0, "alive": 0, "closed": 0, "blocked_or_skipped": 0}
    for r in rows:
        url = str(r["url"] or "").strip()
        if not url.startswith("http"):
            continue
        stats["checked"] += 1
        try:
            resp = client.get(url, follow_redirects=True, timeout=10.0)
        except httpx.HTTPError:
            stats["blocked_or_skipped"] += 1
            continue
        if resp.status_code in {404, 410}:
            conn.execute(
                "UPDATE postings SET status = 'closed', updated_at = ? WHERE posting_id = ?",
                (utc_now_iso(), r["posting_id"]),
            )
            stats["closed"] += 1
        elif resp.status_code in {403, 429}:
            # Fail safe: never close a job purely due to anti-bot 403/429
            stats["blocked_or_skipped"] += 1
        elif resp.status_code < 400:
            body_sample = resp.text[:16000]
            if _CLOSED_POSTING_RX.search(body_sample):
                conn.execute(
                    "UPDATE postings SET status = 'closed', updated_at = ? WHERE posting_id = ?",
                    (utc_now_iso(), r["posting_id"]),
                )
                stats["closed"] += 1
            else:
                stats["alive"] += 1
        else:
            stats["blocked_or_skipped"] += 1
    conn.commit()
    return stats


def fetch_usajobs(
    client: httpx.Client, settings: Settings, days_posted: int = 7
) -> tuple[list[dict[str, Any]], str, int | None]:
    """USAJOBS API with native DatePosted window (runs only if free API key configured in local .env)."""
    if not (settings.usajobs_api_key and settings.usajobs_email):
        return [], "skipped_no_key", None
    headers = {
        "User-Agent": settings.usajobs_email,
        "Authorization-Key": settings.usajobs_api_key,
    }
    params = {
        "Keyword": "instructional designer OR program coordinator OR education specialist",
        "DatePosted": str(days_posted),
        "RemoteIndicator": "True",
        "ResultsPerPage": 25,
    }
    resp, status, code = _polite_get(
        client, "https://data.usajobs.gov/api/search", headers=headers, params=params
    )
    if resp is None:
        return [], status, code
    u_payload = _safe_json(resp)
    if not isinstance(u_payload, dict):
        return [], "error", code
    items = ((u_payload.get("SearchResult") or {}).get("SearchResultItems") or [])
    out: list[dict[str, Any]] = []
    for item in items:
        d = item.get("MatchedObjectDescriptor") or {}
        title = str(d.get("PositionTitle") or "").strip()
        org = str(d.get("OrganizationName") or "")
        url = str(d.get("PositionURI") or "")
        rem = (d.get("PositionRemuneration") or [{}])[0]
        pay_line = ""
        if rem.get("MinimumRange") and rem.get("MaximumRange"):
            pay_line = f"Salary Range: ${rem['MinimumRange']} - ${rem['MaximumRange']} {rem.get('Description', '')}"
        summary = ((d.get("UserArea") or {}).get("Details") or {}).get("JobSummary") or ""
        out.append(
            {
                "posting_id": _make_id(f"usajobs:{item.get('MatchedObjectId')}"),
                "source_key": f"usajobs:{item.get('MatchedObjectId')}",
                "raw_employer_name": org,
                "title": title,
                "location_raw": str(d.get("PositionLocationDisplay") or "Remote - US"),
                "url": url,
                "apply_url": url,
                "source_type": "usajobs",
                "is_lead_only": False,
                "posted_at": _parse_iso_or_rfc2822(d.get("PublicationStartDate")),
                "posted_at_source": "usajobs.PublicationStartDate",
                "updated_at": None,
                "clean_text": f"{summary}\n{pay_line}".strip(),
                "structured_meta": {"remoteType": "Remote"},
            }
        )
    return out, "readable", code


def fetch_jooble(
    client: httpx.Client, settings: Settings
) -> tuple[list[dict[str, Any]], str, int | None]:
    """Jooble free API with tight multi-track queries (runs only if JOOBLE_API_KEY configured)."""
    if not settings.jooble_api_key:
        return [], "skipped_no_key", None
    url = f"https://jooble.org/api/{settings.jooble_api_key}"
    out: list[dict[str, Any]] = []
    queries = (
        "Instructional Designer Higher Education Remote",
        "Curriculum Implementation Manager EdTech Remote",
        "Professional Learning Operations Lead EdTech Remote",
        "Program Manager Higher Education Student Programs Remote",
        "EdTech Product Manager Learning Outcomes Remote",
        "District Partnership Partner Success EdTech Remote",
    )
    for q in queries:
        try:
            resp = client.post(url, json={"keywords": q, "location": "Remote", "page": "1"})
            if resp.status_code in {403, 429}:
                return out, "blocked", resp.status_code
            if resp.status_code >= 400:
                continue
        except httpx.HTTPError:
            continue
        jc_payload = _safe_json(resp)
        for j in (jc_payload if isinstance(jc_payload, dict) else {}).get("jobs") or []:
            title = str(j.get("title") or "").strip()
            link = str(j.get("link") or "").strip()
            if not title or not link:
                continue
            out.append(
                {
                    "posting_id": _make_id(f"jooble:{link}"),
                    "source_key": f"jooble:{link}",
                    "raw_employer_name": str(j.get("company") or ""),
                    "title": title,
                    "location_raw": str(j.get("location") or ""),
                    "url": link,
                    "apply_url": link,
                    "source_type": "jooble",
                    "is_lead_only": True,
                    "posted_at": _parse_iso_or_rfc2822(j.get("updated")),
                    "posted_at_source": "jooble.updated",
                    "updated_at": None,
                    "clean_text": html_to_clean_text(str(j.get("snippet") or "")),
                    "structured_meta": {"query": q},
                }
            )
    return out, "readable", 200


# ---------------------------------------------------------------------------
# Bounded Primary-Source Lead Resolution (Max 2-3 Attempts)
# ---------------------------------------------------------------------------

def resolve_unverified_leads(
    conn: sqlite3.Connection,
    client: httpx.Client,
    max_leads: int = 10,
    max_attempts_per_lead: int = 2,
) -> dict[str, int]:
    """Actively resolve unverified/lead-only postings from their primary URL (capped at 2-3 attempts)."""
    rows = conn.execute(
        """
        SELECT p.posting_id, p.url, p.raw_employer_name, p.title, p.clean_text,
               (SELECT COUNT(*) FROM resolution_attempts ra WHERE ra.posting_id = p.posting_id) AS attempts
        FROM postings p
        JOIN evaluations e ON e.posting_id = p.posting_id
        WHERE p.status = 'active' AND (e.bucket = 'unverified' OR p.is_lead_only = 1)
        ORDER BY p.posted_at DESC, p.discovered_at DESC
        LIMIT ?
        """,
        (max_leads * 2,),
    ).fetchall()

    stats = {"attempted": 0, "resolved": 0, "parked": 0, "blocked": 0}
    for row in rows:
        if stats["attempted"] >= max_leads:
            break
        pid = str(row["posting_id"])
        attempts = int(row["attempts"])
        if attempts >= max_attempts_per_lead:
            conn.execute(
                """
                INSERT INTO resolution_attempts (posting_id, attempted_at, method, outcome, details)
                VALUES (?, ?, 'attempt_cap', 'parked', 'Reached bounded attempt ceiling; ask at first contact')
                """,
                (pid, utc_now_iso()),
            )
            stats["parked"] += 1
            continue

        stats["attempted"] += 1
        resp, status, code = _polite_get(client, str(row["url"]))
        if status == "blocked":
            conn.execute(
                """
                INSERT INTO resolution_attempts (posting_id, attempted_at, method, outcome, details)
                VALUES (?, ?, 'primary_http', 'blocked', ?)
                """,
                (pid, utc_now_iso(), f"HTTP {code} blocked; fail closed"),
            )
            stats["blocked"] += 1
            continue
        if resp is None:
            conn.execute(
                """
                INSERT INTO resolution_attempts (posting_id, attempted_at, method, outcome, details)
                VALUES (?, ?, 'primary_http', 'unchanged', ?)
                """,
                (pid, utc_now_iso(), f"HTTP {code or 'error'}"),
            )
            continue

        clean = html_to_clean_text(resp.text)
        if len(clean) > len(str(row["clean_text"] or "")) + 100:
            conn.execute(
                "UPDATE postings SET clean_text = ?, is_lead_only = 0, updated_at = ? WHERE posting_id = ?",
                (clean[:24000], utc_now_iso(), pid),
            )
            conn.execute(
                """
                INSERT INTO resolution_attempts (posting_id, attempted_at, method, outcome, details)
                VALUES (?, ?, 'primary_http', 'promoted', ?)
                """,
                (pid, utc_now_iso(), f"Expanded text to {len(clean)} chars"),
            )
            stats["resolved"] += 1
        else:
            conn.execute(
                """
                INSERT INTO resolution_attempts (posting_id, attempted_at, method, outcome, details)
                VALUES (?, ?, 'primary_http', 'unchanged', 'No additional text recovered')
                """,
                (pid, utc_now_iso()),
            )
    conn.commit()
    return stats


# ---------------------------------------------------------------------------
# Guaranteed 4-Stage Budgeted Autonomous Session Runner
# ---------------------------------------------------------------------------

def evaluate_all_postings(
    conn: sqlite3.Connection,
    policy: dict[str, Any] | None = None,
    reextract: bool = False,
) -> dict[str, Any]:
    """Extract (if needed) and evaluate all active postings through policy + EV ranker in seconds."""
    pol = policy or load_policy()
    base_rates = get_base_rates(conn)
    taste = get_taste_affinities(conn)
    t0 = time.perf_counter()

    rows = conn.execute(
        """
        SELECT p.posting_id, p.raw_employer_name, p.title, p.location_raw, p.posted_at,
               p.clean_text, p.structured_meta_json, e.segment,
               f.facts_json
        FROM postings p
        LEFT JOIN employers e ON e.employer_id = p.employer_id
        LEFT JOIN posting_facts f ON f.posting_id = p.posting_id
        WHERE p.status = 'active'
        """
    ).fetchall()

    counts = {"apply_now": 0, "stretch": 0, "unverified": 0, "excluded": 0}
    for row in rows:
        pid = str(row["posting_id"])
        if reextract or not row["facts_json"]:
            facts = extract_facts_deterministic(
                {
                    "raw_employer_name": row["raw_employer_name"],
                    "title": row["title"],
                    "location_raw": row["location_raw"],
                    "posted_at": row["posted_at"],
                    "clean_text": row["clean_text"],
                    "structured_meta": row["structured_meta_json"],
                },
                segment_hint=str(row["segment"] or ""),
            )
            save_posting_facts(
                conn,
                posting_id=pid,
                extractor_name="deterministic_baseline",
                extractor_version=EXTRACTOR_VERSION,
                facts=facts.to_dict(),
                evidence_quotes=facts.evidence_quotes,
                rejected_quotes=facts.rejected_quotes,
            )
        else:
            facts = PostingFacts.from_dict(json.loads(row["facts_json"]))

        dec = evaluate_and_rank_posting(pid, facts, pol, base_rates=base_rates, taste_affinities=taste)
        save_evaluation(conn, dec.to_storage_dict())
        counts[dec.bucket] = counts.get(dec.bucket, 0) + 1

    conn.commit()
    elapsed = round(time.perf_counter() - t0, 3)
    return {
        "evaluated": len(rows),
        "elapsed_seconds": elapsed,
        "buckets": counts,
        "policy_version": pol.get("policy_version", "2.0.0"),
    }


def run_collection_session(
    conn: sqlite3.Connection,
    settings: Settings,
    max_employers: int = 350,
    include_feeds: bool = True,
    include_workday: bool = True,
    budget_seconds: int = 480,
) -> dict[str, Any]:
    """Run a bounded 4-stage polite research session with single-instance DB lock."""
    owner_tag = f"session_{int(time.time())}"
    if not acquire_session_lock(conn, owner_tag):
        return {"status": "skipped_locked", "reason": "Another research session holds the heartbeat lock."}

    started_at = utc_now_iso()
    cur = conn.execute(
        "INSERT INTO run_logs (started_at, status, budget_seconds) VALUES (?, 'running', ?)",
        (started_at, budget_seconds),
    )
    run_id = int(cur.lastrowid)
    conn.commit()

    t_start = time.perf_counter()
    discovery_budget = budget_seconds * 0.78
    errors: list[str] = []
    discovered = 0
    removed_closed = 0
    employers_checked = 0

    try:
        universe = load_universe(settings.universe_path)
        seed_universe(conn, universe)

        employers = list(universe.get("employers", []))
        if not include_workday:
            employers = [e for e in employers if e.get("ats") != "workday"]
        employers = employers[:max_employers]

        headers = {"User-Agent": settings.user_agent, "Accept": "application/json, text/html, */*"}
        with httpx.Client(headers=headers, timeout=15.0) as client:
            # Stage 1a: Free public remote APIs & optional feeds (fast, always runs)
            if include_feeds:
                for feed in universe.get("feeds", []):
                    try:
                        f_jobs, f_st, _ = fetch_rss_feed(client, feed)
                    except Exception as exc:
                        errors.append(f"feed {feed.get('name', 'rss')}: {type(exc).__name__}")
                        continue
                    if f_st == "readable":
                        for j in f_jobs:
                            upsert_posting(conn, j)
                            discovered += 1
                for feed_name, feed_fn in (
                    ("jobicy", lambda: fetch_jobicy(client)),
                    ("remotive", lambda: fetch_remotive(client)),
                    ("himalayas", lambda: fetch_himalayas(client, max_pages=6)),
                    ("usajobs", lambda: fetch_usajobs(client, settings)),
                    ("jooble", lambda: fetch_jooble(client, settings)),
                ):
                    try:
                        f_jobs, _, _ = feed_fn()
                    except Exception as exc:
                        errors.append(f"feed {feed_name}: {type(exc).__name__}")
                        continue
                    for j in f_jobs:
                        upsert_posting(conn, j)
                        discovered += 1
                conn.commit()

            # Stage 1b: Fresh Discovery across direct ATS + Workday boards (bounded by discovery_budget)
            cutoff_24h = (datetime.now(UTC) - timedelta(hours=24)).strftime("%Y-%m-%dT%H:%M:%SZ")
            for emp in employers:
                if (time.perf_counter() - t_start) > discovery_budget:
                    break
                emp_id = _make_id(f"{emp['ats']}:{emp['slug']}")
                ats = emp["ats"]
                try:
                    if ats == "greenhouse":
                        jobs, st, code = fetch_greenhouse(client, emp)
                    elif ats == "ashby":
                        jobs, st, code = fetch_ashby(client, emp)
                    elif ats == "lever":
                        jobs, st, code = fetch_lever(client, emp)
                    elif ats == "smartrecruiters":
                        jobs, st, code = fetch_smartrecruiters(client, emp)
                    elif ats == "pinpoint":
                        jobs, st, code = fetch_pinpoint(client, emp)
                    elif ats == "workable":
                        jobs, st, code = fetch_workable(client, emp)
                    elif ats == "bamboohr":
                        jobs, st, code = fetch_bamboohr(client, emp)
                    elif ats == "breezy":
                        jobs, st, code = fetch_breezy(client, emp)
                    elif ats == "workday":
                        seg = emp.get("segment", "")
                        if seg in {
                            "edtech_curriculum_assessment",
                            "edtech_partnerships_solutions",
                            "civic_workforce_nonprofit",
                            "sports_governance_and_tech_academy",
                        }:
                            wd_queries = ("", "learning", "program")
                            wd_max = 10
                        elif seg == "ky_public_and_adult_ed":
                            wd_queries = ("instructional", "program", "curriculum", "coordinator")
                            wd_max = 10
                        else:
                            wd_queries = ("instructional", "remote", "curriculum")
                            wd_max = 7
                        jobs, st, code = fetch_workday_cxs(
                            client, emp, limit=20, max_details=wd_max, search_queries=wd_queries
                        )
                    else:
                        jobs, st, code = [], "error", None
                except Exception as exc:
                    jobs, st, code = [], "error", None
                    errors.append(f"{emp['name']} ({ats}): {type(exc).__name__}")

                employers_checked += 1
                fresh_24h = 0
                live_source_keys: set[str] = set()
                for j in jobs:
                    j["employer_id"] = emp_id
                    live_source_keys.add(str(j["source_key"]))
                    upsert_posting(conn, j)
                    discovered += 1
                    if j.get("posted_at") and j["posted_at"] >= cutoff_24h:
                        fresh_24h += 1

                # Reconcile removed postings ONLY when the full ATS board was cleanly readable
                if st == "readable" and ats in {
                    "greenhouse",
                    "ashby",
                    "lever",
                    "smartrecruiters",
                    "pinpoint",
                    "workable",
                    "bamboohr",
                    "breezy",
                }:
                    existing_active = conn.execute(
                        "SELECT posting_id, source_key FROM postings WHERE employer_id = ? AND status = 'active'",
                        (emp_id,),
                    ).fetchall()
                    for ex in existing_active:
                        if str(ex["source_key"]) not in live_source_keys:
                            conn.execute(
                                "UPDATE postings SET status = 'closed', updated_at = ? WHERE posting_id = ?",
                                (utc_now_iso(), ex["posting_id"]),
                            )
                            removed_closed += 1

                conn.execute(
                    """
                    UPDATE employers
                    SET status = ?, last_http_status = ?, last_error = ?, last_checked_at = ?,
                        postings_last_24h = ?, total_postings_seen = ?
                    WHERE employer_id = ?
                    """,
                    (
                        st,
                        code,
                        "" if st == "readable" else f"{st} (HTTP {code})",
                        utc_now_iso(),
                        fresh_24h,
                        len(jobs),
                        emp_id,
                    ),
                )
                conn.commit()
                if st != "readable":
                    errors.append(f"{emp['name']} ({ats}): {st} HTTP {code}")

            # Stage 2: Extract & initial evaluation so unverified leads are identified
            eval_pass1 = evaluate_all_postings(conn, policy=load_policy(settings.policy_path))

            # Stage 3: Bounded Primary-Source Lead Resolution
            res_stats = resolve_unverified_leads(client=client, conn=conn, max_leads=6)

            # Stage 3.5: Active-URL Liveness Check on Apply Now roles (auto-close 404/filled postings)
            liveness_stats = verify_active_urls(conn, client, max_checks=60)
            removed_closed += liveness_stats["closed"]

            # Stage 4: Final Policy + EV Evaluation after lead resolution & liveness check
            eval_final = (
                evaluate_all_postings(conn, policy=load_policy(settings.policy_path), reextract=True)
                if (res_stats["resolved"] > 0 or liveness_stats["closed"] > 0)
                else eval_pass1
            )

        summary = {
            "employers_checked": employers_checked,
            "discovered": discovered,
            "removed_closed": removed_closed,
            "liveness": liveness_stats,
            "resolution": res_stats,
            "evaluation": eval_final,
            "elapsed_seconds": round(time.perf_counter() - t_start, 2),
        }
        status_label = "ok" if employers_checked > 0 else "degraded"
        conn.execute(
            """
            UPDATE run_logs
            SET finished_at = ?, status = ?, discovered_count = ?, resolved_count = ?,
                evaluated_count = ?, apply_now_count = ?, errors_json = ?, summary_json = ?
            WHERE run_id = ?
            """,
            (
                utc_now_iso(),
                status_label,
                discovered,
                res_stats["resolved"],
                eval_final["evaluated"],
                eval_final["buckets"].get("apply_now", 0),
                json.dumps(errors[:50]),
                json.dumps(summary),
                run_id,
            ),
        )
        conn.commit()
        return {"run_id": run_id, "status": status_label, **summary, "errors": errors[:20]}
    finally:
        release_session_lock(conn, owner_tag)
