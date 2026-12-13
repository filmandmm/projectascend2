# How Cedric Judges a Job — Authoritative Taste, Judgment & Learning Directive (ASCEND 2)

Every rule below maps directly to its single canonical owner and protecting automated tests (`tests/test_governance_guards.py` verifies every named owner and test exists).

## 1. Core Career Pivot & Verified Record (Owner: `ascend2/profile.py`)
- **The K-12 classroom is over.** Permanently exclude K-12 classroom teaching, substitute/interim teaching, paraprofessional roles, and campus-bound adolescent supervision.
- **Verified record:** 6 years founding an original district-wide Film Studies curriculum (expanded by 4 sections and adopted by 4 educators) & directing a 2x state champion eSports program; 4+ years concurrently rising to Program Coordinator at the Kentucky Boxing & Wrestling Commission (full-event operations, licensing, compliance checklists, ~750 bouts judged, UFC Louisville / LFA 235); prior University of Kentucky Campus Recreation Operations Manager & Elmira College Resident Director; MA Ed — Teacher Leader (2023), Rank 1 (May 2025), MA Advanced Educational Leadership (expected May 2027); interactive HTML/JS/Firebase & AI workflow prototyping.
- **Epistemic boundary:** KBWC medical-clearance checklist review is **administrative licensing and procedural compliance** — NOT clinical healthcare, NOT FDA/pharma/eCTD regulatory affairs, NOT hospital/health-plan operations, and NOT banking/FinTech lending compliance.

## 2. Eleven Confirmed Applications (Live Behavioral Ground Truth — NOT a Hard Ceiling)
*(Stale unapplied leads are purged. Cambium Learning Group is recorded honestly at the employer/sector level without fabricating a posting title.)*
1. **CommonLit** — Project Manager, Curriculum Adoption
2. **CommonLit** — Professional Development Specialist
3. **Equus Workforce Solutions** — SR People and Culture Business Partner (Req 930832)
4. **TRM Labs** — Instructional Designer, TRM Academy (Compliance)
5. **Curriculum Associates** — Professional Learning Specialist (ELA) - New Jersey
6. **Cambium Learning Group** — Confirmed EdTech/assessment employer signal (title omitted from generic Workday receipt)
7. **Jump 450 Media** — Project Manager
8. **Newsela** — Solution Architect, Schoolytics by EveryDay Labs
9. **Air Reading** — School District Partnership Lead
10. **LENA Foundation** — Partner Success Manager
11. **Notre Dame de Namur University** — Instructional Designer – Educational Developer

## 3. Five Core Functional Pulls (Generalize From Functional DNA — Never Memorize Employer Lists)
1. **Building & Architecting Learning or Programs (Adults & Institutions, Not K-12 Classrooms):** Curricula, training academies, faculty development, educational programs, and digital learning experiences.
2. **Enabling & Advising Partners, Educators, or Teams (Consultative, Never Cold Sales):** Guiding districts, institutional partners, faculty, or internal teams through adoption, implementation, and success.
3. **Structured Cross-Functional Delivery, PMO & Operations Leadership:** Owning timelines, stakeholders, logistics, workflows, and execution cleanly — including outside education when the organization is a healthy, non-excluded business.
4. **People, Culture & Workforce Development Leadership:** Mentoring adults, developing talent, managing organizational health, and running workforce-readiness programs.
5. **Tech-Enabled Solutions & Learning Analytics (Human + Tech Bridge):** Translating educational/operational needs into digital tools, analytics workflows, and modern AI-assisted systems without requiring a pure backend CS degree.

