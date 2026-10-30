"""Generate the synthetic job-alert .eml fixtures in this directory.

FICTIONAL: every company, person, job id and tracking token here is invented. The layouts are modelled on the public
structure of each platform's alert emails (card = title link, company, location, extras), not copied from any real
inbox. Every message carries `X-Fixture: fictional`.

    .venv/bin/python tests/fixtures/alerts/make_fixtures.py

The .eml files are committed; the tests read them, not this script. Re-running is deterministic.
"""

from __future__ import annotations

from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

HERE = Path(__file__).parent
DATE = "Thu, 29 Oct 2026 06:30:00 +0000"


def write(name: str, sender: str, subject: str, html: str | None, text: str | None, cte: str) -> None:
    msg = EmailMessage(policy=SMTP)
    msg["From"] = sender
    msg["To"] = "sam.example@example.com"
    msg["Subject"] = subject
    msg["Date"] = DATE
    msg["Message-ID"] = f"<{name}@fixtures.joblens.invalid>"
    msg["X-Fixture"] = "fictional"
    if text is not None:
        msg.set_content(text, cte=cte)
    if html is not None:
        if text is not None:
            msg.add_alternative(html, subtype="html", cte=cte)
        else:
            msg.set_content(html, subtype="html", cte=cte)
    (HERE / f"{name}.eml").write_bytes(msg.as_bytes())


def page(body: str) -> str:
    return (
        "<!DOCTYPE html><html><head><meta charset='utf-8'><style>td{font-family:Arial}</style>"
        "<title>Alert</title></head><body><!-- FICTIONAL fixture -->"
        f"<div style='display:none;max-height:0;overflow:hidden'>Preheader text you never see</div>{body}"
        "</body></html>"
    )


# --- LinkedIn 1: HTML cards, "Company · Location" line ------------------------------------------------------------
LI_TRACK = "?trackingId=Zm9vYmFy%3D%3D&refId=QmF6cXV4&lipi=urn%3Ali%3Apage%3Aemail_email_job_alert_digest_01&midToken=AQH"


def li_card(jid: str, title: str, company: str, place: str, extra: str) -> str:
    href = f"https://www.linkedin.com/comm/jobs/view/{jid}/{LI_TRACK}"
    return f"""
<table role="presentation" width="100%"><tr>
 <td width="56"><a href="{href}"><img src="https://media.licdn.com/dms/image/fictional/logo.png" alt="{company}" width="48"></a></td>
 <td><a href="{href}" style="color:#0a66c2;font-weight:600">{title}</a>
  <p style="margin:0">{company} · {place}</p>
  <p style="margin:0;color:#666">{extra}</p></td>
</tr></table>"""


li1 = page(
    """<table width="600"><tr><td><h2>Your job alert for product manager in India</h2>
<p>4 new jobs match your preferences.</p></td></tr><tr><td>"""
    + li_card(
        "4012345678",
        "Senior Product Manager",
        "Fictionix Labs",
        "Mumbai, Maharashtra, India (Hybrid)",
        "Actively recruiting",
    )
    + li_card(
        "4012345679",
        "Product Manager, Payments",
        "Quillnet Fintech",
        "Bengaluru, Karnataka, India",
        "Easy Apply",
    )
    + li_card(
        "4012345680", "Group Product Manager – Growth", "Orbitale Commerce", "India (Remote)", "2 connections"
    )
    + li_card(
        "4012345681",
        "Associate Product Manager",
        "Tinkerpath Studios",
        "Pune, Maharashtra, India (On-site)",
        "Be an early applicant",
    )
    + """</td></tr><tr><td>
<a href="https://www.linkedin.com/comm/jobs/search?keywords=product%20manager&location=India&f_TPR=a1">See all jobs</a><br>
<a href="https://www.linkedin.com/comm/jobs/alerts?midToken=AQH">Manage job alerts</a> ·
<a href="https://www.linkedin.com/comm/psettings/email-unsubscribe?lipi=x&midToken=AQH">Unsubscribe</a> ·
<a href="https://www.linkedin.com/help/linkedin/answer/4788?lang=en">Help</a>
<p>This email was intended for Sam Example. © 2026 LinkedIn Corporation (fixture).</p></td></tr></table>"""
)
li1_text = """Your job alert for product manager in India
4 new jobs match your preferences.

Senior Product Manager
Fictionix Labs
Mumbai, Maharashtra, India (Hybrid)
View job: https://www.linkedin.com/comm/jobs/view/4012345678/?trackingId=Zm9vYmFy

(text part abbreviated in this fixture)
"""
write(
    "linkedin_cards",
    "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
    "“product manager”: Fictionix Labs - Senior Product Manager and 3 more",
    li1,
    li1_text,
    "quoted-printable",
)

