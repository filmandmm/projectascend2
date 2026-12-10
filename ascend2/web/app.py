"""Action-first responsive FastAPI web dashboard & Tailscale privacy guard (Owner: web).

Features:
- Tailscale-User-Login guard against ASCEND_ALLOWED_LOGINS when proxied via Tailscale Serve.
- Default Apply Now queue hiding >30d stale postings unless include_stale=true, with freshness
  filters (24h, 3d, 7d, 14d, 30d, all), 6-track filter, pay filter, search, and dedupe guard.
- 1-click Dismiss ("Not for me") immediately removes posting & records feedback.
- 1-click Application Prep Studio (ATS-safe single-column PDF/DOCX/TXT downloads + cover + email).
- 1-click Log External / Missed Application + Outcome progression + Empirical base-rate updates.
- Weekly Measurement 2-click labeling + Interactive Policy Shadow Diff sandbox.
- Live Coverage & System Health backed by sanitized status_snapshot.json.
"""

from __future__ import annotations

import contextlib
import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ascend2.config import Settings, get_settings
from ascend2.coverage import evaluate_all_postings, run_collection_session
from ascend2.extract import EXTRACTOR_VERSION, extract_facts_deterministic
from ascend2.measure import (
    build_weekly_stratified_sample,
    compute_measurement_metrics,
    policy_diff,
    record_label,
)
from ascend2.outcomes import (
    _record_posting_taste,
    compute_north_star_kpis,
    generate_full_application_package,
    log_application_outcome,
)
from ascend2.policy import load_policy
from ascend2.profile import CAREER_TRACKS
from ascend2.rank import evaluate_and_rank_posting
from ascend2.storage import (
    backup_and_verify,
    db_session,
    get_base_rates,
    get_taste_affinities,
    save_evaluation,
    save_posting_facts,
    upsert_posting,
    utc_now_iso,
)
from ascend2.visibility import build_status_snapshot, export_status_snapshot

STATIC_DIR = Path(__file__).resolve().parent / "static"


class LabelRequest(BaseModel):
    posting_id: str
    verdict: str
    reason: str = ""


class OutcomeRequest(BaseModel):
    posting_id: str
    status: str
    notes: str = ""
    rationale: str = ""
    confirmed_conditions: dict[str, bool] | None = None


class DismissRequest(BaseModel):
    posting_id: str
    reason: str = ""


class ExternalAppRequest(BaseModel):
    employer: str = Field(..., min_length=2, max_length=160)
    title: str = Field(..., min_length=2, max_length=200)
    url: str = Field(default="https://example.com/external-application", max_length=600)
    location: str = Field(default="Remote - US", max_length=160)
    status: str = Field(default="applied")
    notes: str = Field(default="")


class ShadowDiffRequest(BaseModel):
    private_remote_floor_usd: float | None = None
    ky_public_floor_usd: float | None = None
    apply_now_threshold: float | None = None
    pay_unlisted_prior: float | None = None
    ky_unlisted_prior: float | None = None


