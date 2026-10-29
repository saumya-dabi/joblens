"""Two HOLD-OUT fictional resumes, written after parse_rules.py / skills.txt were frozen.

They exist to estimate how the deterministic parser generalises beyond the 8 dev resumes it was built against.
Do not tune parse_rules.py or skills.txt on these; add new hold-outs instead.
"""
from fixtures_src import BANNER

RESUMES = {}
GOLD = {}

# r09: junior UX designer, Singapore; DOCX whose experience section is a TABLE (dates | role | company)
R09_TABLE = [
    ("Jun 2024 – Present", "UX/UI Designer", "Example Fintech Pte. Ltd., Singapore"),
    ("May 2023 – Aug 2023", "UX Design Intern", "Fictional Studio, Singapore"),
]
RESUMES["r09_ux_designer_sg"] = f"""{BANNER}

Mei Ling Sample
UX/UI Designer · Singapore · meiling.sample@example.com · behance.net/meiling-sample-example

Summary
Product designer focused on mobile banking flows, design systems and accessibility.

Experience
Jun 2024 – Present | UX/UI Designer | Example Fintech Pte. Ltd., Singapore
- Redesigned onboarding in Figma; usability testing with 40 users cut drop-off 22%.
- Maintain the design system and WCAG accessibility checklist; hand-off with HTML/CSS specs.
May 2023 – Aug 2023 | UX Design Intern | Fictional Studio, Singapore
- Wireframing and prototyping in Adobe XD; workshop facilitation on Miro.

Skills
Figma, Adobe XD, Prototyping, Wireframing, Usability Testing, Design Systems, Accessibility (WCAG), HTML, CSS, User Research, Miro

Education
Bachelor of Arts in Design, Example Polytechnic University, 2024
"""
GOLD["r09_ux_designer_sg"] = {
    "split": "holdout",
    "titles": ["UX/UI Designer", "UX Design Intern"],
    "total_years_experience": 2.8,  # Jun2024-Oct2026 29m + May-Aug2023 4m = 33m
    "seniority": "junior",
    "skills": ["Figma", "Adobe XD", "Prototyping", "Wireframing", "Usability Testing", "Design Systems",
               "Accessibility", "HTML", "CSS", "User Research", "Miro", "Workshop Facilitation"],
    "industries": ["Fintech", "Design"],
    "education": [{"degree": "Bachelor of Arts in Design", "institution": "Example Polytechnic University"}],
    "locations": ["Singapore"],
    "links": ["behance.net/meiling-sample-example"],
    "email": "meiling.sample@example.com",
}

# r10: supply-chain lead, Dubai; 'Since April 2022' and parenthesised year-only ranges
RESUMES["r10_supply_chain_lead_uae"] = f"""{BANNER}

OMAR EXEMPLAR
Dubai, UAE  |  omar.exemplar@example.com

PROFESSIONAL SUMMARY
Supply-chain operations leader for FMCG distribution across the GCC.

EMPLOYMENT HISTORY
Supply Chain Operations Lead — Example Distribution LLC, Jebel Ali
Since April 2022
• Run S&OP and demand planning for 1,800 SKUs; inventory turns up from 7 to 10.
• Manage 3PL vendors, freight forwarding and customs clearance; Incoterms negotiation.

Senior Logistics Coordinator — Fictional Foods FZE, Dubai (Jan 2019 – Mar 2022)
• Implemented a warehouse management system (WMS) and Power BI dashboards.

Logistics Coordinator — Sample Trading Co., Sharjah (2016 – 2018)
• Purchase orders in SAP MM, procurement support, advanced Excel reporting.

AREAS OF EXPERTISE
S&OP / Demand Planning / Inventory Management / Warehouse Management Systems / Procurement / Vendor Management /
Lean / Power BI / Advanced Excel / SAP MM / Incoterms / Freight Forwarding / Customs Clearance

EDUCATION
B.Sc. Supply Chain Management, Example University of Sharjah, 2015
"""
GOLD["r10_supply_chain_lead_uae"] = {
    "split": "holdout",
    "titles": ["Supply Chain Operations Lead", "Senior Logistics Coordinator", "Logistics Coordinator"],
    "total_years_experience": 10.8,  # Apr2022-Oct2026 55m + Jan2019-Mar2022 39m + 2016-2018 36m = 130m
    "seniority": "lead",
    "skills": ["S&OP", "Demand Planning", "Inventory Management", "Warehouse Management Systems", "Procurement",
               "Vendor Management", "Lean", "Power BI", "Advanced Excel", "SAP MM", "Incoterms",
               "Freight Forwarding", "Customs Clearance", "Negotiation"],
    "industries": ["FMCG", "Logistics"],
    "education": [{"degree": "B.Sc. Supply Chain Management", "institution": "Example University of Sharjah"}],
    "locations": ["Dubai, UAE", "Jebel Ali, UAE", "Sharjah, UAE"],
    "links": [],
    "email": "omar.exemplar@example.com",
}

FORMATS = {"r09_ux_designer_sg": ["docx_table"], "r10_supply_chain_lead_uae": ["pdf"]}
