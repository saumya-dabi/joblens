"""Source of truth for the 8 FICTIONAL synthetic resumes and their gold labels.

Every person, company, email and link here is invented. Emails use example.com.
`make_fixtures.py` writes resumes/*.txt (+ some .pdf/.docx) and gold/*.json from this file.
Gold years are computed by hand with inclusive months and "Present" = Oct 2026 (AS_OF in eval.py).
"""

BANNER = "FICTIONAL — synthetic test resume (JobLens spike S3). Not a real person."

RESUMES = {}
GOLD = {}

# ---------------------------------------------------------------- r01 software engineer (UPPERCASE headers, 'Jan 2019 – Present')
RESUMES["r01_software_engineer"] = f"""{BANNER}

PRIYA FICTIONAL
Senior Software Engineer
Seattle, WA, USA | priya.fictional@example.com | +1 555 010 0101
github.com/priya-fictional | linkedin.com/in/priya-fictional-example

SUMMARY
Backend engineer with 11 years building distributed payment and cloud systems in Python and Go.

EXPERIENCE
Senior Software Engineer | Northwind Cloud Inc. | Seattle, WA
Jan 2019 – Present
- Led migration of 40 microservices to Kubernetes on AWS, cutting infra cost 30%.
- Designed event pipeline on Kafka and PostgreSQL handling 2B events/day.
- Introduced Terraform and CI/CD with GitHub Actions for all services.

Software Engineer | Contoso Payments | Seattle, WA
Jul 2015 – Dec 2018
- Built REST and gRPC APIs in Python (Django) and Go.
- Added Redis caching and Docker-based local dev environments.

SKILLS
Python, Go, Kubernetes, Docker, AWS, PostgreSQL, Redis, Kafka, gRPC, Terraform, CI/CD, Microservices, Django, REST APIs, GitHub Actions

EDUCATION
B.S. Computer Science, Lakeside State University, 2015
"""
GOLD["r01_software_engineer"] = {
    "titles": ["Senior Software Engineer", "Software Engineer"],
    "total_years_experience": 11.3,  # Jan2019-Oct2026 94m + Jul2015-Dec2018 42m = 136m
    "seniority": "senior",
    "skills": ["Python", "Go", "Kubernetes", "Docker", "AWS", "PostgreSQL", "Redis", "Kafka", "gRPC",
               "Terraform", "CI/CD", "Microservices", "Django", "REST APIs", "GitHub Actions"],
    "industries": ["Software", "Fintech"],
    "education": [{"degree": "B.S. Computer Science", "institution": "Lakeside State University"}],
    "locations": ["Seattle, WA, USA"],
    "links": ["github.com/priya-fictional", "linkedin.com/in/priya-fictional-example"],
    "email": "priya.fictional@example.com",
}

# ---------------------------------------------------------------- r02 product manager (Title Case headers, year-only + 'March 2020 to present')
RESUMES["r02_product_manager"] = f"""{BANNER}

Marcus Example-Reed
Austin, Texas | marcus.reed@example.com | linkedin.com/in/marcus-reed-example

Profile
Product leader who ships B2B analytics products. Comfortable with SQL, user research and messy stakeholder maps.

Professional Experience

Tailspin Analytics, Austin, TX
Lead Product Manager, March 2023 to present
  • Own the self-serve analytics roadmap for a 3-squad product group; set OKRs with engineering.
  • Ran 25+ A/B tests with Amplitude; lifted activation 18%.
Senior Product Manager, March 2020 to February 2023
  • Launched the dashboards product from discovery to GA using Agile/Scrum rituals and Jira.

Litware Software, Dallas, TX
Product Manager, 2017 – 2020
  • Wrote PRDs, prototyped in Figma, ran user research interviews.
Business Analyst, 2015 – 2017
  • SQL reporting and requirements gathering for the billing platform.

Core Competencies
Product Strategy · Roadmapping · A/B Testing · SQL · Jira · Figma · User Research · Agile · Scrum · Stakeholder Management · Amplitude · OKRs

Education
MBA, Example Business School, 2015
B.A. Economics, Fictional State College, 2013
"""
GOLD["r02_product_manager"] = {
    "titles": ["Lead Product Manager", "Senior Product Manager", "Product Manager", "Business Analyst"],
    "total_years_experience": 11.7,  # 2015-2020 (5y) + Mar2020-Oct2026 (80m) ~ 11.7
    "seniority": "lead",
    "skills": ["Product Strategy", "Roadmapping", "A/B Testing", "SQL", "Jira", "Figma", "User Research",
               "Agile", "Scrum", "Stakeholder Management", "Amplitude", "OKRs", "Requirements Gathering",
               "Product Requirements Documents"],
    "industries": ["Software", "Analytics"],
    "education": [{"degree": "MBA", "institution": "Example Business School"},
                  {"degree": "B.A. Economics", "institution": "Fictional State College"}],
    "locations": ["Austin, TX, USA", "Dallas, TX, USA"],
    "links": ["linkedin.com/in/marcus-reed-example"],
    "email": "marcus.reed@example.com",
}