def _compute_age_days(posted_at: str | None) -> float | None:
    if not posted_at:
        return None
    try:
        dt = datetime.fromisoformat(str(posted_at).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=UTC)
        return round(max(0.0, (datetime.now(UTC) - dt).total_seconds() / 86400.0), 2)
    except ValueError:
        return None


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    app = FastAPI(title="Project ASCEND 2", version="2.0.0")
    app.state.settings = cfg

    # Tailscale Privacy Header Guard
    @app.middleware("http")
    async def tailscale_privacy_guard(request: Request, call_next):
        ts_login = request.headers.get("Tailscale-User-Login", "").strip().lower()
        allowed = cfg.allowed_tailscale_logins
        if ts_login:
            if not allowed or ts_login not in allowed:
                return JSONResponse(
                    status_code=403,
                    content={"detail": "Forbidden: Tailscale login is not in ASCEND_ALLOWED_LOGINS."},
                )
        elif allowed and request.headers.get("X-Forwarded-For"):
            # Forwarded external request lacking an authorized Tailscale login is denied
            return JSONResponse(
                status_code=403,
                content={"detail": "Forbidden: Missing authorized Tailscale-User-Login header."},
            )
        return await call_next(request)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        index_file = STATIC_DIR / "index.html"
        if not index_file.exists():
            return HTMLResponse("<h1>Project ASCEND 2</h1><p>UI assets missing.</p>")
        return HTMLResponse(index_file.read_text(encoding="utf-8"))

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            snap = build_status_snapshot(conn, cfg)
        return {
            "status": "ok",
            "version": "2.0.0",
            "rules_version": snap["rules_version"],
            "funnel": snap["funnel"],
            "fresh_apply_now_count": snap["fresh_apply_now_count"],
            "db_size_mb": snap["db_size_mb"],
        }

    @app.get("/api/tracks")
    def api_tracks() -> list[dict[str, Any]]:
        return [
            {
                "track_id": t.track_id,
                "name": t.name,
                "tier": t.tier,
                "anchors": list(t.anchors),
                "transferability_summary": t.transferability_summary,
            }
            for t in CAREER_TRACKS
        ]

    @app.get("/api/jobs")
    def api_jobs(
        bucket: str = Query(default="apply_now"),
        freshness: str = Query(default="30d"),  # 24h | 3d | 7d | 14d | 30d | all
        include_stale: bool = Query(default=False),
        track: str = Query(default="all"),
        min_pay: float = Query(default=0.0),
        q: str = Query(default=""),
        sort: str = Query(default="ev"),  # ev | fresh | pay
    ) -> dict[str, Any]:
        window_days_map = {"24h": 1.0, "3d": 3.0, "7d": 7.0, "14d": 14.0, "30d": 30.0}
        max_days = window_days_map.get(freshness)

        with db_session(cfg.db_path) as conn:
            rows = conn.execute(
                """
                SELECT p.posting_id, p.dedupe_key, p.raw_employer_name, p.title, p.location_raw,
                       p.url, p.apply_url, p.source_type, p.is_lead_only, p.posted_at,
                       p.posted_at_source, p.discovered_at,
                       e.bucket, e.hard_excluded, e.exclusion_codes_json, e.conditions_json,
                       e.ask_at_first_contact_json, e.track_id, e.freshness_tier, e.ev_score,
                       e.ev_breakdown_json,
                       f.facts_json, f.evidence_quotes_json,
                       a.status AS app_status, a.applied_at
                FROM postings p
                JOIN evaluations e ON e.posting_id = p.posting_id
                LEFT JOIN posting_facts f ON f.posting_id = p.posting_id
                LEFT JOIN applications a ON a.posting_id = p.posting_id
                WHERE p.status = 'active'
                  AND p.posting_id NOT IN (SELECT posting_id FROM dismissals)
                  AND (? = 'all' OR e.bucket = ?)
                ORDER BY e.ev_score DESC, p.posted_at DESC
                """,
                (bucket, bucket),
            ).fetchall()

            bucket_counts_rows = conn.execute(
                """
                SELECT e.bucket, COUNT(*) AS cnt
                FROM evaluations e
                JOIN postings p ON p.posting_id = e.posting_id
                WHERE p.status = 'active'
                  AND p.posting_id NOT IN (SELECT posting_id FROM dismissals)
                GROUP BY e.bucket
                """
            ).fetchall()
            bucket_counts = {str(r["bucket"]): int(r["cnt"]) for r in bucket_counts_rows}

        q_low = q.strip().lower()
        items: list[dict[str, Any]] = []
        hidden_stale_count = 0
        seen_dedupe: set[str] = set()

        for r in rows:
            dk = str(r["dedupe_key"] or "")
            if dk and not dk.startswith("::") and dk in seen_dedupe:
                continue
            if dk:
                seen_dedupe.add(dk)

            facts = json.loads(r["facts_json"] or "{}")
            quotes = json.loads(r["evidence_quotes_json"] or "{}")
            ev_breakdown = json.loads(r["ev_breakdown_json"] or "{}")
            conditions = json.loads(r["conditions_json"] or "[]")
            asks = json.loads(r["ask_at_first_contact_json"] or "[]")
            age_days = _compute_age_days(r["posted_at"])
            f_tier = str(r["freshness_tier"])

            # Hide >30d stale/old postings by default unless include_stale=true or freshness=='all'
            if not include_stale and freshness != "all" and f_tier in {"stale", "old"}:
                hidden_stale_count += 1
                continue

            # Strict freshness window: Date unknown MUST NEVER appear in 24h/3d/7d/14d filters!
            if max_days is not None:
                if max_days <= 14.0:
                    if age_days is None or age_days > max_days:
                        continue
                else:
                    # 30d default view allows active postings and date-unknown postings (honestly labeled)
                    if age_days is not None and age_days > max_days and not include_stale:
                        hidden_stale_count += 1
                        continue

            if track != "all" and str(r["track_id"]) != track:
                continue

            pay_max = facts.get("pay_max")
            pay_min = facts.get("pay_min")
            pay_period = facts.get("pay_period", "unknown")
            ann_max = (
                pay_max * 2080
                if (pay_max is not None and pay_period == "hourly")
                else pay_max * 12
                if (pay_max is not None and pay_period == "monthly")
                else pay_max
            )
            if min_pay > 0 and (ann_max is None or float(ann_max) < min_pay):
                continue

            if q_low:
                hay = f"{r['raw_employer_name']} {r['title']} {facts.get('hiring_unit', '')} {r['location_raw']} {r['track_id']}".lower()
                if q_low not in hay:
                    continue

            items.append(
                {
                    "posting_id": r["posting_id"],
                    "employer": r["raw_employer_name"] or "Unverified Employer",
                    "hiring_unit": facts.get("hiring_unit") or "",
                    "title": r["title"],
                    "location": r["location_raw"] or facts.get("office_location") or "Unspecified",
                    "work_arrangement": facts.get("work_arrangement", "unknown"),
                    "domain_category": facts.get("domain_category", "general_business"),
                    "url": r["url"],
                    "apply_url": r["apply_url"],
                    "source_type": r["source_type"],
                    "is_lead_only": bool(r["is_lead_only"]),
                    "posted_at": r["posted_at"],
                    "posted_at_source": r["posted_at_source"],
                    "age_days": age_days,
                    "age_label": (
                        "Date unknown"
                        if age_days is None
                        else ("Today" if age_days < 1.0 else f"{int(age_days)}d ago")
                    ),
                    "freshness_tier": f_tier,
                    "bucket": r["bucket"],
                    "track_id": r["track_id"],
                    "ev_score": float(r["ev_score"]),
                    "ev_breakdown": ev_breakdown,
                    "pay_min": pay_min,
                    "pay_max": pay_max,
                    "pay_period": pay_period,
                    "annual_pay_max": ann_max,
                    "conditions": conditions,
                    "ask_at_first_contact": asks,
                    "evidence_quotes": quotes,
                    "exclusion_codes": json.loads(r["exclusion_codes_json"] or "[]"),
                    "app_status": r["app_status"] or "",
                    "applied_at": r["applied_at"],
                }
            )

        if sort in {"fresh", "newest"}:
            items.sort(
                key=lambda x: (
                    x["posted_at"] is None,
                    -(datetime.fromisoformat(x["posted_at"].replace("Z", "+00:00")).timestamp())
                    if x["posted_at"]
                    else 0.0,
                    -x["ev_score"],
                )
            )
        elif sort == "oldest":
            items.sort(
                key=lambda x: (
                    x["posted_at"] is None,
                    datetime.fromisoformat(x["posted_at"].replace("Z", "+00:00")).timestamp()
                    if x["posted_at"]
                    else float("inf"),
                    -x["ev_score"],
                )
            )
        elif sort == "pay":
            items.sort(key=lambda x: (x["annual_pay_max"] is None, -(x["annual_pay_max"] or 0), -x["ev_score"]))
        else:
            items.sort(key=lambda x: (-x["ev_score"], x["age_days"] if x["age_days"] is not None else 9999))

        return {
            "count": len(items),
            "hidden_stale_count": hidden_stale_count,
            "bucket_counts": bucket_counts,
            "items": items,
        }

    @app.post("/api/jobs/dismiss")
    def api_dismiss(req: DismissRequest) -> dict[str, Any]:
        """1-click immediate 'Not for me' hide + negative taste signal + calibration label."""
        with db_session(cfg.db_path) as conn:
            conn.execute(
                """
                INSERT INTO dismissals (posting_id, reason, dismissed_at)
                VALUES (?, ?, ?)
                ON CONFLICT(posting_id) DO UPDATE SET reason = excluded.reason, dismissed_at = excluded.dismissed_at
                """,
                (req.posting_id, req.reason.strip(), utc_now_iso()),
            )
            _record_posting_taste(conn, req.posting_id, positive=False)
            with contextlib.suppress(KeyError):
                record_label(conn, req.posting_id, "wouldnt_apply", reason=req.reason or "Dismissed in UI")
            conn.commit()
        return {"ok": True, "posting_id": req.posting_id}

    @app.post("/api/jobs/save")
    def api_save_interested(req: DismissRequest) -> dict[str, Any]:
        """1-click 'Save / Interested' -> positive taste learning signal."""
        with db_session(cfg.db_path) as conn:
            conn.execute(
                """
                INSERT INTO saved_jobs (posting_id, notes, saved_at)
                VALUES (?, ?, ?)
                ON CONFLICT(posting_id) DO UPDATE SET notes = excluded.notes, saved_at = excluded.saved_at
                """,
                (req.posting_id, req.reason.strip(), utc_now_iso()),
            )
            _record_posting_taste(conn, req.posting_id, positive=True)
            conn.commit()
        return {"ok": True, "posting_id": req.posting_id}

    @app.post("/api/jobs/{posting_id}/prep")
    def api_prep(posting_id: str) -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            try:
                pkg = generate_full_application_package(conn, posting_id, cfg)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        return pkg

    @app.get("/api/jobs/{posting_id}/resume/{fmt}")
    def api_download_resume(posting_id: str, fmt: str):
        if fmt not in {"pdf", "docx", "txt"}:
            raise HTTPException(status_code=400, detail="Format must be pdf, docx, or txt")
        with db_session(cfg.db_path) as conn:
            try:
                pkg = generate_full_application_package(conn, posting_id, cfg)
            except KeyError as exc:
                raise HTTPException(status_code=404, detail=str(exc)) from exc
        file_path = Path(pkg["artifacts"][fmt])
        media = {
            "pdf": "application/pdf",
            "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            "txt": "text/plain; charset=utf-8",
        }[fmt]
        return FileResponse(path=str(file_path), media_type=media, filename=file_path.name)

    @app.get("/api/applications")
    def api_list_applications() -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            rows = conn.execute(
                """
                SELECT a.application_id, a.posting_id, a.status, a.applied_at, a.responded_at,
                       a.updated_at, a.days_from_posting_to_apply, a.days_to_response,
                       a.rationale, a.notes,
                       p.raw_employer_name AS employer, p.title, p.url, p.posted_at,
                       e.track_id, e.ev_score, e.ask_at_first_contact_json
                FROM applications a
                JOIN postings p ON p.posting_id = a.posting_id
                LEFT JOIN evaluations e ON e.posting_id = a.posting_id
                ORDER BY COALESCE(a.applied_at, a.updated_at) DESC
                """
            ).fetchall()
            kpis = compute_north_star_kpis(conn)
            rates = get_base_rates(conn)
            taste = get_taste_affinities(conn)
        return {
            "kpis": kpis,
            "base_rates": rates,
            "taste_affinities": taste,
            "applications": [
                {
                    **dict(r),
                    "ask_at_first_contact": json.loads(r["ask_at_first_contact_json"] or "[]"),
                }
                for r in rows
            ],
        }

    @app.post("/api/applications/outcome")
    def api_log_outcome(req: OutcomeRequest) -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            try:
                res = log_application_outcome(
                    conn,
                    posting_id=req.posting_id,
                    status=req.status,
                    notes=req.notes,
                    rationale=req.rationale,
                    confirmed_conditions=req.confirmed_conditions,
                )
            except (KeyError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        return res

    @app.post("/api/applications/external")
    def api_log_external_application(req: ExternalAppRequest) -> dict[str, Any]:
        """Log an application found outside ASCEND (captures real-world coverage gaps & outcomes)."""
        pid = hashlib.sha256(f"ext:{req.employer}:{req.title}:{req.url}".encode()).hexdigest()[:16]
        text = (
            f"{req.title} at {req.employer}. Location: {req.location}. "
            f"Externally tracked application logged directly by candidate for closed-loop outcome learning "
            f"and coverage-gap measurement. Notes: {req.notes or 'Submitted directly on employer portal.'} "
            "Full-time professional role aligned with candidate career pivot across curriculum, program management, "
            "edtech partnerships, institutional operations, or regulatory compliance."
        )
        with db_session(cfg.db_path) as conn:
            upsert_posting(
                conn,
                {
                    "posting_id": pid,
                    "source_key": f"external:{pid}",
                    "raw_employer_name": req.employer,
                    "title": req.title,
                    "location_raw": req.location,
                    "url": req.url,
                    "apply_url": req.url,
                    "source_type": "manual",
                    "posted_at": utc_now_iso(),
                    "posted_at_source": "manual_external_log",
                    "clean_text": text,
                },
            )
            facts = extract_facts_deterministic(
                {
                    "raw_employer_name": req.employer,
                    "title": req.title,
                    "location_raw": req.location,
                    "posted_at": utc_now_iso(),
                    "clean_text": text,
                }
            )
            save_posting_facts(
                conn, pid, "deterministic_baseline", EXTRACTOR_VERSION, facts.to_dict(), facts.evidence_quotes
            )
            pol = load_policy(cfg.policy_path)
            dec = evaluate_and_rank_posting(pid, facts, pol, base_rates=get_base_rates(conn))
            save_evaluation(conn, dec.to_storage_dict())
            outcome = log_application_outcome(conn, pid, req.status, notes=req.notes)
            record_label(conn, pid, "would_apply", reason="Logged external application")
        return {"ok": True, "posting_id": pid, "outcome": outcome}

    @app.get("/api/measure/sample")
    def api_measure_sample(size: int = Query(default=30, ge=5, le=60)) -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            sample = build_weekly_stratified_sample(conn, sample_size=size)
            metrics = compute_measurement_metrics(conn)
        return {"sample": sample, "metrics": metrics}

    @app.post("/api/measure/label")
    def api_measure_label(req: LabelRequest) -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            try:
                res = record_label(conn, req.posting_id, req.verdict, reason=req.reason)
            except (KeyError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            metrics = compute_measurement_metrics(conn)
        return {"label": res, "metrics": metrics}

    @app.post("/api/measure/shadow-diff")
    def api_shadow_diff(req: ShadowDiffRequest) -> dict[str, Any]:
        """Interactive Policy Shadow Diff Sandbox: preview verdict flips without mutating policy.yaml."""
        base_pol = load_policy(cfg.policy_path)
        cand_pol = copy.deepcopy(base_pol)
        if req.private_remote_floor_usd is not None:
            cand_pol["compensation"]["private_remote_floor_usd"] = req.private_remote_floor_usd
        if req.ky_public_floor_usd is not None:
            cand_pol["compensation"]["ky_public_floor_usd"] = req.ky_public_floor_usd
        if req.apply_now_threshold is not None:
            cand_pol["ev_ranking"]["apply_now_threshold"] = req.apply_now_threshold
        if req.pay_unlisted_prior is not None:
            cand_pol["ev_ranking"]["base_rate_priors"]["pay_unlisted"] = req.pay_unlisted_prior
        if req.ky_unlisted_prior is not None:
            cand_pol["ev_ranking"]["base_rate_priors"]["ky_unlisted_on_us_remote"] = req.ky_unlisted_prior

        with db_session(cfg.db_path) as conn:
            diff = policy_diff(conn, cand_pol, baseline_policy=base_pol, labeled_only=False)
        return diff

    @app.get("/api/settings")
    def api_settings() -> dict[str, Any]:
        pol = load_policy(cfg.policy_path)
        return {
            "host": cfg.host,
            "port": cfg.port,
            "db_name": cfg.db_path.name,
            "rules_version": pol.get("policy_version", "2.0.0"),
            "private_remote_floor_usd": pol["compensation"]["private_remote_floor_usd"],
            "ky_public_floor_usd": pol["compensation"]["ky_public_floor_usd"],
            "apply_now_threshold": pol["ev_ranking"]["apply_now_threshold"],
            "tailscale_guard_active": bool(cfg.allowed_tailscale_logins),
            "hourly_refresh_minutes": 60,
            "llm_reader_configured": bool(cfg.gemini_api_key or cfg.groq_api_key),
            "usajobs_configured": bool(cfg.usajobs_api_key),
            "jooble_configured": bool(cfg.jooble_api_key),
        }

    @app.get("/api/status")
    def api_status() -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            _, _, snap = export_status_snapshot(conn, cfg)
        return snap

    @app.post("/api/ops/sync")
    def api_ops_sync(max_employers: int = Query(default=300, ge=1, le=400)) -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            res = run_collection_session(
                conn,
                settings=cfg,
                max_employers=max_employers,
                include_feeds=True,
                include_workday=True,
                budget_seconds=420,
            )
            export_status_snapshot(conn, cfg)
        return res

    @app.post("/api/ops/evaluate")
    def api_ops_evaluate() -> dict[str, Any]:
        with db_session(cfg.db_path) as conn:
            res = evaluate_all_postings(conn, policy=load_policy(cfg.policy_path))
            export_status_snapshot(conn, cfg)
        return res

    @app.post("/api/ops/backup")
    def api_ops_backup() -> dict[str, Any]:
        return backup_and_verify(cfg.db_path, cfg.backups_dir)

    return app
