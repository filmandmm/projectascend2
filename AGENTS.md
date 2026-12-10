# AGENTS.md — Project ASCEND 2 Engineering Directive

Project ASCEND 2 maximizes real interviews per hour of Robert Cedric Jude's time (target: 5–10 strong, fresh, approval-ready applications/week) by combining **deterministic hard exclusions** for confirmed dealbreakers with a **3-state Expected Value (EV) ranker** under uncertainty, **quote-verified structured extraction** decoupled from a **declarative plain-text policy table**, **built-in weekly measurement & shadow-mode diffing**, **polite home-PC coverage**, and **closed-loop outcome learning**.

## Non-Negotiable Operational Limits
1. **Zero paid APIs or paid scraping dependencies.** Free tiers and polite public endpoints only.
2. **Never bypass site blocks, Cloudflare, or robots.txt.** Behave as a polite ordinary visitor; fail closed as `blocked` cleanly on 403/429.
3. **Never submit an application to an employer automatically.** Every submission requires explicit human approval.
4. **Zero fabricated facts.** Every candidate claim comes strictly from `ascend2/profile.py` (verified record). Never claim clinical/FDA/hospital/banking experience, PhD, JD, PMP, direct reports, or fluent Spanish.
5. **Zero committed secrets or PII.** Personal email, phone, and API keys live ONLY in local gitignored `keys/ascend.env`. `logs/status_snapshot.json` must remain 100% PII/secret-free.

## AEGIS Single Canonical Owners (See `docs/GOLDEN_PATHS.json`)
Never duplicate logic across modules. Every concept has one canonical owner:
- `ascend2/config.py` — Runtime configuration & local `.env` loading
- `ascend2/profile.py` — Verified candidate record, 6 target tracks, epistemic non-claims
- `ascend2/storage.py` — Compact indexed WAL SQLite schema, online backup & verified restore
- `ascend2/extract.py` — `PostingFacts` structured extraction + verbatim quote verifier + optional free-tier LLM reader
- `ascend2/policy.py` — Declarative policy loader (`config/policy.yaml`), hard exclusions, 3-state condition evaluator (`PASS`/`FAIL`/`UNKNOWN`)
- `ascend2/rank.py` — Transparent EV ranker, empirical base-rate uncertainty discounting, freshness multiplier
- `ascend2/measure.py` — Weekly stratified sampling, Precision / False-Negative metrics, `policy diff` & shadow compare, extraction benchmark
- `ascend2/coverage.py` — Employer universe (`config/universe.yaml`), polite ATS/board collectors, bounded lead resolution, budgeted research sessions
- `ascend2/outcomes.py` — Application tracker, north-star KPIs, empirical base-rate updates, ATS-safe single-column PDF/DOCX/TXT export
- `ascend2/visibility.py` — Daily sanitized `logs/status_snapshot.json` & `logs/research_health.json`
- `ascend2/web/app.py` — Responsive desktop/mobile dashboard + Tailscale `ASCEND_ALLOWED_LOGINS` guard

## Required Checks Before Any Commit
1. `ruff check .`
2. `pytest` (must pass with 0 skipped tests, 0% calibration false positives, 100% calibration positive recall, and all mutation/property/fuzz/E2E proofs green).
3. Run `python -m ascend2 policy diff` before changing `config/policy.yaml`.
4. Never weaken invariants or add `pytest.mark.skip` to pass CI.