# --- LinkedIn 2: text-only alert (base64) --------------------------------------------------------------------------
li2_text = """Your job alert for data engineer in Bengaluru
3 new jobs match your preferences.

Data Engineer II
Quokka Analytics
Bengaluru, Karnataka, India
View job: https://www.linkedin.com/comm/jobs/view/3901234567/?trackingId=AbC%3D%3D&refId=x1&lipi=urn%3Ali

---------------------------------------------------------

Senior Data Engineer
Marigold Systems
Bengaluru East, Karnataka, India
Actively recruiting
View job: https://www.linkedin.com/comm/jobs/view/3901234568/?trackingId=AbD%3D%3D&refId=x2

---------------------------------------------------------

Analytics Engineer
Pebblestone Health
Hybrid
View job: https://www.linkedin.com/comm/jobs/view/3901234569/?trackingId=AbE%3D%3D&refId=x3

---------------------------------------------------------

See all jobs: https://www.linkedin.com/comm/jobs/search?keywords=data%20engineer&location=Bengaluru
Unsubscribe: https://www.linkedin.com/comm/psettings/email-unsubscribe?lipi=y
Help: https://www.linkedin.com/help/linkedin/answer/67
© 2026 LinkedIn Corporation (fictional fixture)
"""
write(
    "linkedin_text",
    "LinkedIn <jobalerts-noreply@linkedin.com>",
    "“data engineer”: Quokka Analytics - Data Engineer II and 2 more",
    None,
    li2_text,
    "base64",
)

# --- LinkedIn 3: stacked layout (company and place on separate lines, salary, redirect-wrapped links) ------------
li3_cards = ""
for jid, title, company, place, sal in (
    (
        "4023456701",
        "Staff Software Engineer, Platform",
        "Northwind Robotics",
        "Hyderabad, Telangana, India",
        "₹45L/yr - ₹60L/yr",
    ),
    ("4023456702", "Engineering Manager", "Saffron Grid Energy", "Gurugram, Haryana, India (Hybrid)", ""),
):
    href = (
        "https://www.linkedin.com/redir/redirect?url=https%3A%2F%2Fwww.linkedin.com%2Fcomm%2Fjobs%2Fview%2F"
        f"{jid}%2F%3FtrackingId%3Dq1&urlhash=AbCd&trk=email_jobs"
    )
    li3_cards += f"""<div style="padding:12px;border-bottom:1px solid #eee">
 <a href="{href}"><img alt="" src="https://static.licdn.com/fictional.png"></a>
 <div><a href="{href}"><strong>{title}</strong></a></div>
 <div>{company}</div><div>{place}</div>{f"<div>{sal}</div>" if sal else ""}
 <div><a href="{href}">Apply now</a></div></div>"""
li3 = page(
    "<div><h1>New jobs for you</h1>"
    + li3_cards
    + """<p><a href="https://www.linkedin.com/comm/jobs/collections/recommended?trk=x">See more jobs</a> |
<a href="https://www.linkedin.com/comm/psettings/guest-email-unsubscribe?trk=x">Unsubscribe</a></p></div>"""
)
write(
    "linkedin_stacked",
    "LinkedIn Job Alerts <jobalerts-noreply@linkedin.com>",
    "Staff Software Engineer, Platform at Northwind Robotics and more",
    li3,
    None,
    "base64",
)


# --- Naukri 1: job alert table cards behind a click tracker (QP) ------------------------------------------------
def nk_url(slug: str, jid: str) -> str:
    from urllib.parse import quote

    target = f"https://www.naukri.com/job-listings-{slug}-{jid}?src=jobalert&sid=17300000001&xp=1&px=1"
    return "https://click.naukri.com/ct?q=" + "x9y8" + "&url=" + quote(target, safe="")


