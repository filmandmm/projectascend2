"""Application tracking, outcome learning & ATS-safe single-column prep (Owner: outcomes).

Key guarantees (ADR-006):
- Generates tailored resume bullets, cover letter, and recruiter "first-contact" clarifying email
  STRICTLY from verified ascend2/profile.py facts (runtime contact details from local env only).
- Enforces FORBIDDEN_CLAIMS guard so generated documents NEVER fabricate clinical/FDA/banking/PhD claims.
- Exports a clean SINGLE-COLUMN linear-order ATS-safe PDF (ReportLab), DOCX (python-docx), and TXT
  so ATS parsers (Workable, ADP, Workday) NEVER scramble KBWC bullets under Great Crossing High School.
- Tracks north-star KPIs: Interviews/Month, Applications/Week, Median Days from Posting to Application.
- Updates empirical base_rates via transparent category counts (no opaque ML).
"""

from __future__ import annotations

import hashlib
import json
import statistics
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import yaml
from docx import Document
from docx.shared import Inches, Pt
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import inch
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate

from ascend2.config import Settings
from ascend2.profile import (
    CANDIDATE_HEADLINE,
    CANDIDATE_LOCATION,
    CANDIDATE_NAME,
    CANDIDATE_SUMMARY,
    EDUCATION,
    EXPERIENCE,
    FORBIDDEN_CLAIMS,
    SKILLS,
    TRACK_BY_ID,
)
from ascend2.storage import record_taste_signal, update_base_rate_observation, utc_now_iso

VALID_OUTCOMES = ("draft", "applied", "no_response", "rejected", "screen", "interview", "offer")


def _record_posting_taste(conn, posting_id: str, positive: bool) -> None:
    row = conn.execute(
        """
        SELECT e.track_id, e.ev_breakdown_json, f.facts_json
        FROM evaluations e
        LEFT JOIN posting_facts f ON f.posting_id = e.posting_id
        WHERE e.posting_id = ?
        """,
        (posting_id,),
    ).fetchone()
    if not row:
        return
    signals: list[tuple[str, str]] = [("track", str(row["track_id"] or ""))]
    facts = json.loads(row["facts_json"] or "{}")
    if facts.get("domain_category"):
        signals.append(("domain", str(facts["domain_category"])))
    breakdown = json.loads(row["ev_breakdown_json"] or "{}")
    for pil in breakdown.get("pillars") or []:
        signals.append(("pillar", str(pil)))
    record_taste_signal(conn, signals, positive=positive)


def build_application_rationale(conn, posting_id: str) -> str:
    """Auto-generate a concise, verified rationale for why this role fits Cedric's pivot."""
    row = conn.execute(
        """
        SELECT p.raw_employer_name, p.title, p.location_raw,
               e.track_id, e.ev_score, e.ev_breakdown_json, e.ask_at_first_contact_json
        FROM postings p
        LEFT JOIN evaluations e ON e.posting_id = p.posting_id
        WHERE p.posting_id = ?
        """,
        (posting_id,),
    ).fetchone()
    if not row:
        return ""
    track = TRACK_BY_ID.get(str(row["track_id"] or ""))
    track_name = track.name if track else "Target Career Track"
    breakdown = json.loads(row["ev_breakdown_json"] or "{}")
    reasons = [str(r) for r in (breakdown.get("fit_reasons") or [])[:3]]
    asks = json.loads(row["ask_at_first_contact_json"] or "[]")
    parts = [
        f"Aligned to {track_name} (EV {row['ev_score'] or 0:.1f}).",
    ]
    if reasons:
        parts.append("Signals: " + "; ".join(reasons) + ".")
    if track:
        parts.append("Verified leverage: " + track.transferability_summary)
    if asks:
        parts.append("Clarify at first contact: " + "; ".join(a.split("—")[0].strip() for a in asks[:2]) + ".")
    return " ".join(parts)


