"""Decoupled extraction-accuracy benchmark & verbatim quote verification proofs."""

from __future__ import annotations

from pathlib import Path

from ascend2.extract import (
    build_source_corpus,
    extract_facts_deterministic,
    merge_llm_extraction_with_quote_verification,
    verify_evidence_quotes,
)
from ascend2.measure import run_extraction_accuracy_benchmark

CORPUS_PATH = Path(__file__).parent / "calibration_corpus.json"


def test_decoupled_extraction_accuracy_benchmark():
    report = run_extraction_accuracy_benchmark(CORPUS_PATH)
    assert report["cases_evaluated"] >= 15
    assert report["mismatches"] == [], f"Extraction mismatches: {report['mismatches']}"
    assert report["overall_field_accuracy"] == 1.0
    assert report["quote_verification_rate"] == 1.0


def test_hallucinated_llm_quote_is_deterministically_rejected_and_nulled():
    posting = {
        "raw_employer_name": "Amplify",
        "title": "Curriculum Specialist",
        "location_raw": "Remote - US",
        "posted_at": "2026-12-09T10:00:00Z",
        "clean_text": (
            "Amplify seeks a full-time permanent Curriculum Specialist to design adult professional "
            "learning modules and standards-aligned instructional units. Remote - US. Competitive benefits."
        ),
    }
    baseline = extract_facts_deterministic(posting)
    assert baseline.pay_max is None

    source_corpus = build_source_corpus(
        posting["title"], posting["raw_employer_name"], posting["location_raw"], posting["clean_text"]
    )
    # Simulate an LLM hallucinating a salary and fabricated quote not present in source_corpus
    hallucinated_llm = {
        "pay_min": 120000,
        "pay_max": 140000,
        "pay_period": "annual",
        "evidence_quotes": {
            "compensation": "Base salary is $120,000 - $140,000 annually",
        },
    }
    merged = merge_llm_extraction_with_quote_verification(baseline, hallucinated_llm, source_corpus)
    assert merged.pay_min is None
    assert merged.pay_max is None
    assert "compensation" not in merged.evidence_quotes
    assert "llm:compensation" in merged.rejected_quotes


def test_verify_evidence_quotes_nulls_unverified_field():
    posting = {
        "raw_employer_name": "CommonLit",
        "title": "Project Manager",
        "location_raw": "Remote",
        "clean_text": "CommonLit seeks a full-time Project Manager for curriculum adoption rollouts.",
    }
    facts = extract_facts_deterministic(posting)
    facts.pay_min = 95000.0
    facts.pay_max = 110000.0
    facts.pay_period = "annual"
    facts.evidence_quotes["compensation"] = "FAKE QUOTE $95,000 - $110,000"

    verified = verify_evidence_quotes(facts, posting["clean_text"], strict_null_unverified=True)
    assert verified.pay_min is None
    assert verified.pay_max is None
    assert "compensation" in verified.rejected_quotes


def test_long_distance_salary_sentence_from_feedback():
    """Directly prevents the v1 40-char lookback bug documented in mistakestoavoid.txt."""
    posting = {
        "raw_employer_name": "Civic Alliance",
        "title": "Development Operations Manager",
        "location_raw": "Remote - US",
        "clean_text": (
            "Civic Alliance is hiring a full-time permanent Development Operations Manager to coordinate "
            "programs and workflows across partner organizations. Fully remote across all 50 states. "
            "The base salary for the Development Operations Manager starts at $110K/year with full benefits."
        ),
    }
    facts = extract_facts_deterministic(posting)
    assert facts.pay_min == 110000.0
    assert facts.pay_max == 110000.0
    assert facts.pay_period == "annual"
    assert "$110K/year" in facts.evidence_quotes["compensation"]