nk1_rows = ""
for slug, jid, title, company, rating, exp, sal, loc, posted in (
    (
        "senior-software-engineer-fictiva-softech-bengaluru-5-to-8-years",
        "281025500123",
        "Senior Software Engineer",
        "Fictiva Softech Pvt. Ltd.",
        "3.8 ★ | 210 Reviews",
        "5-8 Yrs",
        "₹ 18-25 Lacs PA",
        "Bengaluru, Hyderabad",
        "1 Day Ago",
    ),
    (
        "java-backend-developer-zephyrine-solutions-pune-3-to-6-years",
        "281025500456",
        "Java Backend Developer",
        "Zephyrine Solutions",
        "4.1 ★ | 88 Reviews",
        "3-6 Yrs",
        "Not disclosed",
        "Pune",
        "2 Days Ago",
    ),
    (
        "lead-qa-automation-engineer-brightloop-chennai-7-to-10-years",
        "281025500789",
        "Lead QA Automation Engineer",
        "Brightloop Technologies",
        "",
        "7-10 Yrs",
        "₹ 22-30 Lacs PA",
        "Chennai(Hybrid)",
        "Just Now",
    ),
):
    nk1_rows += f"""<tr><td style="padding:16px;border:1px solid #e7e7f1">
 <a href="{nk_url(slug, jid)}" style="font-size:16px;color:#275df5">{title}</a><br>
 <span style="color:#474d6a">{company}</span><br>
 {f"<span>{rating}</span><br>" if rating else ""}
 <table><tr><td>{exp}</td><td>{sal}</td><td>{loc}</td></tr></table>
 <span style="color:#8c8c8c">{posted}</span>
</td></tr>"""
nk1 = page(
    "<table width='600'><tr><td><h2>Jobs based on your profile</h2><p>Hi Sam, here are new jobs matching your saved"
    " alert “Software Engineer”.</p></td></tr>"
    + nk1_rows
    + """<tr><td><a href="https://click.naukri.com/ct?url=https%3A%2F%2Fwww.naukri.com%2Fmnjuser%2Frecommendedjobs">View All Jobs</a></td></tr>
<tr><td style="font-size:11px"><a href="https://www.naukri.com/mnjuser/settings/unsubscribe?id=abc">Unsubscribe</a> |
<a href="https://www.naukri.com/privacypolicy">Privacy Policy</a> | Info Edge (India) Ltd. (fictional fixture)</td></tr></table>"""
)
write(
    "naukri_jobalert",
    "Naukri Job Alert <jobalert@naukri.com>",
    "Senior Software Engineer at Fictiva Softech and 2 more jobs for you",
    nk1,
    None,
    "quoted-printable",
)

# --- Naukri 2: "recommended jobs" div cards, company above title, Apply buttons (base64) -------------------------
nk2_cards = ""
for slug, jid, title, company, exp, loc, sal in (
    (
        "data-scientist-lumora-analytics-mumbai-2-to-5-years",
        "301025900111",
        "Data Scientist",
        "Lumora Analytics",
        "2-5 Yrs",
        "Mumbai (All Areas)",
        "₹ 12-20 Lacs PA",
    ),
    (
        "ml-engineer-remote-kestrel-ai-0-to-3-years",
        "301025900222",
        "ML Engineer - Remote",
        "Kestrel AI Labs",
        "0-3 Yrs",
        "Remote",
        "",
    ),
):
    url = f"https://www.naukri.com/job-listings-{slug}-{jid}?src=recommended_mailer&utm_medium=email"
    nk2_cards += f"""<div class="card" style="margin:10px;padding:10px">
 <div style="font-weight:bold">{company}</div>
 <div><a href="{url}">{title}</a></div>
 <div>{exp} &nbsp;|&nbsp; {loc}</div>
 {f"<div>{sal}</div>" if sal else ""}
 <div><a href="{url}&action=apply" style="background:#275df5;color:#fff">Apply</a></div></div>"""
nk2 = page(
    "<div><p>Recommended jobs for you</p>"
    + nk2_cards
    + """<div><a href="https://www.naukri.com/mnjuser/recommendedjobs?src=mailer">See all recommended jobs</a></div>
<div><a href="https://www.naukri.com/nlogin/unsubscribe?mailer=reco">Unsubscribe</a></div></div>"""
)
write(
    "naukri_recommended",
    "Naukri <info@naukri.com>",
    "Data Scientist and other jobs recommended for you",
    nk2,
    "Recommended jobs for you. Open this email in an HTML-capable client.",
    "base64",
)

