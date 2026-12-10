"""End-to-end FastAPI web dashboard, Tailscale guard & interactive workflow tests."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

from fastapi.testclient import TestClient

from ascend2.config import get_settings
from ascend2.coverage import evaluate_all_postings
from ascend2.policy import load_policy
from ascend2.storage import db_session, upsert_posting
from ascend2.web.app import create_app

CORPUS_PATH = Path(__file__).parent / "calibration_corpus.json"


def _seed_web_db(db_path: Path) -> None:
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


def test_web_dashboard_e2e_apply_now_stale_hiding_prep_dismiss_and_calibrate(tmp_path: Path):
    cfg = get_settings(root_dir=tmp_path)
    _seed_web_db(cfg.db_path)
    app = create_app(cfg)
    client = TestClient(app)

    # 1. Root UI renders cleanly with the 4-item sidebar (Dashboard, Jobs, Applications, Settings)
    r_home = client.get("/")
    assert r_home.status_code == 200
    assert "Project ASCEND 2" in r_home.text
    for nav_label in ("Dashboard", "Jobs", "Applications", "Settings"):
        assert nav_label in r_home.text
    assert "/static/app.js" in r_home.text

    # 1b. Comprehensive chronological Jobs endpoint (newest first) & Settings endpoint
    r_all = client.get("/api/jobs?bucket=all&freshness=all&include_stale=true&sort=newest")
    assert r_all.status_code == 200
    all_items = r_all.json()["items"]
    dated = [i["posted_at"] for i in all_items if i["posted_at"]]
    assert dated == sorted(dated, reverse=True)

    r_set = client.get("/api/settings")
    assert r_set.status_code == 200
    assert r_set.json()["hourly_refresh_minutes"] == 60

    # 2. Apply Now hides 85-day-old stale posting by default, shows fresh positives across all 6 tracks
    r_jobs = client.get("/api/jobs?bucket=apply_now&freshness=30d")
    assert r_jobs.status_code == 200
    data = r_jobs.json()
    ids = {item["posting_id"] for item in data["items"]}
    assert "pos_01_ndnu_id" in ids
    assert "pos_15_trm_labs_academy_id" in ids
    assert "pos_18_uncertainty_unlisted_pay_and_us_remote" in ids
    assert "edge_02_stale_85_days_old_discovered_today" not in ids
    assert "neg_01_wm_jr10223_onsite_and_low_pay" not in ids

    # 3. 1-click ATS-safe single-column PDF & DOCX downloads work
    r_prep = client.post("/api/jobs/pos_18_uncertainty_unlisted_pay_and_us_remote/prep")
    assert r_prep.status_code == 200
    assert "Pay unlisted" in r_prep.json()["clarifying_email"]

    r_pdf = client.get("/api/jobs/pos_18_uncertainty_unlisted_pay_and_us_remote/resume/pdf")
    assert r_pdf.status_code == 200
    assert r_pdf.headers["content-type"] == "application/pdf"
    assert r_pdf.content.startswith(b"%PDF")

    r_docx = client.get("/api/jobs/pos_18_uncertainty_unlisted_pay_and_us_remote/resume/docx")
    assert r_docx.status_code == 200

    # 4. 1-click "Not For Me" IMMEDIATELY hides posting from Apply Now
    r_dis = client.post("/api/jobs/dismiss", json={"posting_id": "pos_14_jump450_pm", "reason": "Testing dismiss"})
    assert r_dis.status_code == 200
    ids_after = {i["posting_id"] for i in client.get("/api/jobs?bucket=apply_now&freshness=30d").json()["items"]}
    assert "pos_14_jump450_pm" not in ids_after

    # 5. 1-click External / Missed Application logging
    r_ext = client.post(
        "/api/applications/external",
        json={"employer": "EveryDay Labs", "title": "District Partner Lead", "url": "https://everydaylabs.com/careers"},
    )
    assert r_ext.status_code == 200
    assert client.get("/api/applications").json()["kpis"]["total_applications"] >= 1

    # 6. Weekly Measurement 2-click labeling + Policy Shadow Diff Sandbox
    r_sample = client.get("/api/measure/sample?size=15")
    assert r_sample.status_code == 200
    first_pid = r_sample.json()["sample"][0]["posting_id"]
    r_lbl = client.post("/api/measure/label", json={"posting_id": first_pid, "verdict": "would_apply", "reason": "Great fit"})
    assert r_lbl.status_code == 200
    assert r_lbl.json()["metrics"]["total_labels"] >= 2

    r_diff = client.post("/api/measure/shadow-diff", json={"private_remote_floor_usd": 100000})
    assert r_diff.status_code == 200
    assert r_diff.json()["flip_count"] >= 5

    # 7. Coverage & Health status_snapshot.json endpoint
    r_status = client.get("/api/status")
    assert r_status.status_code == 200
    snap = r_status.json()
    assert snap["rules_version"] == "2.0.0"
    assert (cfg.logs_dir / "status_snapshot.json").exists()


def test_tailscale_privacy_header_guard(tmp_path: Path):
    base_cfg = get_settings(root_dir=tmp_path)
    locked_cfg = replace(base_cfg, allowed_tailscale_logins=("cedric@example.ts.net",))
    client = TestClient(create_app(locked_cfg))

    # Direct local loopback without forwarding headers is allowed
    assert client.get("/api/health").status_code == 200

    # Authorized Tailscale login is allowed
    assert client.get("/api/health", headers={"Tailscale-User-Login": "cedric@example.ts.net"}).status_code == 200

    # Unauthorized Tailscale login is blocked with 403
    assert client.get("/api/health", headers={"Tailscale-User-Login": "intruder@other.net"}).status_code == 403

    # Forwarded external request without Tailscale-User-Login is blocked with 403
    assert client.get("/api/health", headers={"X-Forwarded-For": "203.0.113.10"}).status_code == 403
