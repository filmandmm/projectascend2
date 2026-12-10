# Architecture Decision Records (ADRs) — Project ASCEND 2

## ADR-001: Single Canonical Owner per Concept (AEGIS)
- **Context:** ASCEND v1 accumulated 61 overlapping regex patches across `eligibility.py`, `directives.py`, `salary.py`, `visibility.py`, and `adapters.py`, creating silent contradictions and 50-minute re-scores.
- **Decision:** Every concept has exactly one owning module registered in `docs/GOLDEN_PATHS.json`: `config`, `profile`, `storage`, `extract`, `policy`, `rank`, `measure`, `coverage`, `outcomes`, `visibility`, and `web`.
- **Consequence:** Policy rules never inspect raw HTML; extraction never makes career decisions; ranking never overrides a hard `FAIL`.

## ADR-002: Replace Binary Gatekeeper (`unknown = no`) with Hard Exclusions + 3-State EV Ranking
- **Context:** In v1, 7,519 postings had unresolved geography, 3,159 unresolved pay, and 3,648 unresolved employment terms. Blocking `Ready to Apply` on any `UNKNOWN` collapsed 13,415 active postings into 1 actionable job (0.007 jobs/hour).
- **Decision:** Every condition evaluates strictly to `PASS`, `FAIL`, or `UNKNOWN`:
  - Confirmed `FAIL` triggers an immediate, non-overridable deterministic rejection (`excluded`).
  - Corrupt/missing attribution or truncated shell text routes to `unverified` (never `apply_now`) unless an explicit `FAIL` already decides it.
  - Legitimate employer omission (`UNKNOWN`) lowers Expected Value proportionally using empirical base-rate priors (`base_rates` table) and displays transparently as `"Ask at first contact"` pills in `apply_now` or `stretch`.
- **Consequence:** Zero compromise on confirmed dealbreakers while surfacing 5–10 strong, fresh, approval-ready leads per week.

## ADR-003: Decoupled Quote-Verified Extraction + Plain-Text Declarative Policy Table
- **Context:** Tangled text-parsing and judging caused Workday `"Remote Type - Not eligible"` to match `"remote"` positively and `"Hiring Range: $43,000 up to $54,000"` to miss salary ceilings.
- **Decision:**
  1. `extract.py` parses each posting once into typed `PostingFacts` with verbatim `evidence_quotes`.
  2. `verify_evidence_quotes()` deterministically verifies `normalize(quote) in normalize(source_text)`; any unverified/hallucinated quote or field is stripped before storage.
  3. `policy.py` evaluates `config/policy.yaml` strictly against `PostingFacts` (never raw HTML), enabling full re-evaluation of 10,000+ postings in seconds.
- **Consequence:** Policy changes are audited via `ascend2 policy diff` / `shadow compare` before activation, and extraction accuracy is benchmarked separately from policy judgment.

## ADR-004: Honest Freshness Separation & Stale Hiding by Default
- **Context:** v1 defaulted missing `posted_at` to `discovered_at` and stored Greenhouse `updated_at` as `posted_at`, presenting 85-day-old postings as brand new.
- **Decision:** `posted_at` (verified employer posting date), `discovered_at`, and `updated_at` are strictly separate columns. Greenhouse reads `first_published` only. Unknown posting dates are labeled `"Date unknown"`, excluded from `24h`–`14d` filters, and receive zero freshness boost. Postings `>30d` old (`stale`/`old`) are heavily downranked and hidden by default with an explicit `"Show stale/all"` toggle.

## ADR-005: Defined 6-Track Employer Universe & Polite Home-PC Collection
- **Context:** Unfocused crawling of 11,206 sites wasted session timers and triggered 1,707 unreadable/blocked responses.
- **Decision:** Maintain a curated, segment-tagged employer universe (`config/universe.yaml`) across all 6 validated tracks. Use polite public ATS APIs (Greenhouse, Ashby, Lever, Pinpoint, SmartRecruiters, Workable, Workday CXS `limit <= 20` with per-tenant concurrency=1 and jittered backoff) plus public HigherEd/EdTech feeds, USAJOBS, and Jooble. Never bypass Cloudflare/403/429/robots.txt; fail closed as `blocked`. Every research session guarantees dedicated budgets across Discovery -> Lead Resolution -> Policy/EV Evaluation -> Sanitized Status Export.

## ADR-006: ATS-Safe Single-Column Application Packaging & Strict Secret/PII Hygiene
- **Context:** Workable's ATS parser scrambled Robert's two-column PDF resume, merging KBWC bullets under Great Crossing High School.
- **Decision:** `outcomes.py` generates tailored bullets, cover letters, first-contact clarifying emails, and clean **single-column linear-order PDF, DOCX, and TXT resumes** strictly from verified `profile.py` facts. Personal phone/email and API keys are never committed to Git; they load only from local gitignored `keys/ascend.env`, and `logs/status_snapshot.json` is verified PII/secret-free by automated tests.