def log_application_outcome(
    conn,
    posting_id: str,
    status: str,
    notes: str = "",
    rationale: str = "",
    confirmed_conditions: dict[str, bool] | None = None,
) -> dict[str, Any]:
    """Create or update an application outcome, measuring time-to-apply, time-to-response, and rationale."""
    if status not in VALID_OUTCOMES:
        raise ValueError(f"Invalid status '{status}'. Must be one of {VALID_OUTCOMES}.")

    post = conn.execute(
        "SELECT posting_id, posted_at FROM postings WHERE posting_id = ?", (posting_id,)
    ).fetchone()
    if not post:
        raise KeyError(f"Posting not found: {posting_id}")

    now_dt = datetime.now(UTC)
    now_iso = utc_now_iso()
    existing = conn.execute(
        """
        SELECT applied_at, responded_at, days_from_posting_to_apply, days_to_response, rationale
        FROM applications WHERE posting_id = ?
        """,
        (posting_id,),
    ).fetchone()

    applied_at = existing["applied_at"] if existing else None
    responded_at = existing["responded_at"] if existing else None
    days_latency = existing["days_from_posting_to_apply"] if existing else None
    days_to_resp = existing["days_to_response"] if existing else None
    existing_rationale = existing["rationale"] if existing else ""

    if status != "draft" and not applied_at:
        applied_at = now_iso
        if post["posted_at"]:
            try:
                pdt = datetime.fromisoformat(str(post["posted_at"]).replace("Z", "+00:00"))
                if pdt.tzinfo is None:
                    pdt = pdt.replace(tzinfo=UTC)
                days_latency = round(max(0.0, (now_dt - pdt).total_seconds() / 86400.0), 2)
            except ValueError:
                days_latency = None

    if status in {"screen", "interview", "offer", "rejected"} and not responded_at:
        responded_at = now_iso
        if applied_at:
            try:
                adt = datetime.fromisoformat(str(applied_at).replace("Z", "+00:00"))
                if adt.tzinfo is None:
                    adt = adt.replace(tzinfo=UTC)
                days_to_resp = round(max(0.0, (now_dt - adt).total_seconds() / 86400.0), 2)
            except ValueError:
                days_to_resp = 0.0

    final_rationale = rationale.strip() or existing_rationale or build_application_rationale(conn, posting_id)

    conn.execute(
        """
        INSERT INTO applications (
            posting_id, status, applied_at, responded_at, updated_at,
            days_from_posting_to_apply, days_to_response, rationale, notes
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(posting_id) DO UPDATE SET
            status = excluded.status,
            applied_at = COALESCE(applications.applied_at, excluded.applied_at),
            responded_at = COALESCE(applications.responded_at, excluded.responded_at),
            updated_at = excluded.updated_at,
            days_from_posting_to_apply = COALESCE(applications.days_from_posting_to_apply, excluded.days_from_posting_to_apply),
            days_to_response = COALESCE(applications.days_to_response, excluded.days_to_response),
            rationale = CASE WHEN excluded.rationale != '' THEN excluded.rationale ELSE applications.rationale END,
            notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE applications.notes END
        """,
        (
            posting_id,
            status,
            applied_at,
            responded_at,
            now_iso,
            days_latency,
            days_to_resp,
            final_rationale,
            notes.strip(),
        ),
    )

    if confirmed_conditions:
        for cond_key, passed in confirmed_conditions.items():
            update_base_rate_observation(conn, cond_key, bool(passed))

    # Action-driven taste learning: Applied / Screen / Interview / Offer reinforces pillar/domain/track affinity
    if status in {"applied", "screen", "interview", "offer"}:
        _record_posting_taste(conn, posting_id, positive=True)

    conn.commit()
    return {
        "posting_id": posting_id,
        "status": status,
        "applied_at": applied_at,
        "responded_at": responded_at,
        "days_from_posting_to_apply": days_latency,
        "days_to_response": days_to_resp,
        "rationale": final_rationale,
        "notes": notes.strip(),
    }