# --- Indeed (QP) ---------------------------------------------------------------------------------------------------
in_cards = ""
for jk, title, company, loc, sal, snippet, when in (
    (
        "4f3c2a1b0d9e8f7a",
        "Backend Engineer (Python)",
        "Cobaltwave Software",
        "Pune, Maharashtra",
        "₹70,000 - ₹1,10,000 a month",
        "Design and build Python services on AWS; work with product teams to ship features every week to customers.",
        "Just posted",
    ),
    (
        "a1b2c3d4e5f60718",
        "Site Reliability Engineer",
        "Hollowpine Networks",
        "Remote",
        "",
        "Own our observability stack and on-call rotations across three regions with a small and friendly team.",
        "3 days ago",
    ),
):
    href = f"https://in.indeed.com/rc/clk/dl?jk={jk}&from=ja&qd=AbCdEf&rd=XyZ&tk=1hfictional&alid=5f00&utm_campaign=job_alerts"
    in_cards += f"""<table width="100%" style="margin-bottom:18px"><tr><td>
 <a href="{href}" style="font-size:18px;font-weight:bold;color:#2557a7">{title}</a></td></tr>
 <tr><td>{company}</td></tr><tr><td>{loc}</td></tr>
 {f"<tr><td>{sal}</td></tr>" if sal else ""}
 <tr><td><span>Easily apply</span></td></tr>
 <tr><td style="color:#595959">{snippet}</td></tr>
 <tr><td style="color:#767676">{when}</td></tr></table>"""
indeed = page(
    "<table width='600'><tr><td><h1>2 new python developer jobs in India</h1></td></tr><tr><td>"
    + in_cards
    + """</td></tr><tr><td><a href="https://in.indeed.com/jobs?q=python+developer&l=India&from=ja">See more jobs</a></td></tr>
<tr><td><a href="https://in.indeed.com/alert/unsubscribe?alid=5f00">Unsubscribe</a> · <a href="https://in.indeed.com/legal">Terms</a></td></tr></table>"""
)
write(
    "indeed_alert",
    "Indeed <alert@indeed.com>",
    "2 new python developer jobs in India",
    indeed,
    "2 new python developer jobs in India (text part omitted in this fixture)",
    "quoted-printable",
)

# --- Glassdoor (base64): company with rating above the title ------------------------------------------------------
gd_cards = ""
for href, company, rating, title, loc, sal, age in (
    (
        "https://www.glassdoor.co.in/job-listing/j?jl=1009512345678&utm_source=jobsAlert&utm_medium=email&src=GD_JOB_AD",
        "Nimbus Fictional Corp",
        "4.1 ★",
        "Data Analyst",
        "Bengaluru",
        "₹6L - ₹9L (Employer est.)",
        "24h",
    ),
    (
        "https://www.glassdoor.co.in/partner/jobListing.htm?pos=102&ao=1110586&s=362&guid=0000018f&src=GD_JOB_AD&t=ESR&jobListingId=1009587654321&utm_campaign=jobAlertAlert",
        "Verdant Loop Pvt Ltd",
        "3.6 ★",
        "Business Intelligence Developer",
        "Noida",
        "",
        "3d",
    ),
    (
        "https://www.glassdoor.co.in/job-listing/j?jl=1009500000042&utm_source=jobsAlert",
        "Aurora Fictive Health",
        "",
        "Senior Analyst, Insights",
        "Remote",
        "₹15L - ₹22L (Glassdoor est.)",
        "30d+",
    ),
):
    gd_cards += f"""<tr><td style="padding:12px 0">
 <table><tr><td><img src="https://media.glassdoor.com/fictional_logo.png" alt="logo" width="40"></td>
 <td><div style="font-size:13px">{company}{f" {rating}" if rating else ""}</div>
 <div><a href="{href}" style="font-weight:bold">{title}</a></div>
 <div>{loc}</div>{f"<div>{sal}</div>" if sal else ""}
 <div style="color:#888">{age}</div></td></tr></table></td></tr>"""
