"""Labelled set for the JD Fit eval.

The resume is FICTIONAL: "Priya Raman" is a synthetic persona written for this eval, not a real person. Her
profile shape (B2B SaaS and marketplace PM moving into GenAI products) mirrors the profile the original JD Fit
Engine was evaluated on, but every employer, metric and date below is invented.

The 10 JDs are synthetic composites adapted from the original engine's eval set (no personal data in them).
`band` lists the acceptable bands (first = primary human label), judged by hand against Priya's resume before
any run, using the engine's band definitions: High >= 70 (apply, strong evidence for the core asks), Medium 50-69
(a real stretch: one core gap or several partial matches), Low < 50 (two or more core gaps).
`gap_groups`: for the non-fit JDs, the must-have gaps the engine has to flag; each group is a list of alternative
keywords and every group must appear in the flagged must-have gap texts.
"""

PERSONA = "Fictional persona: Priya Raman, AI product manager (synthetic test resume, not a real person)"
CANDIDATE_YEARS = 5.3  # Jul 2021 to Oct 2026, all full-time roles below

RESUME = """PRIYA RAMAN
Fictional persona - synthetic test resume for JobLens evals, not a real person
AI Product Manager | B2B SaaS and marketplaces | Pune, India

SUMMARY
Product manager with about 5 years of full-time experience across B2B SaaS, a two-sided services marketplace and strategy consulting, now focused on GenAI products. Shipped an LLM support copilot to production and owns its evaluation programme.

EXPERIENCE
Senior Product Manager, AI - Ledgerly (B2B invoicing and collections SaaS), Pune | Mar 2025 - Present
- Shipped a RAG-based support copilot (OpenAI API, pgvector, 18K help-centre chunks) to 2,300 SME customers, deflecting 31% of support tickets in its first quarter.
- Designed the copilot's offline eval set of 400 labelled questions and ran weekly hallucination and retrieval-quality reviews with engineering, cutting the wrong-answer rate from 9% to 3%.
- Wrote technical specs for the public REST invoicing API and webhooks with the platform team, and drove adoption to 140 integration partners.
- Owned the migration of 1.2M invoice records from the legacy billing system to the new ledger service on AWS with zero reconciliation breaks, defining the test strategy and release checklist.
- Ran SQL and Metabase funnel analysis on self-serve onboarding and redesigned payment-reminder setup, lifting activation from 38% to 52%.

Product Manager - Kaamwala (home-services marketplace), Bengaluru | Jun 2022 - Feb 2025
- Owned the supply side of a two-sided marketplace of 9,000 service professionals across 6 cities.
- Designed a partner quality and incentive programme (rating tiers, payout bonuses, no-show penalties), raising on-time job completion from 71% to 88%.
- Led a cross-functional pod of 14 engineers, designers and operations managers; ran quarterly planning and OKRs.
- Ran A/B experiments in Amplitude on booking and rebooking flows, lifting the 60-day repeat booking rate from 22% to 30%.
- Partnered with risk and operations teams to launch partner KYC and background-verification checks.

Business Analyst - Northwind Advisory (strategy consulting), Mumbai | Jul 2021 - May 2022
- Built market-sizing and competitive analyses of 12 vendors for two retail-banking clients' digital lending roadmaps.
- Turned ambiguous client questions into recommendations and presented them to client leadership in weekly steering meetings.

SKILLS
- Product: discovery, PRDs, roadmapping, A/B testing, funnel and cohort analysis, OKRs, Agile.
- AI and data: LLM applications, RAG, prompt and eval design, SQL, Python (pandas), Amplitude, Metabase.
- Platform: REST APIs, webhooks, AWS (S3, Lambda), Postgres, pgvector, Jira, Figma.

EDUCATION
- B.E., Computer Engineering, College of Engineering Pune (2017-2021).
"""

