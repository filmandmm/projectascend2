"""Tests for application tracking, north-star KPIs, empirical base rates & ATS-safe single-column export."""

from __future__ import annotations

from pathlib import Path

from docx import Document
from pypdf import PdfReader

from ascend2.config import get_settings
from ascend2.coverage import evaluate_all_postings
from ascend2.outcomes import (
    compute_north_star_kpis,
    generate_full_application_package,
    log_application_outcome,
)
from ascend2.policy import load_policy
from ascend2.profile import FORBIDDEN_CLAIMS
from ascend2.storage import db_session, get_base_rates, upsert_posting


def _seed_sample_posting(db_path: Path) -> str:
    pid = "pkg_test_1"
    with db_session(db_path) as conn:
        upsert_posting(
            conn,
            {
                "posting_id": pid,
                "source_key": "greenhouse:commonlit:999",
                "raw_employer_name": "CommonLit",
                "title": "Project Manager, Curriculum Adoption",
                "location_raw": "Remote — US",
                "url": "https://boards.greenhouse.io/commonlit/jobs/999",
                "apply_url": "https://boards.greenhouse.io/commonlit/jobs/999",
                "source_type": "greenhouse",
                "posted_at": "2026-12-08T12:00:00Z",
                "clean_text": (
                    "CommonLit is an EdTech nonprofit expanding standards-aligned curriculum and adult "
                    "professional learning across school districts. We seek a full-time permanent "
                    "Project Manager, Curriculum Adoption to coordinate implementation timelines and "
                    "district adoption milestones. Remote — US. Competitive salary and benefits." * 3
                ),
            },
        )
        evaluate_all_postings(conn, policy=load_policy())
    return pid


def test_ats_safe_single_column_pdf_docx_txt_preserve_linear_order(tmp_path: Path):
    """Proves ATS parsers will NEVER scramble KBWC bullets under Great Crossing High School."""
    cfg = get_settings(root_dir=tmp_path)
    pid = _seed_sample_posting(cfg.db_path)

    with db_session(cfg.db_path) as conn:
        pkg = generate_full_application_package(conn, pid, cfg)

    pdf_path = Path(pkg["artifacts"]["pdf"])
    docx_path = Path(pkg["artifacts"]["docx"])
    txt_path = Path(pkg["artifacts"]["txt"])
    assert pdf_path.exists() and pdf_path.stat().st_size > 1000
    assert docx_path.exists() and docx_path.stat().st_size > 1000
    assert txt_path.exists()

    # Read linear extracted PDF text just like Workable/ADP ATS parser
    reader = PdfReader(str(pdf_path))
    pdf_text = "\n".join(page.extract_text() or "" for page in reader.pages)
    exp_start = pdf_text.find("PROFESSIONAL EXPERIENCE")
    assert exp_start > 0
    exp_section = pdf_text[exp_start:]

    # Verify both concurrent roles appear in strict clean sequential blocks (never interleaved!)
    idx_scps = exp_section.find("Scott County Public Schools")
    idx_film = exp_section.find("Film Studies program")
    idx_esports = exp_section.find("two state championships")
    idx_kbwc = exp_section.find("Kentucky Boxing & Wrestling Commission")
    idx_ufc = exp_section.find("UFC Louisville")

    assert min(idx_scps, idx_film, idx_esports, idx_kbwc, idx_ufc) >= 0
    # All Scott County / Film Studies / eSports bullets occur strictly BEFORE KBWC starts (no column scrambling!)
    assert idx_scps < idx_film < idx_esports < idx_kbwc < idx_ufc

    # Verify DOCX has ZERO layout tables (pure single-column paragraphs)
    doc = Document(str(docx_path))
    assert len(doc.tables) == 0

    # Verify zero forbidden claims across all generated text
    combined = (pdf_text + "\n" + pkg["cover_letter"] + "\n" + pkg["clarifying_email"]).lower()
    for claim in FORBIDDEN_CLAIMS:
        assert claim.lower() not in combined

    # Clarifying email automatically asks the exact UNKNOWN questions for this job
    assert "Pay unlisted" in pkg["clarifying_email"]


def test_outcome_tracking_kpis_and_empirical_base_rate_update(tmp_path: Path):
    cfg = get_settings(root_dir=tmp_path)
    pid = _seed_sample_posting(cfg.db_path)

    with db_session(cfg.db_path) as conn:
        before_rate = get_base_rates(conn)["pay_unlisted"]
        applied_res = log_application_outcome(conn, pid, "applied", notes="Submitted via Greenhouse")
        assert applied_res["rationale"]
        assert "EdTech" in applied_res["rationale"]
        resp_res = log_application_outcome(
            conn,
            pid,
            "interview",
            notes="Recruiter confirmed $88k base",
            confirmed_conditions={"pay_unlisted": True},
        )
        assert resp_res["responded_at"] is not None
        assert resp_res["days_to_response"] is not None
        after_rate = get_base_rates(conn)["pay_unlisted"]
        kpis = compute_north_star_kpis(conn)

    assert after_rate > before_rate
    assert kpis["total_applications"] == 1
    assert kpis["applications_last_7d"] == 1
    assert kpis["interviews_last_30d"] == 1
    assert kpis["median_days_posting_to_apply"] is not None
    assert kpis["median_days_to_response"] is not None