gd = page(
    "<table width='600'><tr><td><h2>Data Analyst jobs in India</h2><p>3 new jobs</p></td></tr>"
    + gd_cards
    + """<tr><td><a href="https://www.glassdoor.co.in/Job/india-data-analyst-jobs-SRCH_IL.0,5_IN115_KO6,18.htm?utm_source=jobsAlert">See All Jobs</a></td></tr>
<tr><td><a href="https://www.glassdoor.co.in/member/account/emailSettings_input.htm">Email settings</a> |
<a href="https://www.glassdoor.co.in/unsubscribe.htm?t=abc">Unsubscribe</a></td></tr></table>"""
)
write(
    "glassdoor_alert",
    "Glassdoor Jobs <noreply@glassdoor.com>",
    "Nimbus Fictional Corp is hiring for Data Analyst. Apply Now.",
    gd,
    None,
    "base64",
)

# --- Wellfound (QP): company + tagline, title, salary/equity, "Remote (India) • Full-time" -----------------------
wf_cards = ""
for jid, slug, company, tagline, title, comp, loc in (
    (
        "2891234",
        "senior-backend-engineer",
        "Fictiq",
        "AI copilots for fictional logistics teams",
        "Senior Backend Engineer",
        "$40k – $60k • 0.1% – 0.5%",
        "Remote (India) • Full-time",
    ),
    (
        "2891299",
        "founding-frontend-engineer",
        "Lanternfish",
        "Open-source analytics for tiny shops",
        "Founding Frontend Engineer",
        "₹30L – ₹45L • 0.5% – 1.0%",
        "Bengaluru • Full-time",
    ),
):
    wf_cards += f"""<div style="border:1px solid #ddd;margin:12px 0;padding:12px">
 <div><a href="https://wellfound.com/company/{company.lower()}?utm_source=jobs_digest&utm_medium=email">{company}</a></div>
 <div style="color:#666">{tagline}</div>
 <div><a href="https://wellfound.com/jobs/{jid}-{slug}?utm_campaign=jobs_digest&utm_medium=email&utm_source=wellfound">{title}</a></div>
 <div>{comp}</div><div>{loc}</div>
 <div><a href="https://wellfound.com/jobs/{jid}-{slug}?utm_campaign=jobs_digest&apply=1">View job</a></div></div>"""
wf = page(
    "<div><h2>New jobs at startups that match your preferences</h2>"
    + wf_cards
    + """<p><a href="https://wellfound.com/jobs?utm_source=jobs_digest">Browse all jobs</a> ·
<a href="https://wellfound.com/settings/notifications?utm_source=jobs_digest">Notification settings</a> ·
<a href="https://wellfound.com/unsubscribe?token=abc">Unsubscribe</a></p></div>"""
)
write(
    "wellfound_digest",
    "Wellfound <team@hi.wellfound.com>",
    "Fictiq and 1 other startup are hiring",
    wf,
    None,
    "quoted-printable",
)

# --- Instahyre (base64) ----------------------------------------------------------------------------------------------
ih_cards = ""
for jid, slug, title, company, loc, exp in (
    (
        "312345",
        "backend-engineer-at-fictora-technologies-bangalore",
        "Backend Engineer",
        "Fictora Technologies",
        "Bangalore, Chennai",
        "3 - 6 years",
    ),
    (
        "312377",
        "product-designer-at-plumeria-labs-mumbai",
        "Product Designer",
        "Plumeria Labs",
        "Mumbai",
        "2 - 4 years",
    ),
):
    url = f"https://www.instahyre.com/job-{jid}-{slug}/?utm_source=email&utm_medium=opportunity_mailer"
    ih_cards += f"""<tr><td style="padding:14px;border-bottom:1px solid #eee">
 <div style="font-size:12px;color:#888">{company}</div>
 <div><a href="{url}" style="font-size:16px">{title}</a></div>
 <div>📍 {loc}</div><div>{exp}</div>
 <div><a href="{url}">View &amp; Apply</a></div></td></tr>"""
ih = page(
    "<table width='600'><tr><td><p>Hi Sam, companies are looking for candidates like you!</p></td></tr>"
    + ih_cards
    + """<tr><td><a href="https://www.instahyre.com/candidate/opportunities/?utm_source=email">View all opportunities</a></td></tr>
<tr><td><a href="https://www.instahyre.com/candidate/settings/?unsubscribe=1">Unsubscribe</a></td></tr></table>"""
)
write(
    "instahyre_opportunities",
    "Instahyre <noreply@instahyre.com>",
    "New opportunities: Backend Engineer at Fictora Technologies",
    ih,
    None,
    "base64",
)