JDS = [
    {
        "id": "ai-pm-genai",
        "band": ["High"],
        "gap_groups": [],
        "title": "Product Manager, GenAI",
        "jd": """Product Manager, GenAI - Series B B2B SaaS, Bengaluru.
You will own our LLM-powered copilot from discovery to launch. Must have: 3+ years of product management; shipped at least one LLM/RAG feature to production; ability to write evals and reason about hallucination and retrieval quality; comfort working with engineers on architecture (APIs, vector databases); strong data skills (SQL, product analytics). Nice to have: B2B SaaS background, 0 to 1 experience, startup founding-team experience, engineering degree.""",
    },
    {
        "id": "technical-pm-platform",
        "band": ["High", "Medium"],
        "gap_groups": [],
        "title": "Technical Product Manager - Platform & APIs",
        "jd": """Technical Product Manager - Platform & APIs, Mumbai.
Own internal platform services and public REST APIs. Required: 2-5 years as PM or technical PM; experience shipping backend/API products; ability to read code and write technical specs; data migration or data-quality ownership; working with AWS. Preferred: Python or SQL hands-on; experience with test strategy and release quality.""",
    },
    {
        "id": "fintech-lending-pm",
        "band": ["Medium", "High"],
        "gap_groups": [],
        "title": "Product Manager - SME Lending",
        "jd": """Product Manager - SME Lending, NBFC-backed fintech, Gurugram.
Own the merchant credit journey. Must have: 3+ years in product; B2B or fintech product experience; experience improving funnels and conversion with data; work with risk, ops and engineering; stakeholder management. Nice to have: knowledge of credit underwriting, bureau data, GST data; experience with CRM or collections tooling.""",
    },
    {
        "id": "marketplace-pm",
        "band": ["High", "Medium"],
        "gap_groups": [],
        "title": "Product Manager - Supply Marketplace",
        "jd": """Product Manager - Supply Marketplace, consumer services startup, Gurugram.
Own the partner (supply) side of a two-sided marketplace. Must have: 2+ years PM experience in marketplaces or consumer apps; experience designing incentive or quality programmes for partners; strong metrics orientation (retention, repeat rate); leading cross-functional pods. Nice: AI features in consumer apps.""",
    },
    {
        "id": "sr-ai-pm-10y",
        "band": ["Low", "Medium"],
        "gap_groups": [["10+", "10 years", "ten"]],
        "title": "Principal Product Manager, AI Platform",
        "jd": """Principal Product Manager, AI Platform - global enterprise software company, Bengaluru.
Must have: 10+ years of product management, including 5+ years leading AI/ML platform products; experience managing a team of PMs; track record of products with $50M+ ARR; deep enterprise sales cycle experience. Nice: MBA, ML research background.""",
    },
    {
        "id": "ml-scientist",
        "band": ["Low"],
        "gap_groups": [["phd", "ms ", "m.s", "master"], ["pytorch", "deep learning", "fine-tun", "training"]],
        "title": "Senior Applied Scientist - NLP",
        "jd": """Senior Applied Scientist - NLP, AI lab, Hyderabad.
Must have: PhD or MS in Computer Science/ML; 4+ years training and fine-tuning deep learning models in PyTorch; publications at top ML venues (NeurIPS, ACL); experience with distributed training on GPUs. Nice: RLHF experience.""",
    },
    {
        "id": "hardware-pm",
        "band": ["Low"],
        "gap_groups": [["semiconductor", "hardware"], ["tape-out", "silicon", "manufactur", "electrical"]],
        "title": "Product Manager - Semiconductor Hardware",
        "jd": """Product Manager - Semiconductor Hardware, Bengaluru.
Must have: 5+ years in semiconductor or hardware product management; experience with chip tape-out cycles and silicon validation; electrical engineering degree; working with contract manufacturers and supply chain. Nice: automotive-grade qualification experience.""",
    },
    {
        "id": "product-strategy-consult",
        "band": ["High", "Medium"],
        "gap_groups": [],
        "title": "Product Strategy Consultant",
        "jd": """Product Strategy Consultant - digital & AI practice, Mumbai.
Must have: 2-5 years in product, strategy or consulting; experience translating ambiguous client problems into product roadmaps; client-facing communication; market and competitive research; familiarity with AI/GenAI solutions. Nice: hands-on prototyping, engineering degree from a top institute.""",
    },
    {
        "id": "ios-engineer",
        "band": ["Low"],
        "gap_groups": [["swift", "ios"]],
        "title": "Senior iOS Engineer",
        "jd": """Senior iOS Engineer, fintech, Pune.
Must have: 5+ years building iOS apps in Swift and SwiftUI; published apps on the App Store; deep knowledge of Core Data, concurrency and performance profiling; unit and UI testing with XCTest.""",
    },
    {
        "id": "growth-pm-d2c",
        "band": ["Medium"],
        "gap_groups": [],
        "title": "Growth Product Manager",
        "jd": """Growth Product Manager - D2C consumer brand, Mumbai.
Must have: 3+ years in growth or product roles; experiment design and A/B testing; lifecycle/retention programmes; strong SQL and analytics (Mixpanel/PostHog/Amplitude); performance marketing collaboration. Nice: D2C or e-commerce background.""",
    },
]
