"""Verified candidate record, 6 target tracks, and epistemic boundaries (Owner: profile).

Every fact here comes strictly from Robert Cedric Jude's confirmed record.
Personal phone and email are intentionally NOT stored here (loaded from local gitignored env only).
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CareerTrack:
    track_id: str
    name: str
    tier: str  # "core" or "adjacent"
    anchors: tuple[str, ...]
    title_signals: tuple[str, ...]
    duty_signals: tuple[str, ...]
    transferability_summary: str


@dataclass(frozen=True)
class ExperienceEntry:
    organization: str
    sub_organization: str
    title: str
    dates: str
    location: str
    bullets: tuple[str, ...]


CANDIDATE_NAME = "Robert Cedric Jude"
CANDIDATE_LOCATION = "Frankfort, KY"
CANDIDATE_HEADLINE = (
    "Curriculum & Instructional Design | Program & Operations Management | Regulatory Compliance"
)

CANDIDATE_SUMMARY = (
    "Tenured educator, curriculum founder, and state regulatory Program Coordinator with 5+ years "
    "of concurrent leadership across public education and Kentucky state government. Built an "
    "original district Film Studies program from scratch (expanded by 4 sections and adopted by "
    "4 educators), develops interactive digital learning applications and AI-assisted workflows, "
    "directed a two-time state championship eSports program, and serves as sole on-site state "
    "Commission representative overseeing full-lifecycle event execution, licensing administration, "
    "officials supervision, and regulatory compliance across Kentucky."
)

EXPERIENCE: tuple[ExperienceEntry, ...] = (
    ExperienceEntry(
        organization="Kentucky Boxing & Wrestling Commission",
        sub_organization="Kentucky Public Protection Cabinet",
        title="Program Coordinator (MMA, Boxing, Jiu-Jitsu, Kickboxing, Professional Wrestling)",
        dates="October 2022 - Present",
        location="Frankfort, KY (Statewide Operations)",
        bullets=(
            "Serve as the sole on-site state Commission representative at assigned events across Kentucky, owning full-lifecycle event execution from weigh-ins through final bout and official reporting.",
            "Administer state licensing via secure government intranet and back-office systems: verify eligibility, maintain confidential applicant records, process and record fees/payments, and approve and issue licenses.",
            "Manage weigh-in day operations, verifying athlete weights, credentials, medical clearances, and licensing compliance against state regulatory checklists and enforcing applicable suspensions.",
            "Assign and supervise officials, coordinate ringside physicians, and work closely with promoters all week via phone, text, and email to resolve operational and compliance deficiencies.",
            "Advanced from bout assistant (Oct 2022) to official timekeeper and licensed MMA/boxing judge to Program Coordinator while working full-time; ABC-trained judge (~750 bouts), official timekeeper at UFC Louisville, and judge/timekeeper at LFA 235 and multiple LFA events.",
        ),
    ),
    ExperienceEntry(
        organization="Scott County Public Schools",
        sub_organization="Great Crossing High School",
        title="Tenured Educator & Program Founder",
        dates="January 2021 - Present",
        location="Georgetown, KY",
        bullets=(
            "Independently founded the district's first Film Studies program from scratch, designing complete curriculum architecture, sequenced instructional units, original readings, activities, and assessments.",
            "Scaled the program from an initial film-based HAVPA course satisfying Kentucky's required arts credit into four additional sections adopted by four other educators.",
            "Build original digital learning tools and interactive web-based study applications (HTML/JS/Firebase) to improve curriculum delivery and make complex content more accessible.",
            "Use learner performance data and feedback to evaluate instructional effectiveness, identify learning gaps, and iteratively refine units and assessments.",
            "Mentor new educators, collaborate with school leadership, and directed the competitive eSports program (2021-2023), overseeing recruitment, scheduling, team development, and competition prep to win two state championships.",
        ),
    ),
    ExperienceEntry(
        organization="Lawrence County School District",
        sub_organization="",
        title="Full-Time Interim Educator",
        dates="August 2020 - December 2020",
        location="Louisa, KY",
        bullets=(
            "Maintained instructional continuity across elementary, middle, and high school settings; adapted materials to varied academic needs and collaborated with faculty and administrators.",
        ),
    ),
    ExperienceEntry(
        organization="Elmira College",
        sub_organization="Residence Life",
        title="Resident Director (Seasonal)",
        dates="May 2020 - August 2020",
        location="Elmira, NY",
        bullets=(
            "Appointed to summer campus residence-life leadership during COVID-19, managing residential operations, safety protocols, and student support amid rapidly changing campus conditions.",
        ),
    ),
    ExperienceEntry(
        organization="University of Kentucky",
        sub_organization="Campus Recreation & Housing",
        title="Operations Manager, Campus Recreation (Aug 2018 - May 2020) | Resident Assistant, Housing (Jul 2016 - Jun 2018)",
        dates="July 2016 - May 2020",
        location="Lexington, KY",
        bullets=(
            "Oversaw daily facility operations, event logistics, participant safety, policy implementation, and staff coordination to resolve service and operational issues.",
            "Developed residential programming, supported student engagement, and responded to incidents and emergencies in coordination with university staff.",
        ),
    ),
)

EDUCATION: tuple[dict[str, str], ...] = (
    {
        "institution": "Morehead State University",
        "credential": "Master of Arts in Advanced Educational Leadership",
        "status": "Awaiting final course offered March 2027; degree expected May 2027",
    },
    {
        "institution": "Kentucky Education Professional Standards Board",
        "credential": "Rank 1 Educator Certification",
        "status": "Completed May 2025",
    },
    {
        "institution": "University of the Cumberlands",
        "credential": "Master of Arts in Education - Teacher Leader (plus 40 graduate certification hours, 2022)",
        "status": "Completed 2023",
    },
    {
        "institution": "University of Kentucky",
        "credential": "Bachelor of Arts in Secondary Education, Social Studies",
        "status": "Completed 2020",
    },
)

SKILLS: dict[str, str] = {
    "Instructional & Curriculum Design": (
        "End-to-end curriculum architecture, standards alignment, lesson sequencing, assessment design, "
        "accessible/differentiated interactive learning, data-driven revision."
    ),
    "Program & Operations Leadership": (
        "Program creation and rollout, PMO/project planning, personnel supervision, scheduling, "
        "stakeholder and partner coordination, regulatory compliance, confidential records, process improvement."
    ),
    "Digital & AI Fluency": (
        "HTML/JS/Firebase interactive learning prototyping, workflow automation, spreadsheets, secure "
        "government systems; daily power user of Claude Code, Google Gemini, and OpenAI Codex for "
        "LLM-assisted prototyping, debugging, testing, and automation."
    ),
    "Languages": "English (native); Spanish (conversational, practical workplace use).",
}

# Explicit epistemic non-claims: generated documents MUST NEVER assert these
FORBIDDEN_CLAIMS: tuple[str, ...] = (
    "fda regulatory affairs",
    "ectd",
    "clinical healthcare",
    "hospital operations",
    "health plan operations",
    "banking compliance",
    "consumer lending compliance",
    "active pmp",
    "ph.d.",
    "doctor of philosophy",
    "juris doctor",
    "registered nurse",
    "cpa license",
    "fluent in spanish",
    "native spanish",
    "security clearance",
    "direct P&L ownership",
)

CAREER_TRACKS: tuple[CareerTrack, ...] = (
    CareerTrack(
        track_id="higher_ed_id",
        name="Higher Ed Instructional Design & Educational Development",
        tier="core",
        anchors=("Notre Dame de Namur University - Instructional Designer, Educational Developer",),
        title_signals=(
            "instructional designer",
            "educational developer",
            "learning designer",
            "learning experience designer",
            "faculty development",
            "online learning",
            "academic affairs",
            "assessment specialist",
            "accreditation",
            "center for teaching",
            "educational technology",
            "curriculum designer",
            "academic program manager",
            "student success",
        ),
        duty_signals=(
            "faculty",
            "higher education",
            "course design",
            "lms",
            "canvas",
            "center for teaching",
            "accreditation",
            "assessment",
            "online courses",
            "academic program",
            "pedagogy",
            "syllabus",
        ),
        transferability_summary=(
            "Graduate educational leadership credentials (MA Ed, Rank 1, 2nd MA in progress), "
            "original curriculum architecture adopted by 4 educators, interactive HTML/JS learning tools, "
            "and prior higher-ed campus operations at University of Kentucky & Elmira College."
        ),
    ),
    CareerTrack(
        track_id="edtech_curriculum_pl",
        name="EdTech Curriculum Adoption, Assessment & Adult Professional Learning",
        tier="core",
        anchors=(
            "CommonLit - Project Manager, Curriculum Adoption",
            "CommonLit - Professional Development Specialist",
            "Curriculum Associates - Professional Learning Specialist",
            "IXL Learning - Professional Learning Lead, Operations",
            "Cambium Learning Group",
        ),
        title_signals=(
            "curriculum adoption",
            "instructional designer",
            "professional development",
            "professional learning",
            "learning operations",
            "design and coaching",
            "coaching specialist",
            "curriculum specialist",
            "curriculum manager",
            "curriculum designer",
            "curriculum & instruction",
            "curriculum and instruction",
            "director of curriculum",
            "learning & development",
            "learning and development",
            "assessment",
            "content specialist",
            "learning specialist",
            "instructional coach",
            "educator enablement",
            "program manager, curriculum",
            "project manager, curriculum",
        ),
        duty_signals=(
            "curriculum",
            "professional learning",
            "professional development",
            "educators",
            "teachers",
            "districts",
            "standards alignment",
            "assessment",
            "instructional materials",
            "edtech",
            "adoption",
        ),
        transferability_summary=(
            "Founded and scaled a district-first curriculum to 4 educators, mentors adult teachers, "
            "translates standards into assessments/units, and brings operational rollout discipline."
        ),
    ),
    CareerTrack(
        track_id="edtech_partnerships",
        name="EdTech District Partnerships & Partner Success (Consultative)",
        tier="adjacent",
        anchors=(
            "Air Reading - School District Partnership Lead",
            "LENA Foundation - Partner Success Manager",
        ),
        title_signals=(
            "district partnership",
            "partner success",
            "school partnership",
            "education partnerships",
            "implementation success",
            "district success",
            "partner manager",
            "school success",
            "program partnership",
        ),
        duty_signals=(
            "school district",
            "districts",
            "partner onboarding",
            "partner success",
            "implementation",
            "educator stakeholders",
            "retention",
            "program adoption",
            "superintendents",
            "principals",
        ),
        transferability_summary=(
            "Consultative stakeholder alignment across educators, district leadership, and statewide "
            "KBWC event promoters/officials—distinct from cold quota sales."
        ),
    ),
    CareerTrack(
        track_id="edtech_solutions",
        name="EdTech Product, Technical Solutions & Implementation",
        tier="adjacent",
        anchors=(
            "Newsela - Solution Architect, Schoolytics by EveryDay Labs",
            "Pearson - Advanced Specialist, Product Management — Student Outcomes Technology",
            "SchooLinks - Implementation Manager",
        ),
        title_signals=(
            "solution architect",
            "solutions architect",
            "solutions engineer",
            "solutions consultant",
            "implementation specialist",
            "implementation manager",
            "product management",
            "product manager",
            "outcomes technology",
            "learning analytics",
            "educational technology specialist",
            "technical implementation",
            "onboarding specialist",
            "product specialist",
        ),
        duty_signals=(
            "edtech",
            "school data",
            "analytics",
            "implementation",
            "onboarding",
            "integration",
            "districts",
            "workflows",
            "html",
            "web application",
            "lms",
        ),
        transferability_summary=(
            "Combines real school/curriculum fluency with hands-on HTML/JS/Firebase learning app "
            "prototyping, data-driven instructional iteration, and daily AI/LLM engineering workflows."
        ),
    ),
    CareerTrack(
        track_id="workforce_pmo_ops",
        name="Workforce Development, PMO, People/Culture & General Project/Program Mgmt",
        tier="adjacent",
        anchors=(
            "ITHAKA - Program Manager, Credit Mobility",
            "College Board - Director, Student Activation Programs",
            "Equus - Program Management Office Manager",
            "Equus - SR People and Culture Business Partner",
            "Jump 450 Media - Project Manager",
        ),
        title_signals=(
            "program management office",
            "pmo manager",
            "project manager",
            "program manager",
            "program director",
            "student activation",
            "credit mobility",
            "program coordinator",
            "strategic projects",
            "operations manager",
            "hr business partner",
            "human resources",
            "people and culture",
            "people partner",
            "talent development",
            "organizational development",
            "workforce development",
            "learning and development",
            "l&d",
            "enablement manager",
        ),
        duty_signals=(
            "project management",
            "program management",
            "pmo",
            "workforce",
            "stakeholder",
            "process improvement",
            "scheduling",
            "cross-functional",
            "people and culture",
            "talent",
            "operations",
            "deliverables",
            "timeline",
        ),
        transferability_summary=(
            "Proven program creation, statewide event/regulatory operations at KBWC, campus facility "
            "operations at University of Kentucky, and cross-functional team coordination."
        ),
    ),
    CareerTrack(
        track_id="gov_sports_compliance_academy",
        name="Gov/Sports Regulatory Admin & Non-Banking Compliance Academies",
        tier="adjacent",
        anchors=(
            "TRM Labs - Instructional Designer, TRM Academy - Compliance",
            "Kentucky State / Public Adult-Facing Agencies & Sports Governance",
        ),
        title_signals=(
            "academy",
            "compliance training",
            "regulatory",
            "licensing",
            "commission",
            "policy coordinator",
            "program administrator",
            "governance",
            "sports operations",
            "athletic",
            "event operations",
            "public sector",
            "education program consultant",
        ),
        duty_signals=(
            "regulatory",
            "licensing",
            "compliance training",
            "academy",
            "state agency",
            "public protection",
            "policy implementation",
            "sports",
            "officiating",
            "governance",
            "eligibility",
            "certification",
        ),
        transferability_summary=(
            "Direct state regulatory Program Coordinator experience (KBWC licensing, checklists, "
            "officials supervision, UFC/LFA events) paired with curriculum and academy instructional design."
        ),
    ),
)

TRACK_BY_ID: dict[str, CareerTrack] = {t.track_id: t for t in CAREER_TRACKS}