# ---------------------------------------------------------------- r03 registered nurse (numeric MM/YYYY dates)
RESUMES["r03_registered_nurse"] = f"""{BANNER}

Grace Testwell, RN, BSN
Chicago, IL 60601  ·  grace.testwell@example.com  ·  (555) 010-0303

Clinical Experience

Charge Nurse (RN) — Medical ICU
Mercy Lakes Hospital, Chicago, IL            09/2019 – Present
- Coordinate a 24-bed ICU shift team of 8 nurses; triage admissions and manage patient flow.
- Critical care for ventilated patients, telemetry monitoring, IV therapy and medication administration.
- Precept new graduate nurses; lead patient education initiatives.

Registered Nurse — ICU
St. Example Medical Center, Evanston, IL      06/2016 – 08/2019
- Patient assessment, wound care and charting in Epic EHR for 2–3 critical patients per shift.

Licenses & Certifications
Registered Nurse, State of Illinois (active) · BLS · ACLS · CCRN

Skills
Patient Assessment, Critical Care, IV Therapy, Medication Administration, Wound Care, Triage, Patient Education, Telemetry, Epic EHR, Ventilator Management

Education
Bachelor of Science in Nursing (BSN), Fictional University College of Nursing, 2016
"""
GOLD["r03_registered_nurse"] = {
    "titles": ["Charge Nurse", "Registered Nurse"],
    "total_years_experience": 10.4,  # Sep2019-Oct2026 86m + Jun2016-Aug2019 39m = 125m
    "seniority": "senior",
    "skills": ["Patient Assessment", "Critical Care", "IV Therapy", "Medication Administration", "Wound Care",
               "Triage", "Patient Education", "Telemetry", "Epic EHR", "Ventilator Management", "BLS", "ACLS",
               "CCRN"],
    "industries": ["Healthcare"],
    "education": [{"degree": "Bachelor of Science in Nursing (BSN)",
                   "institution": "Fictional University College of Nursing"}],
    "locations": ["Chicago, IL, USA", "Evanston, IL, USA"],
    "links": [],
    "email": "grace.testwell@example.com",
}