# --- foundit (QP) ------------------------------------------------------------------------------------------------
fi_cards = ""
for slug, jid, title, company, loc, exp, sal, posted in (
    (
        "senior-data-analyst-fictlytics-bengaluru",
        "34567890",
        "Senior Data Analyst",
        "Fictlytics Services",
        "Bengaluru",
        "4-7 Years",
        "Not Specified",
        "Posted 2 days ago",
    ),
    (
        "cloud-architect-azurine-systems-hyderabad",
        "34567999",
        "Cloud Architect",
        "Azurine Systems",
        "Hyderabad / Secunderabad",
        "10-15 Years",
        "₹ 35-50 LPA",
        "Posted today",
    ),
):
    url = f"https://www.foundit.in/job/{slug}-{jid}?utm_source=jobalert&utm_medium=email&searchId=abc"
    fi_cards += f"""<table width="100%" style="border:1px solid #eee;margin:8px 0"><tr><td>
 <h3 style="margin:0"><a href="{url}">{title}</a></h3>
 <p style="margin:0">{company}</p>
 <p style="margin:0">{loc}</p><p style="margin:0">{exp}</p><p style="margin:0">{sal}</p>
 <p style="margin:0;color:#999">{posted}</p></td></tr></table>"""
fi = page(
    "<div><h2>Jobs matching your alert</h2>"
    + fi_cards
    + """<p><a href="https://www.foundit.in/srp/results?query=data%20analyst&utm_source=jobalert">View more jobs</a></p>
<p><a href="https://www.foundit.in/seeker/settings/alerts?unsub=1">Manage alerts</a></p></div>"""
)
write(
    "foundit_alert",
    "foundit <jobalerts@foundit.in>",
    "2 new jobs matching your alert: data analyst",
    fi,
    None,
    "quoted-printable",
)

# --- iimjobs (QP): company inside the title, "Company - Title (x-y yrs)" -----------------------------------------
iim = page(
    """<table><tr><td><h3>Jobs for you</h3></td></tr>
<tr><td><a href="https://www.iimjobs.com/j/fictiva-capital-vice-president-product-strategy-8-12-yrs-1234567.html?ref=jobmailer">Fictiva Capital - Vice President - Product Strategy (8-12 yrs)</a><br>Mumbai<br>Posted: 2 days ago</td></tr>
<tr><td><a href="https://www.iimjobs.com/j/emberlane-consumer-category-manager-4-7-yrs-1234599.html?ref=jobmailer">Emberlane Consumer - Category Manager (4-7 yrs)</a><br>Gurgaon/Gurugram<br>Posted: 5 days ago</td></tr>
<tr><td><a href="https://www.iimjobs.com/jobfeed?ref=jobmailer">View all jobs</a> | <a href="https://www.iimjobs.com/unsubscribe?u=1">Unsubscribe</a></td></tr></table>"""
)
write(
    "iimjobs_mailer", "iimjobs <jobs@iimjobs.com>", "Jobs for you on iimjobs", iim, None, "quoted-printable"
)

# --- non-alerts: a newsletter with links to blog posts and a LinkedIn notification without jobs ------------------
news = page(
    """<h1>The Fictional Careers Digest</h1>
<p>Five tips for your next interview. <a href="https://digest.fictional-careers.example/blog/interview-tips">Read more</a></p>
<p>We are hiring a Senior Editor! <a href="https://digest.fictional-careers.example/careers/senior-editor">Apply now</a></p>
<p>Follow us: <a href="https://www.linkedin.com/company/fictional-careers-digest">LinkedIn</a></p>
<p><a href="https://digest.fictional-careers.example/unsubscribe">Unsubscribe</a></p>"""
)
write(
    "non_alert_newsletter",
    "Fictional Careers Digest <news@fictional-careers.example>",
    "This week: interview tips and more",
    news,
    "Five tips for your next interview: https://digest.fictional-careers.example/blog/interview-tips",
    "quoted-printable",
)
li_notif = page(
    """<p>You appeared in 9 searches this week</p>
<p><a href="https://www.linkedin.com/comm/me/search-appearances?trk=x">See who's looking</a></p>
<p><a href="https://www.linkedin.com/comm/jobs/search?keywords=engineer">Jobs for you</a></p>
<p><a href="https://www.linkedin.com/comm/psettings/email-unsubscribe?x=1">Unsubscribe</a></p>"""
)
write(
    "non_alert_linkedin_notification",
    "LinkedIn <notifications-noreply@linkedin.com>",
    "You appeared in 9 searches this week",
    li_notif,
    None,
    "base64",
)