def test_greenhouse_escaped_html_sales_department_and_non_us_guards():
    """Regression proofs from live ATS smoke audit."""
    from ascend2.extract import html_to_clean_text
    from ascend2.policy import load_policy
    from ascend2.rank import evaluate_and_rank_posting

    # 1. Greenhouse HTML-entity-escaped content is cleanly unescaped & stripped
    clean = html_to_clean_text("&lt;p&gt;Salary Range: $85,000 - $95,000/year&lt;/p&gt;")
    assert "<p>" not in clean and "&lt;" not in clean
    assert "$85,000 - $95,000/year" in clean

    pol = load_policy()

    # 2. Commercial Sales Consultant / Account Director rejected as COLD_SALES
    sales_posting = {
        "raw_employer_name": "IXL Learning",
        "title": "Curriculum Sales Consultant, Chicago",
        "location_raw": "Chicago, IL",
        "posted_at": "2026-12-08T10:00:00Z",
        "structured_meta": {"department": "Sales & Account Management"},
        "clean_text": "IXL Learning is seeking a Curriculum Sales Consultant to join our sales team and drive regional sales growth across Illinois districts. Base salary: $85,000 - $105,000." * 4,
    }
    dec_sales = evaluate_and_rank_posting("live_reg_sales", extract_facts_deterministic(sales_posting), pol)
    assert dec_sales.hard_excluded is True
    assert "COLD_SALES" in dec_sales.exclusion_codes

    # 3. Non-US country location (e.g. India / Canada / UK) rejected as KY_EXCLUDED
    intl_posting = {
        "raw_employer_name": "Handshake",
        "title": "Strategic Projects Lead",
        "location_raw": "India",
        "posted_at": "2026-12-08T10:00:00Z",
        "clean_text": "Handshake seeks a full-time Strategic Projects Lead working with distributed remote teams globally. Competitive compensation." * 6,
    }
    dec_intl = evaluate_and_rank_posting("live_reg_intl", extract_facts_deterministic(intl_posting), pol)
    assert dec_intl.hard_excluded is True
    assert "KY_EXCLUDED" in dec_intl.exclusion_codes

    # 4. Distant US city without 'Remote' in location_raw not fooled by bare 'remote' word in body
    sf_posting = {
        "raw_employer_name": "Stellic",
        "title": "Implementation Manager",
        "location_raw": "San Mateo, CA",
        "posted_at": "2026-12-08T10:00:00Z",
        "clean_text": "Stellic partners with universities. You will collaborate with remote clients across higher education from our headquarters. Salary Range: $100,000 - $120,000/year." * 5,
    }
    dec_sf = evaluate_and_rank_posting("live_reg_sf", extract_facts_deterministic(sf_posting), pol)
    assert dec_sf.hard_excluded is True
    assert "REMOTE_NEGATED_ONSITE" in dec_sf.exclusion_codes

    # 5. Uncomma'd 6-digit annual salary ($145000 - $185000/year) parses as annual, never $145/hr
    uncomma_facts = extract_facts_deterministic(
        {
            "raw_employer_name": "CivicWorks",
            "title": "Program Manager",
            "location_raw": "Remote - US",
            "clean_text": "CivicWorks seeks a full-time remote Program Manager. Salary Range: $115000 - $135000/year." * 5,
        }
    )
    assert uncomma_facts.pay_min == 115000.0
    assert uncomma_facts.pay_max == 135000.0
    assert uncomma_facts.pay_period == "annual"


def test_workday_on_campus_medical_center_dean_and_title_remote_guards():
    """Regression proofs from live Workday CXS board audit."""
    from ascend2.policy import load_policy
    from ascend2.rank import evaluate_and_rank_posting

    pol = load_policy()

    # 1. Workday On-Campus Work outside KY is hard-excluded
    on_campus = {
        "raw_employer_name": "Oregon State Ecampus",
        "title": "Power Systems Manager",
        "location_raw": "Newport (Campus)",
        "structured_meta": {"remoteType": "On-Campus Work", "employmentType": "Full time"},
        "clean_text": "Remote Type - On-Campus Work. Lead university facilities power systems operations on campus." * 6,
    }
    dec_oc = evaluate_and_rank_posting("wd_on_campus", extract_facts_deterministic(on_campus), pol)
    assert dec_oc.hard_excluded is True
    assert "REMOTE_NEGATED_ONSITE" in dec_oc.exclusion_codes

    # 2. University Medical Center / Disease Group sub-unit is hard-excluded
    med_center = {
        "raw_employer_name": "Georgetown University",
        "title": "Disease Group Project Coordinator 1",
        "location_raw": "Medical Center",
        "structured_meta": {"remoteType": "Remote", "employmentType": "Full time"},
        "clean_text": "Remote Type - Remote. Coordinate clinical oncology disease group studies across the medical center." * 6,
    }
    dec_mc = evaluate_and_rank_posting("wd_med_center", extract_facts_deterministic(med_center), pol)
    assert dec_mc.hard_excluded is True
    assert "SUBUNIT_EXCLUDED" in dec_mc.exclusion_codes or "DOMAIN_EXCLUDED" in dec_mc.exclusion_codes

    # 3. Executive Dean in Valencia (Spain) is hard-excluded on both geo and executive dean credential
    dean = {
        "raw_employer_name": "Berklee College of Music",
        "title": "Dean of Academic Affairs",
        "location_raw": "Berklee Valencia",
        "structured_meta": {"employmentType": "Full time"},
        "clean_text": "Serve as Dean of Academic Affairs overseeing graduate programs at the Valencia campus." * 6,
    }
    dec_dean = evaluate_and_rank_posting("wd_dean", extract_facts_deterministic(dean), pol)
    assert dec_dean.hard_excluded is True
    assert "KY_EXCLUDED" in dec_dean.exclusion_codes

    # 4. Workday posting with '(Remote) US' in title stays remote even when Workday HQ city is in location_raw
    cengage = {
        "raw_employer_name": "Cengage Group",
        "title": "Curriculum Implementation Manager (Remote) US",
        "location_raw": "Cleveland, OH, USA",
        "posted_at": "2026-12-08T00:00:00Z",
        "structured_meta": {"employmentType": "Full time"},
        "clean_text": (
            "At Cengage Group we empower educators and learners across higher education institutions nationwide. "
            "As a Curriculum Implementation Manager working remotely across the United States, you will partner directly "
            "with academic departments, instructional designers, and faculty leaders to drive curriculum adoption, "
            "digital courseware rollout, instructional training, and ongoing institutional success. "
            "This is a full-time permanent remote role with competitive benefits, salary range $82,000 - $96,000/year, "
            "and cross-functional collaboration across product, implementation, and faculty development teams."
        ),
    }
    dec_cg = evaluate_and_rank_posting("wd_cengage_remote", extract_facts_deterministic(cengage, segment_hint="edtech_curriculum_assessment"), pol)
    assert dec_cg.hard_excluded is False
    assert dec_cg.bucket == "apply_now"