# ---------------------------------------------------------------- r04 chartered accountant India (CTC, notice, articleship in education)
RESUMES["r04_chartered_accountant_india"] = f"""{BANNER}

CA ROHAN SAMPLEKAR
Mumbai, Maharashtra, India | rohan.samplekar@example.com | +91 90000 00004
Current CTC: ₹24 LPA | Expected CTC: ₹32 LPA | Notice Period: 60 days
Total Experience: 9+ years (post-qualification)

CAREER OBJECTIVE
Qualified Chartered Accountant seeking a Finance Controller role in a listed manufacturing company.

WORK EXPERIENCE
Example Industries Ltd., Mumbai
Finance Manager (Apr 2021 - Present)
* Own monthly close, MIS reporting and budgeting for a ₹1,200 Cr business unit.
* Ind AS and IFRS financial reporting; GST and direct taxation compliance.
* Led SAP FICO rollout across 4 plants.

Fictional & Co. Chartered Accountants, Pune
Senior Associate – Audit & Assurance (Aug 2017 - Mar 2021)
* Statutory audit and internal audit of manufacturing and FMCG clients.
* Transfer pricing documentation and tax audit reports.

KEY SKILLS
Ind AS | IFRS | GST | Direct Taxation | Statutory Audit | Internal Audit | Financial Reporting | SAP FICO | Tally | MIS Reporting | Budgeting | Advanced Excel | Transfer Pricing

EDUCATIONAL QUALIFICATIONS
Chartered Accountant (CA), The Institute of Chartered Accountants of India (ICAI), 2017 — All India Rank 41
Articleship: Fictional & Co. Chartered Accountants, Jul 2014 - Jul 2017
B.Com, University of Mumbai, 2014

PERSONAL DETAILS
Languages: English, Hindi, Marathi
"""
GOLD["r04_chartered_accountant_india"] = {
    "titles": ["Finance Manager", "Senior Associate – Audit & Assurance"],
    "total_years_experience": 9.3,  # Apr2021-Oct2026 67m + Aug2017-Mar2021 44m = 111m (articleship excluded)
    "seniority": "senior",
    "skills": ["Ind AS", "IFRS", "GST", "Direct Taxation", "Statutory Audit", "Internal Audit",
               "Financial Reporting", "SAP FICO", "Tally", "MIS Reporting", "Budgeting", "Advanced Excel",
               "Transfer Pricing", "Tax Audit", "Month-End Close"],
    "industries": ["Accounting", "Manufacturing", "Audit"],
    "education": [{"degree": "Chartered Accountant (CA)",
                   "institution": "The Institute of Chartered Accountants of India (ICAI)"},
                  {"degree": "B.Com", "institution": "University of Mumbai"}],
    "locations": ["Mumbai, Maharashtra, India", "Pune, India"],
    "links": [],
    "email": "rohan.samplekar@example.com",
    "extra": {"current_ctc": "24 LPA", "expected_ctc": "32 LPA", "notice_period_days": 60},
}

# ---------------------------------------------------------------- r05 mechanical engineer (two-column layout)
_L = [
    "CONTACT", "daniel.ostrander@example.com", "Detroit, MI, USA", "linkedin.com/in/dan-ostrander-example", "",
    "SKILLS", "SolidWorks", "CATIA", "AutoCAD", "GD&T", "FEA", "ANSYS", "DFMEA", "Six Sigma",
    "Lean Manufacturing", "MATLAB", "Root Cause Analysis", "PLM", "", "EDUCATION", "B.S. Mechanical Engineering",
    "Fictional Tech University", "2014",
]
_R = [
    "EXPERIENCE", "Senior Mechanical Design Engineer", "Example Motors, Detroit, MI", "Feb 2019 – Present",
    "- Own brake-caliper design; GD&T and tolerance", "  stack-ups for 3 vehicle programs.",
    "- FEA in ANSYS cut bracket mass 12%.", "", "Mechanical Engineer",
    "Fictional Automotive Components, Troy, MI", "Jun 2014 – Jan 2019", "- 3D modelling in SolidWorks and CATIA;",
    "  DFMEA and root cause analysis.", "- Six Sigma Green Belt; led lean", "  manufacturing kaizen events.",
]
_rows = max(len(_L), len(_R))
_two_col = "\n".join(
    f"{(_L[i] if i < len(_L) else ''):<40}{(_R[i] if i < len(_R) else '')}".rstrip() for i in range(_rows)
)
RESUMES["r05_mechanical_engineer"] = f"""{BANNER}

DANIEL OSTRANDER
Senior Mechanical Design Engineer

{_two_col}
"""
TWO_COLUMN = {"r05_mechanical_engineer": (_L, _R)}  # used to render a true two-column PDF
GOLD["r05_mechanical_engineer"] = {
    "titles": ["Senior Mechanical Design Engineer", "Mechanical Engineer"],
    "total_years_experience": 12.4,  # Feb2019-Oct2026 93m + Jun2014-Jan2019 56m = 149m
    "seniority": "senior",
    "skills": ["SolidWorks", "CATIA", "AutoCAD", "GD&T", "FEA", "ANSYS", "DFMEA", "Six Sigma",
               "Lean Manufacturing", "MATLAB", "Root Cause Analysis", "PLM", "Tolerance Stack-up"],
    "industries": ["Automotive", "Manufacturing"],
    "education": [{"degree": "B.S. Mechanical Engineering", "institution": "Fictional Tech University"}],
    "locations": ["Detroit, MI, USA", "Troy, MI, USA"],
    "links": ["linkedin.com/in/dan-ostrander-example"],
    "email": "daniel.ostrander@example.com",
}

