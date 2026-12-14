"""Tests for coverage adapters (honest Greenhouse dates, fail-closed 429/403, intake filter) & visibility."""

from __future__ import annotations

from pathlib import Path

import httpx

from ascend2.config import get_settings
from ascend2.coverage import (
    fetch_bamboohr,
    fetch_greenhouse,
    fetch_workday_cxs,
    load_universe,
    passes_positive_intake_filter,
    seed_universe,
)
from ascend2.storage import db_session
from ascend2.visibility import export_status_snapshot


def test_positive_intake_filter_accepts_6_tracks_and_drops_unrelated_noise():
    assert passes_positive_intake_filter("Instructional Designer - Educational Developer", "higher_ed_general") is True
    assert passes_positive_intake_filter("Project Manager, Curriculum Adoption", "edtech_curriculum_assessment") is True
    assert passes_positive_intake_filter("Partner Success Manager", "edtech_partnerships_solutions") is True
    assert passes_positive_intake_filter("Solution Architect, Schoolytics", "edtech_partnerships_solutions") is True
    assert passes_positive_intake_filter("Program Management Office Manager", "civic_workforce_nonprofit") is True
    assert passes_positive_intake_filter("Instructional Designer, TRM Academy", "sports_governance_and_tech_academy") is True

    # Unrelated engineering / clinical / cold-sales noise rejected at intake
    assert passes_positive_intake_filter("Senior Backend Software Engineer", "edtech_curriculum_assessment") is False
    assert passes_positive_intake_filter("Account Executive - Mid-Market", "edtech_partnerships_solutions") is False
    assert passes_positive_intake_filter("Registered Nurse - ICU", "higher_ed_general") is False


def test_greenhouse_adapter_uses_first_published_never_updated_at():
    payload = {
        "jobs": [
            {
                "id": 101,
                "title": "Project Manager, Curriculum Adoption",
                "first_published": None,
                "updated_at": "2026-12-09T12:00:00Z",
                "location": {"name": "Remote - US"},
                "absolute_url": "https://boards.greenhouse.io/commonlit/jobs/101",
                "content": "<p>Full-time remote curriculum adoption role.</p>",
                "departments": [{"name": "Curriculum"}],
            },
            {
                "id": 102,
                "title": "Professional Development Specialist",
                "first_published": "2026-12-07T09:00:00Z",
                "updated_at": "2026-12-09T15:00:00Z",
                "location": {"name": "Remote - US"},
                "absolute_url": "https://boards.greenhouse.io/commonlit/jobs/102",
                "content": "<p>Full-time remote educator enablement role.</p>",
                "departments": [{"name": "Professional Learning"}],
            },
        ]
    }
    transport = httpx.MockTransport(lambda req: httpx.Response(200, json=payload))
    with httpx.Client(transport=transport) as client:
        jobs, status, code = fetch_greenhouse(
            client, {"name": "CommonLit", "slug": "commonlit", "segment": "edtech_curriculum_assessment"}
        )

    assert status == "readable" and code == 200
    assert len(jobs) == 2
    # Job 101 has no first_published -> MUST stay None (never copy updated_at!)
    assert jobs[0]["posted_at"] is None
    assert jobs[0]["posted_at_source"] == "unknown"
    assert jobs[0]["updated_at"] == "2026-12-09T12:00:00Z"
    # Job 102 uses first_published strictly
    assert jobs[1]["posted_at"] == "2026-12-07T09:00:00Z"
    assert jobs[1]["posted_at_source"] == "greenhouse.first_published"


def test_workday_cxs_fails_closed_cleanly_on_429_and_enforces_limit_le_20():
    seen_payloads = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_payloads.append(request.read().decode("utf-8"))
        return httpx.Response(429, headers={"Retry-After": "1"}, text="Rate limited")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport) as client:
        jobs, status, code = fetch_workday_cxs(
            client,
            {
                "name": "William & Mary",
                "segment": "higher_ed_general",
                "workday_host": "wm.wd1.myworkdayjobs.com",
                "workday_tenant": "wm",
                "workday_site": "WM",
            },
            limit=50,  # should be clamped to <= 20
        )

    assert jobs == []
    assert status == "blocked"
    assert code == 429
    assert '"limit": 20' in seen_payloads[0] or '"limit":20' in seen_payloads[0]


def test_universe_seeding_and_status_snapshot_export(tmp_path: Path):
    cfg = get_settings(root_dir=tmp_path)
    universe = load_universe(cfg.universe_path)
    assert len(universe["employers"]) >= 35
    with db_session(cfg.db_path) as conn:
        seeded = seed_universe(conn, universe)
        assert seeded >= 35
        snap_path, health_path, snap = export_status_snapshot(conn, cfg)
    assert snap_path.exists()
    assert health_path.exists()
    assert len(snap["coverage_by_segment"]) == 6


def test_bamboohr_handles_non_json_http_200_gracefully():
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, text="<html><body>Maintenance</body></html>")
    )
    with httpx.Client(transport=transport) as client:
        jobs, status, code = fetch_bamboohr(
            client,
            {"name": "Example Org", "slug": "example", "segment": "civic_workforce_nonprofit"},
        )
    assert jobs == []
    assert status == "error"
    assert code == 200