def test_business_saas_fintech_and_ml_research_exclusions():
    """Cedric taste calibration: exclude B2B SaaS BizOps/RevOps/Enterprise CSM, consumer fintech, and ML research."""
    from ascend2.policy import load_policy
    from ascend2.rank import evaluate_and_rank_posting

    pol = load_policy()
    prose = (
        "This full-time remote US role collaborates across distributed teams with competitive compensation "
        "of $110,000 - $135,000/year, comprehensive benefits, and clear ownership of deliverables across stakeholders."
    )
    negatives = [
        ("Rocket Money", "Business Operations Manager - Deposit Products", "BANKING_OR_SALES"),
        ("CoderPad", "Enterprise Customer Success Manager", "CUSTOMER_SERVICE_FACING"),
        ("GoGuardian", "Customer Success Manager - Foundation - East", "CUSTOMER_SERVICE_FACING"),
        ("Committee for Children", "Senior Client Success Manager", "CUSTOMER_SERVICE_FACING"),
        ("ClearGov", "Associate Customer Success Manager", "CUSTOMER_SERVICE_FACING"),
        ("Lighthouse", "Project Manager, Client Services", "CUSTOMER_SERVICE_FACING"),
        ("Instructure", "Customer Support Specialist", "CUSTOMER_SERVICE_FACING"),
        ("1mind", "GTM Enablement Program Manager", "COLD_SALES"),
        ("Skillsoft", "Commercial Operations Manager", "COLD_SALES"),
        ("Committee for Children", "Senior Revenue Operations Manager", "COLD_SALES"),
        ("Prime Intellect", "Applied Researcher - Continual Learning", "HARD_CREDENTIAL_DISQUALIFIER"),
    ]
    for emp, title, _ in negatives:
        facts = extract_facts_deterministic(
            {
                "raw_employer_name": emp,
                "title": title,
                "location_raw": "Remote - USA",
                "posted_at": "2026-12-09T00:00:00Z",
                "clean_text": f"{emp} is hiring a {title}. {prose}",
            },
            segment_hint="edtech_curriculum_assessment" if emp in {"GoGuardian", "Committee for Children", "Instructure"} else "",
        )
        dec = evaluate_and_rank_posting(f"neg_{emp}_{title}", facts, pol)
        assert dec.hard_excluded is True, f"Expected hard exclusion for {emp} — {title}, got {dec.bucket}"

    # Contrast: Curriculum/Training Customer Education & Institutional Partner Success stay Apply Now
    edu_training = extract_facts_deterministic(
        {
            "raw_employer_name": "Edmentum",
            "title": "Customer Education Manager (Remote)",
            "location_raw": "Remote - US",
            "posted_at": "2026-12-08T00:00:00Z",
            "clean_text": (
                "Edmentum is a national EdTech curriculum and assessment organization supporting K-12 educators. "
                "As a full-time permanent remote Customer Education Manager, you will design scalable instructional "
                "training academies, author digital learning curricula, lead adult professional learning workshops, "
                "and evaluate educator learning outcomes across school districts. "
                "Salary Range: $85,000 - $105,000/year with comprehensive benefits and flexible remote work."
            ),
        },
        segment_hint="edtech_curriculum_assessment",
    )
    dec_edu = evaluate_and_rank_posting("pos_edu_training", edu_training, pol)
    assert dec_edu.hard_excluded is False
    assert dec_edu.bucket == "apply_now"