# ---------------------------------------------------------------- r06 digital marketing manager ("Mar'18-Jun'21" dates, inline headers)
RESUMES["r06_digital_marketing_manager"] = f"""{BANNER}

Aisha Placeholder — Digital Marketing Manager
Toronto, ON, Canada / aisha.placeholder@example.com / aisha-portfolio.example.com

About me: performance marketer who blends paid media with content. 10 years across retail and agencies.

Work History:
Digital Marketing Manager @ Example Retail Co. (Jul'21-Present)
  Run a CAD 4M/yr budget across Google Ads, Meta Ads and programmatic; own SEO and CRO roadmap.
  Built HubSpot marketing automation flows; email marketing revenue up 35%.
Digital Marketing Specialist @ Fictional Media Agency (Mar'18-Jun'21)
  SEM and social media marketing for 12 clients; Google Analytics reporting; A/B testing landing pages.
Marketing Coordinator @ Small Example Startup (Aug'16-Feb'18)
  Copywriting, content marketing and the company newsletter.

Skills: SEO, SEM, Google Ads, Google Analytics, Meta Ads, Content Marketing, Email Marketing, HubSpot, Marketing Automation, Social Media Marketing, CRO, A/B Testing, Copywriting

Education: BBA (Marketing), Fictional College of Commerce, 2016
Certifications: Google Ads Search Certification
"""
GOLD["r06_digital_marketing_manager"] = {
    "titles": ["Digital Marketing Manager", "Digital Marketing Specialist", "Marketing Coordinator"],
    "total_years_experience": 10.3,  # Jul2021-Oct2026 64m + Mar2018-Jun2021 40m + Aug2016-Feb2018 19m = 123m
    "seniority": "senior",
    "skills": ["SEO", "SEM", "Google Ads", "Google Analytics", "Meta Ads", "Content Marketing", "Email Marketing",
               "HubSpot", "Marketing Automation", "Social Media Marketing", "CRO", "A/B Testing", "Copywriting",
               "Programmatic Advertising"],
    "industries": ["Retail", "Marketing", "Advertising"],
    "education": [{"degree": "BBA (Marketing)", "institution": "Fictional College of Commerce"}],
    "locations": ["Toronto, ON, Canada"],
    "links": ["aisha-portfolio.example.com"],
    "email": "aisha.placeholder@example.com",
}