def compute_north_star_kpis(conn, now: datetime | None = None) -> dict[str, Any]:
    """Compute Interviews/Month, Applications/Week, Median Days Posting->Application, and funnel."""
    ref = now or datetime.now(UTC)
    cut_7d = (ref - timedelta(days=7)).strftime("%Y-%m-%dT%H:%M:%SZ")
    cut_30d = (ref - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")

    rows = conn.execute(
        """
        SELECT a.posting_id, a.status, a.applied_at, a.responded_at, a.updated_at,
               a.days_from_posting_to_apply, a.days_to_response,
               e.track_id
        FROM applications a
        LEFT JOIN evaluations e ON e.posting_id = a.posting_id
        """
    ).fetchall()

    counts = {s: 0 for s in VALID_OUTCOMES}
    apps_last_7d = 0
    interviews_last_30d = 0
    latencies: list[float] = []
    resp_latencies: list[float] = []
    by_track: dict[str, dict[str, int]] = {}

    for r in rows:
        st = str(r["status"])
        counts[st] = counts.get(st, 0) + 1
        applied_at = r["applied_at"]
        updated_at = str(r["updated_at"] or "")
        track = str(r["track_id"] or "unclassified")
        by_track.setdefault(track, {"applied": 0, "interviews": 0})

        if st != "draft":
            by_track[track]["applied"] += 1
            if applied_at and str(applied_at) >= cut_7d:
                apps_last_7d += 1
            if r["days_from_posting_to_apply"] is not None:
                latencies.append(float(r["days_from_posting_to_apply"]))
            if r["days_to_response"] is not None:
                resp_latencies.append(float(r["days_to_response"]))
        if st in {"screen", "interview", "offer"}:
            by_track[track]["interviews"] += 1
            if updated_at >= cut_30d:
                interviews_last_30d += 1

    median_days = round(statistics.median(latencies), 2) if latencies else None
    median_resp = round(statistics.median(resp_latencies), 2) if resp_latencies else None
    total_submitted = sum(counts[s] for s in VALID_OUTCOMES if s != "draft")
    return {
        "total_applications": total_submitted,
        "applications_last_7d": apps_last_7d,
        "target_applications_per_week": "5-10",
        "interviews_last_30d": interviews_last_30d,
        "median_days_posting_to_apply": median_days,
        "median_days_to_response": median_resp,
        "status_counts": counts,
        "by_track": by_track,
    }


def _assert_zero_forbidden_claims(text: str) -> None:
    low = text.lower()
    for forbidden in FORBIDDEN_CLAIMS:
        if forbidden.lower() in low:
            raise ValueError(f"Epistemic boundary violation: forbidden claim '{forbidden}' detected")


def _contact_header_line(settings: Settings | None) -> str:
    parts = [CANDIDATE_LOCATION]
    if settings and settings.candidate_phone:
        parts.append(settings.candidate_phone)
    if settings and settings.candidate_email:
        parts.append(settings.candidate_email)
    return " | ".join(parts)


def build_application_prep_content(
    posting: dict[str, Any],
    evaluation: dict[str, Any],
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Build strictly verified tailored bullets, cover letter, and first-contact clarifying email."""
    employer = str(posting.get("raw_employer_name") or "the hiring team").strip()
    title = str(posting.get("title") or "this role").strip()
    track_id = str(evaluation.get("track_id") or "higher_ed_id")
    track = TRACK_BY_ID.get(track_id)
    ask_items: list[str] = list(evaluation.get("ask_at_first_contact") or [])

    # Order the two concurrent roles so the strongest lead comes first for the target track
    ordered_exp = list(EXPERIENCE)
    if track_id in {"higher_ed_id", "edtech_curriculum_pl", "edtech_solutions"}:
        ordered_exp[0], ordered_exp[1] = ordered_exp[1], ordered_exp[0]

    # Select tailored highlight bullets strictly from verified record
    tailored_highlights: list[str] = [
        ordered_exp[0].bullets[0],
        ordered_exp[0].bullets[1],
        ordered_exp[1].bullets[0],
        ordered_exp[1].bullets[2],
    ]

    track_narrative = (
        track.transferability_summary
        if track
        else "Combines curriculum architecture, digital learning prototyping, and statewide regulatory operations."
    )

    cover_letter = (
        f"Dear {employer} Hiring Team,\n\n"
        f"I am writing to express strong interest in the {title} position at {employer}. "
        f"Over the past five years, I have worked concurrently as a Tenured Educator & Program Founder "
        f"(Scott County Public Schools) and as a Program Coordinator with the Kentucky Boxing & Wrestling "
        f"Commission (Kentucky Public Protection Cabinet).\n\n"
        f"Why my background fits {title}: {track_narrative} "
        f"At Great Crossing High School, I independently built our district's first Film Studies program "
        f"from scratch—designing the complete curriculum, sequenced units, original readings, and assessments—and "
        f"expanded it by four additional sections now adopted by four educators. I also prototype original "
        f"interactive web learning tools (HTML/JS/Firebase) and use learner performance data to refine materials.\n\n"
        f"In parallel with the Commission, I progressed from bout assistant to official timekeeper and licensed "
        f"MMA/boxing judge (~750 bouts, including UFC Louisville and LFA 235) to Program Coordinator. I serve as "
        f"the sole on-site state representative across Kentucky, administering state licensing through secure "
        f"back-office systems, auditing compliance checklists, supervising officials, and coordinating stakeholders "
        f"all week to deliver error-free operations.\n\n"
        f"I would welcome the opportunity to bring this blend of curriculum design, adult enablement, and "
        f"structured operational execution to {employer}. Thank you for your time and consideration.\n\n"
        f"Sincerely,\n{CANDIDATE_NAME}\n{_contact_header_line(settings)}"
    )

    if ask_items:
        q_lines = "\n".join(f"- {item}" for item in ask_items)
        clarifying_email = (
            f"Subject: Quick question regarding {title} at {employer}\n\n"
            f"Hello {employer} Recruiting Team,\n\n"
            f"I recently applied (or am preparing my application) for the {title} role and am very excited "
            f"about the opportunity to contribute my curriculum design, program leadership, and state regulatory "
            f"operations experience. Before we connect, could you briefly clarify a couple of logistics?\n\n"
            f"{q_lines}\n\n"
            f"Thank you so much for your time—I look forward to speaking with you!\n\n"
            f"Best regards,\n{CANDIDATE_NAME}\n{_contact_header_line(settings)}"
        )
    else:
        clarifying_email = (
            f"Subject: Following up on my application — {title} ({CANDIDATE_NAME})\n\n"
            f"Hello {employer} Recruiting Team,\n\n"
            f"I recently submitted my application for the {title} position and wanted to express my enthusiasm "
            f"for {employer}'s mission. {track_narrative}\n\n"
            f"I would be glad to share examples of the district curriculum and interactive learning prototypes "
            f"I built from scratch. Thank you for your time and consideration.\n\n"
            f"Best regards,\n{CANDIDATE_NAME}\n{_contact_header_line(settings)}"
        )

    plain_resume = render_ats_safe_resume_text(ordered_exp, settings=settings)
    _assert_zero_forbidden_claims(plain_resume + "\n" + cover_letter + "\n" + clarifying_email)

    return {
        "employer": employer,
        "title": title,
        "track_id": track_id,
        "tailored_highlights": tailored_highlights,
        "cover_letter": cover_letter,
        "clarifying_email": clarifying_email,
        "ats_resume_text": plain_resume,
        "ordered_experience": ordered_exp,
    }


def render_ats_safe_resume_text(
    ordered_experience=None,
    settings: Settings | None = None,
) -> str:
    """Render a strictly linear, single-column ATS-safe plain-text resume."""
    exp_list = ordered_experience or EXPERIENCE
    lines = [
        CANDIDATE_NAME.upper(),
        CANDIDATE_HEADLINE,
        _contact_header_line(settings),
        "",
        "PROFESSIONAL SUMMARY",
        CANDIDATE_SUMMARY,
        "",
        "PROFESSIONAL EXPERIENCE",
    ]
    for entry in exp_list:
        org_header = (
            f"{entry.organization} — {entry.sub_organization}"
            if entry.sub_organization
            else entry.organization
        )
        lines.append(f"{entry.title}")
        lines.append(f"{org_header} | {entry.location} | {entry.dates}")
        for b in entry.bullets:
            lines.append(f"- {b}")
        lines.append("")

    lines.append("EDUCATION & CREDENTIALS")
    for ed in EDUCATION:
        lines.append(f"- {ed['credential']} — {ed['institution']} ({ed['status']})")
    lines.append("")

    lines.append("SKILLS & PROFICIENCIES")
    for k, v in SKILLS.items():
        lines.append(f"- {k}: {v}")

    text = "\n".join(lines).strip() + "\n"
    _assert_zero_forbidden_claims(text)
    return text


def export_ats_safe_resume_pdf(
    output_path: Path,
    ordered_experience=None,
    settings: Settings | None = None,
) -> Path:
    """Export a single-column linear-flow ATS-safe PDF (ZERO multi-column tables/frames)."""
    exp_list = ordered_experience or EXPERIENCE
    output_path.parent.mkdir(parents=True, exist_ok=True)

    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=letter,
        leftMargin=0.65 * inch,
        rightMargin=0.65 * inch,
        topMargin=0.6 * inch,
        bottomMargin=0.6 * inch,
        title=f"{CANDIDATE_NAME} - Resume (ATS Single-Column)",
        author=CANDIDATE_NAME,
    )
    styles = getSampleStyleSheet()
    name_style = ParagraphStyle("Name", parent=styles["Heading1"], fontName="Helvetica-Bold", fontSize=16, spaceAfter=2)
    sub_style = ParagraphStyle("Sub", parent=styles["Normal"], fontName="Helvetica", fontSize=9.5, spaceAfter=4)
    sec_style = ParagraphStyle("Sec", parent=styles["Heading2"], fontName="Helvetica-Bold", fontSize=11, spaceBefore=8, spaceAfter=3)
    role_style = ParagraphStyle("Role", parent=styles["Normal"], fontName="Helvetica-Bold", fontSize=10, spaceBefore=4, spaceAfter=1)
    org_style = ParagraphStyle("Org", parent=styles["Normal"], fontName="Helvetica-Oblique", fontSize=9.2, spaceAfter=2)
    body_style = ParagraphStyle("Body", parent=styles["Normal"], fontName="Helvetica", fontSize=9.3, leading=12.5, spaceAfter=2)
    bullet_style = ParagraphStyle("Bullet", parent=body_style, leftIndent=12, firstLineIndent=-8, spaceAfter=2)

    story: list[Any] = [
        Paragraph(CANDIDATE_NAME, name_style),
        Paragraph(CANDIDATE_HEADLINE, sub_style),
        Paragraph(_contact_header_line(settings), sub_style),
        HRFlowable(width="100%", thickness=0.75, spaceBefore=2, spaceAfter=6),
        Paragraph("PROFESSIONAL SUMMARY", sec_style),
        Paragraph(CANDIDATE_SUMMARY, body_style),
        Paragraph("PROFESSIONAL EXPERIENCE", sec_style),
    ]

    for entry in exp_list:
        org_header = (
            f"{entry.organization} — {entry.sub_organization}"
            if entry.sub_organization
            else entry.organization
        )
        story.append(Paragraph(entry.title, role_style))
        story.append(Paragraph(f"{org_header} | {entry.location} | {entry.dates}", org_style))
        for b in entry.bullets:
            story.append(Paragraph(f"• {b}", bullet_style))

    story.append(Paragraph("EDUCATION & CREDENTIALS", sec_style))
    for ed in EDUCATION:
        story.append(
            Paragraph(f"<b>{ed['credential']}</b> — {ed['institution']} ({ed['status']})", body_style)
        )

    story.append(Paragraph("SKILLS & PROFICIENCIES", sec_style))
    for k, v in SKILLS.items():
        story.append(Paragraph(f"<b>{k}:</b> {v}", body_style))

    doc.build(story)
    return output_path


def export_ats_safe_resume_docx(
    output_path: Path,
    ordered_experience=None,
    settings: Settings | None = None,
) -> Path:
    """Export a clean single-column ATS-safe DOCX with zero tables or columns."""
    exp_list = ordered_experience or EXPERIENCE
    output_path.parent.mkdir(parents=True, exist_ok=True)
    doc = Document()

    for section in doc.sections:
        section.top_margin = Inches(0.6)
        section.bottom_margin = Inches(0.6)
        section.left_margin = Inches(0.7)
        section.right_margin = Inches(0.7)

    p_name = doc.add_paragraph()
    r_name = p_name.add_run(CANDIDATE_NAME)
    r_name.bold = True
    r_name.font.size = Pt(16)

    p_head = doc.add_paragraph(f"{CANDIDATE_HEADLINE}\n{_contact_header_line(settings)}")
    p_head.paragraph_format.space_after = Pt(6)

    doc.add_heading("PROFESSIONAL SUMMARY", level=2)
    doc.add_paragraph(CANDIDATE_SUMMARY)

    doc.add_heading("PROFESSIONAL EXPERIENCE", level=2)
    for entry in exp_list:
        org_header = (
            f"{entry.organization} — {entry.sub_organization}"
            if entry.sub_organization
            else entry.organization
        )
        p_role = doc.add_paragraph()
        r_role = p_role.add_run(entry.title)
        r_role.bold = True
        p_role.add_run(f"\n{org_header} | {entry.location} | {entry.dates}")
        for b in entry.bullets:
            doc.add_paragraph(b, style="List Bullet")

    doc.add_heading("EDUCATION & CREDENTIALS", level=2)
    for ed in EDUCATION:
        doc.add_paragraph(f"{ed['credential']} — {ed['institution']} ({ed['status']})", style="List Bullet")

    doc.add_heading("SKILLS & PROFICIENCIES", level=2)
    for k, v in SKILLS.items():
        p_sk = doc.add_paragraph()
        r_k = p_sk.add_run(f"{k}: ")
        r_k.bold = True
        p_sk.add_run(v)

    doc.save(str(output_path))
    return output_path


def generate_full_application_package(
    conn,
    posting_id: str,
    settings: Settings,
) -> dict[str, Any]:
    """Generate and persist an ATS-safe single-column application package (PDF, DOCX, TXT, cover, email)."""
    row = conn.execute(
        """
        SELECT p.posting_id, p.raw_employer_name, p.title, p.url, p.apply_url,
               e.track_id, e.ask_at_first_contact_json, e.ev_score
        FROM postings p
        JOIN evaluations e ON e.posting_id = p.posting_id
        WHERE p.posting_id = ?
        """,
        (posting_id,),
    ).fetchone()
    if not row:
        raise KeyError(f"Posting not found: {posting_id}")

    posting_dict = dict(row)
    eval_dict = {
        "track_id": row["track_id"],
        "ask_at_first_contact": json.loads(row["ask_at_first_contact_json"] or "[]"),
    }
    prep = build_application_prep_content(posting_dict, eval_dict, settings=settings)

    pkg_dir = settings.exports_dir / f"pkg_{posting_id}"
    pkg_dir.mkdir(parents=True, exist_ok=True)
    pdf_path = export_ats_safe_resume_pdf(
        pkg_dir / "Robert_Cedric_Jude_Resume_ATS.pdf",
        ordered_experience=prep["ordered_experience"],
        settings=settings,
    )
    docx_path = export_ats_safe_resume_docx(
        pkg_dir / "Robert_Cedric_Jude_Resume_ATS.docx",
        ordered_experience=prep["ordered_experience"],
        settings=settings,
    )
    txt_path = pkg_dir / "Robert_Cedric_Jude_Resume_ATS.txt"
    txt_path.write_text(prep["ats_resume_text"], encoding="utf-8")
    cover_path = pkg_dir / "cover_letter.txt"
    cover_path.write_text(prep["cover_letter"], encoding="utf-8")
    email_path = pkg_dir / "first_contact_email.txt"
    email_path.write_text(prep["clarifying_email"], encoding="utf-8")

    artifacts = {
        "pdf": str(pdf_path),
        "docx": str(docx_path),
        "txt": str(txt_path),
        "cover_letter": str(cover_path),
        "first_contact_email": str(email_path),
    }

    conn.execute(
        """
        INSERT INTO applications (posting_id, status, updated_at, prep_artifacts_json)
        VALUES (?, 'draft', ?, ?)
        ON CONFLICT(posting_id) DO UPDATE SET
            updated_at = excluded.updated_at,
            prep_artifacts_json = excluded.prep_artifacts_json
        """,
        (posting_id, utc_now_iso(), json.dumps(artifacts)),
    )
    conn.commit()
    return {
        "posting_id": posting_id,
        "employer": prep["employer"],
        "title": prep["title"],
        "track_id": prep["track_id"],
        "tailored_highlights": prep["tailored_highlights"],
        "cover_letter": prep["cover_letter"],
        "clarifying_email": prep["clarifying_email"],
        "ats_resume_text": prep["ats_resume_text"],
        "artifacts": artifacts,
    }


DEFAULT_SUBMITTED_APPS_PATH = Path(__file__).resolve().parent.parent / "config" / "submitted_applications.yaml"


def seed_confirmed_applications(conn, seed_path: Path | None = None) -> int:
    """Idempotently seed verified submitted applications from config/submitted_applications.yaml.

    Never duplicates existing records and never overwrites user-updated outcome stages or notes.
    """
    path = seed_path or DEFAULT_SUBMITTED_APPS_PATH
    if not path.exists():
        return 0
    raw = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    entries = raw.get("applications") if isinstance(raw, dict) else []
    if not isinstance(entries, list):
        return 0

    inserted = 0
    for item in entries:
        employer = str(item.get("employer", "")).strip()
        title = str(item.get("title", "")).strip()
        if not employer or not title:
            continue
        applied_at = str(item.get("applied_at") or utc_now_iso()).strip()
        status = str(item.get("status") or "applied").strip()
        if status not in VALID_OUTCOMES:
            status = "applied"
        notes = str(item.get("notes") or "").strip()
        platform = str(item.get("platform") or "").strip()
        url = str(item.get("url") or "https://example.com").strip()
        rationale = str(item.get("rationale") or "").strip() or (
            f"Submitted via {platform}." if platform else "Confirmed submitted application."
        )

        pid = "seed_app_" + hashlib.sha256(f"{employer.lower()}|{title.lower()}|{applied_at}".encode()).hexdigest()[:12]
        src_key = f"submitted_seed:{pid}"
        clean_text = (
            f"{title} at {employer}. Confirmed submitted application ({notes or applied_at}). "
            f"Tracked in Project ASCEND 2 for closed-loop response and interview analytics."
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO postings (
                posting_id, source_key, dedupe_key, raw_employer_name, title,
                location_raw, url, apply_url, source_type, is_lead_only,
                posted_at, posted_at_source, discovered_at, updated_at,
                clean_text, structured_meta_json, status
            ) VALUES (?, ?, ?, ?, ?, 'Remote - US', ?, ?, 'manual', 0, ?, 'submitted_log', ?, ?, ?, '{}', 'closed')
            """,
            (pid, src_key, f"{employer.lower()}::{title.lower()}", employer, title, url, url, applied_at, applied_at, applied_at, clean_text),
        )
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO applications (
                posting_id, status, applied_at, updated_at, notes, rationale
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (pid, status, applied_at, applied_at, notes, rationale),
        )
        if cur.rowcount > 0:
            inserted += 1
        elif rationale:
            # Upgrade placeholder rationale on previously seeded rows without touching stage/notes
            conn.execute(
                """
                UPDATE applications
                SET rationale = ?
                WHERE posting_id = ?
                  AND (rationale = '' OR rationale LIKE 'Submitted via %' OR rationale = 'Confirmed submitted application.')
                """,
                (rationale, pid),
            )
    conn.commit()
    return inserted


def derive_search_rationale(conn) -> dict[str, Any]:
    """Synthesize a plain-English search rationale directly from tracked submitted applications."""
    rows = conn.execute(
        """
        SELECT p.raw_employer_name AS employer, p.title, a.status, a.rationale
        FROM applications a
        JOIN postings p ON p.posting_id = a.posting_id
        ORDER BY COALESCE(a.applied_at, a.updated_at) DESC
        """
    ).fetchall()

    archetype_specs = [
        (
            "curriculum_id_pl",
            "Curriculum, Instructional Design & Professional Learning Operations",
            "Building learning programs, training academies, faculty development, and educator-facing professional learning at scale (adults & institutions, never K-12 classroom teaching).",
            ("instructional", "curriculum", "professional learning", "professional development", "educational developer", "academy", "training"),
            ["Instructional Designer", "Educational Developer", "Professional Learning Lead/Specialist", "Learning Operations", "Academy Curriculum Designer"],
        ),
        (
            "edtech_product_impl",
            "EdTech Product, Solutions & Platform Implementation",
            "Bridging real school/assessment fluency with digital product strategy, learning analytics, and structured EdTech platform rollout.",
            ("product management", "outcomes technology", "solution architect", "implementation", "product support", "cambium", "schoolinks", "pearson"),
            ["EdTech Product Manager / Specialist", "Solution Architect", "Implementation Manager", "Learning Analytics / Outcomes Tech"],
        ),
        (
            "program_pmo_ops",
            "Institutional Program Management, PMO & People/Operations Leadership",
            "Owning multi-stakeholder programs, higher-ed student mobility/activation initiatives, PMO execution, and adult workforce/people leadership.",
            ("program manager", "program management", "pmo", "project manager", "director, student", "people and culture", "operations"),
            ["Program Manager (Higher Ed / Credit Mobility)", "Director of Student/Education Programs", "PMO / Project Manager", "People & Culture Partner"],
        ),
        (
            "district_partnerships",
            "Consultative District & Nonprofit Partnerships (Non-Sales, Non-Support)",
            "Advising superintendents, school districts, and education nonprofits on strategic adoption—explicitly excluding Customer Success ticket queues and cold quota sales.",
            ("district partnership", "partner success"),
            ["School District Partnership Lead", "Institutional Partner Success Manager (Nonprofit/EdTech)"],
        ),
    ]

    buckets: dict[str, list[str]] = {spec[0]: [] for spec in archetype_specs}
    for r in rows:
        emp = str(r["employer"] or "").strip()
        title = str(r["title"] or "").strip()
        hay = f"{emp} {title}".lower()
        matched_key = None
        for key, _name, _why, kws, _signals in archetype_specs:
            if any(kw in hay for kw in kws):
                matched_key = key
                break
        if matched_key is None:
            matched_key = "program_pmo_ops"
        buckets[matched_key].append(f"{emp} — {title}")

    archetypes: list[dict[str, Any]] = []
    for key, name, why, _kws, signals in archetype_specs:
        examples = buckets[key]
        archetypes.append(
            {
                "id": key,
                "name": name,
                "count": len(examples),
                "why": why,
                "examples": examples[:4],
                "search_signals": signals,
            }
        )
    archetypes.sort(key=lambda x: -x["count"])

    total = len(rows)
    return {
        "total_analyzed": total,
        "thesis": (
            f"Across {total} submitted applications, you are targeting mid-to-senior remote (or Central KY) "
            "builder and operator roles where education, curriculum, and public-sector operations meet "
            "technology and program delivery—specifically Instructional Design & Professional Learning Ops, "
            "EdTech Product & Implementation, Institutional Program/PMO Leadership, and Consultative District Partnerships."
        ),
        "exclusions_applied": [
            "No Customer Success Manager (CSM) or customer-service/support-queue roles (even at EdTech companies)",
            "No K-12 classroom teaching or campus-bound school roles",
            "No cold quota sales, RevOps, BizOps, or GTM sales enablement",
            "No clinical healthcare, banking/lending, insurance, or mandatory PhD/JD/CS-degree gates",
        ],
        "archetypes": archetypes,
    }