if __name__ == "__main__":
    print("fixtures written to", HERE)

# =================================================================================================================
# HOLD-OUT fixtures: written after the parser was tuned on the fixtures above, with hand-written expectations, to
# measure first-try accuracy on layouts the parser had not seen (docs/user-sync.md reports the before-fix numbers).
# =================================================================================================================

# A LinkedIn alert the user forwarded from Gmail: Google redirect links, "Promoted", alumni line, no " · " line.
fwd_cards = ""
for jid, title, company, place in (
    ("4034567811", "Senior iOS Engineer", "Wrenfield Mobility", "Chennai, Tamil Nadu, India"),
    ("4034567812", "Principal Engineer, Payments", "Halcyon Pay", "Bengaluru, Karnataka, India (Hybrid)"),
):
    target = f"https://www.linkedin.com/comm/jobs/view/{jid}/?trackingId=w1%3D&refId=r1"
    from urllib.parse import quote as _quote

    href = f"https://www.google.com/url?q={_quote(target, safe='')}&source=gmail&ust=1730000000&usg=AOvVaw0fictional"
    fwd_cards += f"""<table><tr><td><a href="{href}" target="_blank"><b>{title}</b></a></td></tr>
<tr><td>{company}</td></tr><tr><td>{place}</td></tr><tr><td>Promoted</td></tr>
<tr><td>1 school alum works here</td></tr></table>"""
fwd = page(
    """<div dir="ltr">FYI<br><div class="gmail_quote"><div dir="ltr" class="gmail_attr">---------- Forwarded message ---------<br>
From: <strong>LinkedIn Job Alerts</strong> &lt;jobalerts-noreply@linkedin.com&gt;<br>Date: Wed, 28 Oct 2026<br>
Subject: “ios engineer”: Wrenfield Mobility and 1 more<br></div><blockquote>"""
    + fwd_cards
    + """<a href="https://www.google.com/url?q=https://www.linkedin.com/comm/jobs/search?keywords%3Dios&source=gmail">See all jobs</a>
</blockquote></div></div>"""
)
write(
    "holdout_linkedin_forwarded",
    "Sam Example <sam.example@example.com>",
    "Fwd: “ios engineer”: Wrenfield Mobility and 1 more",
    fwd,
    None,
    "quoted-printable",
)

# Indeed text-only alert.
in_text = """New jobs matching data analyst in Hyderabad

Junior Data Analyst
Tallowmere Retail - Hyderabad, Telangana
₹3,50,000 - ₹5,00,000 a year
https://in.indeed.com/rc/clk/dl?jk=0a1b2c3d4e5f6a7b&from=ja&tk=1hx

Data Analyst - Supply Chain
Cindervale Logistics - Remote
Easily apply
https://in.indeed.com/rc/clk/dl?jk=9f8e7d6c5b4a3f2e&from=ja&tk=1hy

Unsubscribe: https://in.indeed.com/alert/unsubscribe?alid=77
"""
write(
    "holdout_indeed_text",
    "Indeed <alert@indeed.com>",
    "New data analyst jobs in Hyderabad",
    None,
    in_text,
    "base64",
)

# Cutshort digest (no Cutshort fixture existed while tuning).
cs = page(
    """<h2>Jobs picked for you</h2>
<div><a href="https://cutshort.io/job/Senior-Golang-Developer-Bengaluru-Bangalore-Gossamer-Cloud-x7Yq2LmN?utm_source=email_digest">Senior Golang Developer</a>
<div>Gossamer Cloud</div><div>Bengaluru (Bangalore)</div><div>4 - 8 yrs</div><div>₹25L - ₹40L / yr</div></div>
<div><a href="https://cutshort.io/job/DevOps-Engineer-Remote-Fernhill-Data-p3Kd9WvB?utm_source=email_digest">DevOps Engineer</a>
<div>Fernhill Data</div><div>Remote only</div><div>3 - 5 yrs</div></div>
<p><a href="https://cutshort.io/jobs?utm_source=email_digest">See more jobs</a> <a href="https://cutshort.io/profile/settings">Settings</a></p>"""
)
write(
    "holdout_cutshort", "Cutshort <jobs@cutshort.io>", "2 jobs picked for you", cs, None, "quoted-printable"
)
