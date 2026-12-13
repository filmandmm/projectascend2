# Project ASCEND 2

**Expected-Value Career Intelligence Engine** — built cleanly from first principles to maximize real interviews per hour (target: **5–10 strong, fresh, approval-ready applications/week**).

## Core Architecture (AEGIS Single-Owner Modules)
- **Hard Deterministic Exclusions + 3-State EV Ranker (`ascend2/policy.py`, `ascend2/rank.py`, `config/policy.yaml`):**
  - Confirmed `FAIL` (compensation below `$72k` private / `$75k` KY public, explicit remote negation outside Central KY, excluded domain or university medical/nursing sub-unit, K-12 classroom, cold quota sales, hard credential disqualifier) -> immediate non-overridable reject.
  - Legitimate employer omission (`UNKNOWN` pay or unenumerated US-remote states) -> lowers EV proportionally via empirical priors and displays honestly as **"Ask at first contact"** pills instead of collapsing `Apply Now` to empty.
- **Quote-Verified Decoupled Extraction (`ascend2/extract.py`):** Extracts structured `PostingFacts` once per posting with deterministic verbatim substring quote verification (`verify_evidence_quotes`). Hallucinated quotes are rejected and nulled before reaching policy.
- **Honest Freshness & Polite 6-Track Coverage (`ascend2/coverage.py`, `config/universe.yaml`):** Strictly separates `posted_at` (never copies `discovered_at` or Greenhouse `updated_at`), hides `>30d` stale roles by default, and respects rate limits / fail-closed `403`/`429`.
- **Weekly Measurement & Shadow Policy Diff (`ascend2/measure.py`):** 2-click stratified ~30-job weekly labeling, Precision & False-Negative / Hide-Rate tracking by rule, and pre-release `ascend2 policy diff` / interactive UI Shadow Diff Sandbox.
- **ATS-Safe Single-Column Application Studio (`ascend2/outcomes.py`):** Generates single-column linear-order PDF, DOCX, and TXT resumes (preventing ATS column scrambling), tailored cover letters, and first-contact clarifying emails strictly from verified candidate facts.
- **Interactive Responsive Dashboard (`ascend2/web/app.py`):** 4-view desktop & mobile Command Center (`Apply Now`, `Tracker & Outcomes`, `Calibrate`, `Coverage & Health`) with Tailscale `ASCEND_ALLOWED_LOGINS` privacy guard on default port `8766`.

## Quick Start
```bash
pip install -r requirements.txt
ruff check .
pytest -v
python -m ascend2 serve --port 8766
```

See [docs/WINDOWS_INSTALL.md](docs/WINDOWS_INSTALL.md), [docs/CLOUD_DEPLOY.md](docs/CLOUD_DEPLOY.md), [docs/ADRS.md](docs/ADRS.md), [docs/GOLDEN_PATHS.json](docs/GOLDEN_PATHS.json), and [docs/CEDRIC_JUDGMENT.md](docs/CEDRIC_JUDGMENT.md).