# ---------------------------------------------------------------- r07 data scientist EU (ISO / MM/YYYY dates, overlapping roles)
RESUMES["r07_data_scientist_eu"] = f"""{BANNER}

CURRICULUM VITAE

Personal information
Name: Lena Mustermann-Example
Address: Berlin, Germany
E-mail: lena.mustermann@example.com
GitHub: https://github.com/lena-example-ds
Languages: German (native), English (C1), Dutch (A2)

Work experience
09/2022 – present    Data Scientist, Example Mobility GmbH, Berlin (Germany)
                     Demand forecasting (time series forecasting) with PyTorch and scikit-learn;
                     feature pipelines in Spark and Airflow; model tracking in MLflow; Docker deployments.
2020-10 – 2022-08    Junior Data Scientist, Fictional Analytics B.V., Amsterdam (Netherlands)
                     NLP for customer-support ticket routing; Pandas, SQL, statistics.
2020-04 – 2021-03    Research Assistant (part-time), Example Technical University, Berlin
                     Deep learning experiments for traffic prediction.

Education and training
2018 – 2020          M.Sc. Data Science, Example Technical University Berlin
2015 – 2018          B.Sc. Mathematics, Fictional University of Leipzig

Digital skills
Python, PyTorch, scikit-learn, SQL, Spark, Pandas, NLP, Machine Learning, Deep Learning, Time Series Forecasting, MLflow, Airflow, Docker, Statistics
"""
GOLD["r07_data_scientist_eu"] = {
    "titles": ["Data Scientist", "Junior Data Scientist", "Research Assistant"],
    "total_years_experience": 6.6,  # Sep2022-Oct2026 50m + union(Apr2020-Aug2022) 29m = 79m
    "seniority": "mid",
    "skills": ["Python", "PyTorch", "scikit-learn", "SQL", "Spark", "Pandas", "NLP", "Machine Learning",
               "Deep Learning", "Time Series Forecasting", "MLflow", "Airflow", "Docker", "Statistics"],
    "industries": ["Mobility", "Analytics"],
    "education": [{"degree": "M.Sc. Data Science", "institution": "Example Technical University Berlin"},
                  {"degree": "B.Sc. Mathematics", "institution": "Fictional University of Leipzig"}],
    "locations": ["Berlin, Germany", "Amsterdam, Netherlands"],
    "links": ["github.com/lena-example-ds"],
    "email": "lena.mustermann@example.com",
}

# ---------------------------------------------------------------- r08 high-school teacher (full month names, student teaching under education)
RESUMES["r08_high_school_teacher"] = f"""{BANNER}

Thomas Sampleton
Mathematics Teacher | Boston, MA | thomas.sampleton@example.com

Teaching Experience

Example High School, Boston, MA
Mathematics Teacher & Department Head — September 2020 – Present
• Lead a 7-teacher math department; curriculum development for Algebra, Geometry and AP Calculus.
• Mentoring new teachers; rolled out Google Classroom and educational technology school-wide.

Fictional Public High School, Quincy, MA
Mathematics Teacher — August 2013 – June 2020
• Lesson planning, classroom management and differentiated instruction for grades 9–12.
• Designed student assessment rubrics; AP Calculus pass rate rose from 61% to 84%.

Education
M.Ed. Secondary Education, Fictional State University, 2013
   Student Teaching, Example Middle School, January 2013 – May 2013
B.A. Mathematics, Fictional State University, 2011

Certifications
Massachusetts Educator License — Mathematics (8–12)
"""
GOLD["r08_high_school_teacher"] = {
    "titles": ["Mathematics Teacher & Department Head", "Mathematics Teacher"],
    "total_years_experience": 13.1,  # Sep2020-Oct2026 74m + Aug2013-Jun2020 83m = 157m
    "seniority": "lead",
    "skills": ["Curriculum Development", "Lesson Planning", "Classroom Management", "Differentiated Instruction",
               "AP Calculus", "Algebra", "Geometry", "Google Classroom", "Student Assessment", "Mentoring",
               "Educational Technology"],
    "industries": ["Education"],
    "education": [{"degree": "M.Ed. Secondary Education", "institution": "Fictional State University"},
                  {"degree": "B.A. Mathematics", "institution": "Fictional State University"}],
    "locations": ["Boston, MA, USA", "Quincy, MA, USA"],
    "links": [],
    "email": "thomas.sampleton@example.com",
}

# which binary formats to generate (txt is always written)
FORMATS = {
    "r01_software_engineer": ["pdf"],
    "r02_product_manager": ["docx"],
    "r03_registered_nurse": ["pdf"],
    "r04_chartered_accountant_india": ["docx"],
    "r05_mechanical_engineer": ["pdf"],
    "r07_data_scientist_eu": ["pdf"],
}