## 4. Hard Walls Only on True Repellants (Owner: `ascend2/policy.py`, `config/policy.yaml`)
Confirmed `FAIL` rejects deterministically (`excluded`). No EV score or learned affinity can override a hard `FAIL`.
1. **Explicit Compensation Violation (`COMP_BELOW_FLOOR`):** Confirmed max credible base pay `< $72,000/yr` (private/remote/nonprofit) or `< $75,000/yr` (Kentucky public sector). Unlisted pay -> `UNKNOWN` (never `FAIL`).
2. **Explicit Remote / Geography Violation (`REMOTE_NEGATED_ONSITE`, `HYBRID_UNWORKABLE`, `KY_EXCLUDED`):** Explicit remote negation outside Central KY, hybrid outside practical Frankfort KY commute (`<=2d` Central KY / `<=1d` regional), non-US locations, or explicit KY residency ban.
3. **Explicit Employment-Terms Violation (`EMPLOYMENT_TERMS`):** Part-time, adjunct, short-term/fixed-term contract, internship, student work-study, or mandatory heavy weekend duties.
4. **Source & Attribution Integrity (`UNVERIFIED_SOURCE`):** Missing/corrupt employer name, employer == title fragment, `<400` char junk, or blocked fetch routes to `unverified` (never `apply_now`).
5. **Two-Tier Excluded Industries & Sub-Units (`DOMAIN_EXCLUDED`, `SUBUNIT_EXCLUDED`, `K12_CLASSROOM`, `COLD_SALES`):**
   - Healthcare/clinical/hospitals/urgent care/PBMs/pharma/biotech/life sciences/medical staffing & university medical/nursing/pharmacy/health-sciences hiring units (`UNR Med`, `UPMC School of Nursing`).
   - Insurance, commercial banking/consumer lending/financial institutions, accounting/FP&A/investment, aviation/aerospace/defense/heavy engineering (`Embry-Riddle`), IAM/cybersecurity, law firms/law schools.
   - K-12 classroom teaching & campus-bound school roles; cold quota commercial sales (AE/SDR/BDR/Presales/Demand Gen); corporate B2B SaaS "business/revenue" ops (**Revenue Operations / RevOps**, **Commercial Operations**, **Business Operations / BizOps**, **GTM / Sales Enablement**, **Deal Desk**); consumer finance/fintech (`Rocket Money`, `Deposit Products`); ML/AI Research Scientist (`Applied Researcher`); and **ALL customer-service-facing roles (`CUSTOMER_SERVICE_FACING`)** including Customer Success Manager (CSM), Client Success, Customer Service, Customer/Client Support, Client Services, Help/Service Desk, and Call Center — even at EdTech/education employers (`GoGuardian`, `Committee for Children`, `ClearGov`, `Cengage`, `CoderPad`).
6. **Hard Qualification Disqualifiers (`HARD_CREDENTIAL_DISQUALIFIER`):** Mandatory PhD, JD, RN/MD, CPA, CS/SE degree, or VP/Dean requiring 10+ years senior executive administration.

## 5. Five Subtle Nuances (Generalization Boundaries — Tested on Unseen Held-Out Employers)
1. **Field Territory vs. Residency Ban** (*Curriculum Associates — NJ*): A state/region in an EdTech PD or District Partnerships title is often a support territory, NOT an automatic KY residency ban. Hard-reject ONLY on explicit residency requirement or KY exclusion; otherwise mark `UNKNOWN` (`"Confirm territory vs. residency at first contact"`).
2. **Academy / Training Design vs. Operational Regulated Practice** (*TRM Academy* vs. *Affirm Licensing Lead*): Instructional Design inside a non-banking tech/compliance training academy is evaluated on its learning-design duties; operational banking/lending/legal/clinical compliance is hard-rejected.
3. **Higher-Ed Ed Dev vs. K-12 Classroom vs. Med Schools:** University CTL/College of Education PASS; K-12 classroom FAIL; university School of Medicine/Nursing hiring unit FAIL (partnering with med school does NOT disqualify).
4. **Structured General PM / Ops Outside Education** (*Jump 450 Media* vs. *GoHealth*): Never require an education employer for Project Manager, PMO, Operations, or People/Culture roles in healthy non-excluded organizations.
5. **Consultative Education/Civic District Partnerships & EdTech Solutions vs. Customer-Service-Facing, B2B SaaS Sales/Ops & Pure CS:** Cleanly separate consultative institutional partnerships & learning/curriculum delivery (*Air Reading*, *LENA Foundation*, *Curriculum Associates*, *Newsela*) from ALL customer-service-facing roles (Customer Success Manager, Client Success, Customer Support/Service, Client Services), Revenue/Commercial/Business Operations, GTM Enablement, quota sales, and pure software/ML research engineering.

## 6. Hard Walls on Hate, Open Learnable Gradients on Taste (Owners: `ascend2/rank.py`, `ascend2/storage.py`, `ascend2/outcomes.py`)
- Zero hardcoded employer whitelists in ranking.
- Every explicit user action (`Applied`, `Interested/Saved`, `Skipped/Not For Me`, `Calibrate`) transparently updates empirical `taste_affinities` by pillar, domain, and track (`0.82`–`1.18` bounded shrinkage multiplier — never overriding hard exclusions).
- Adjacent roles outside core EdTech/Higher-Ed that align with the 5 functional pillars are flagged as deliberate **Exploration Picks** so discovery never collapses into an echo chamber.
