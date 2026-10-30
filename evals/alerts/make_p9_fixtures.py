"""Generate the P9 alert-parser fixtures: hold-out (holdout_p9_*) and DEV (dev_p9_*) emails.

FICTIONAL: every company, person, job id and tracking token is invented; non-platform domains are example.com /
example.net / .invalid. Every message carries `X-Fixture: fictional`. The .json expectations are NOT generated
here: they were written by hand from the email content (see evals/alerts/HOLDOUT_P9.md).

    .venv/bin/python evals/alerts/make_p9_fixtures.py --holdout   # hold-out set
    .venv/bin/python evals/alerts/make_p9_fixtures.py --dev       # DEV set

The .eml files are committed; the tests read them, not this script. Re-running is deterministic.
"""

from __future__ import annotations

import argparse
from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path
from urllib.parse import quote

OUT = Path(__file__).resolve().parents[2] / "tests" / "fixtures" / "alerts"


def build(
    name: str,
    sender: str,
    subject: str,
    date: str,
    *,
    text: str | None = None,
    html: str | None = None,
    cte: str = "quoted-printable",
    to: str = "sam.example@example.com",
) -> EmailMessage:
    msg = EmailMessage(policy=SMTP)
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = date
    msg["Message-ID"] = f"<{name}@fixtures.joblens.invalid>"
    msg["X-Fixture"] = "fictional"
    if text is not None:
        msg.set_content(text, cte=cte)
    if html is not None:
        if text is not None:
            msg.add_alternative(html, subtype="html", cte=cte)
        else:
            msg.set_content(html, subtype="html", cte=cte)
    return msg


def save(name: str, msg: EmailMessage) -> None:
    (OUT / f"{name}.eml").write_bytes(msg.as_bytes())
    print("wrote", name)


def enc(url: str) -> str:
    return quote(url, safe="")


def page(body: str, lang: str = "en") -> str:
    return (
        f"<!DOCTYPE html><html lang='{lang}'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width'><style>td{font-family:Helvetica,Arial}</style>"
        "<title>Job alert</title></head><body><!-- FICTIONAL fixture -->"
        f"{body}</body></html>"
    )


# =================================================================================================================
# HOLD-OUT
# =================================================================================================================


def holdout() -> None:
    # 1. Naukri, plain text only, quoted-printable, click-tracker links, "a | b | c" meta rows -------------------
    n1 = "https://www.naukri.com/job-listings-senior-data-engineer-quorvane-analytics-bengaluru-5-to-9-years-301026901234?src=jobalert&sid=17300000001"
    n2 = "https://www.naukri.com/job-listings-data-engineer-streaming-tessaract-mobility-pune-3-to-6-years-301026905678?src=jobalert"
    text = f"""Hi Sam,

Here are the latest jobs matching your preferences for "Data Engineer".

1. Senior Data Engineer
Quorvane Analytics Pvt. Ltd.
5-9 Yrs | 20-32 Lacs P.A. | Bengaluru, Hyderabad
Posted: 3 Days Ago
Apply: https://click.naukri.com/clk?url={enc(n1)}&e=sam%40example.com

2. Data Engineer - Streaming
Tessaract Mobility
3-6 Yrs | Not disclosed | Pune(Hybrid)
Posted: Today
Apply: https://click.naukri.com/clk?url={enc(n2)}&e=sam%40example.com

View all 24 jobs: https://www.naukri.com/mnjuser/recommendedjobs
Manage alerts: https://www.naukri.com/mnjuser/jobalerts?unsubscribe=1

This is a system generated mail (FICTIONAL fixture). Please do not reply.
"""
    save(
        "holdout_p9_naukri_plaintext_qp",
        build(
            "holdout_p9_naukri_plaintext_qp",
            "Naukri Job Alert <jobalert@naukri.com>",
            '2 new jobs for "Data Engineer"',
            "Fri, 30 Oct 2026 08:00:00 +0530",
            text=text,
            cte="quoted-printable",
        ),
    )

    # 2. LinkedIn newer template: div cards, non-ASCII, EUR salary, multipart/alternative, base64 ---------------
    def li(jid: str, n: int) -> str:
        return (
            f"https://www.linkedin.com/comm/jobs/view/{jid}/?trackingId=dGVzdA%3D%3D&refId=cmVm{n}"
            "&lipi=urn%3Ali%3Apage%3Aemail_email_job_alert_digest_01%3Bfictional"
            f"&midToken=AQFict&midSig=0fict&trk=eml-email_job_alert_digest_01-job_card-{n}-jobcard_body&eid=fict"
        )

    def li_card(jid: str, n: int, title: str, company: str, place: str, extras: list[str]) -> str:
        ex = "".join(f'<div style="font-size:12px;color:#56687a">{e}</div>' for e in extras)
        return f"""
<div style="padding:16px 0;border-bottom:1px solid #e8e8e8">
 <a href="{li(jid, n)}" style="float:left;margin-right:12px"><img src="https://static.example.com/logo{n}.png" alt="{company}" width="48" height="48"></a>
 <div style="overflow:hidden">
  <a href="{li(jid, n)}" style="text-decoration:none"><span style="font-size:16px;font-weight:600;color:#0a66c2">{title}</span></a>
  <div style="font-size:14px;color:#1f1f1f">{company} · {place}</div>
  {ex}
 </div>
</div>"""

    html = page(
        '<div style="display:none;max-height:0;overflow:hidden">Neue Jobs für dich – FICTIONAL preheader</div>'
        '<div style="max-width:600px;margin:0 auto">'
        '<div style="font-size:20px;font-weight:600">Your job alert for software engineer in Germany</div>'
        '<div style="color:#56687a">3 new jobs match your preferences.</div>'
        + li_card(
            "4051234567",
            0,
            "Backend Engineer (Kotlin)",
            "Kühn &amp; Söhne Software",
            "München, Bayern, Deutschland (Hybrid)",
            ["€65K/yr - €80K/yr", "Easy Apply"],
        )
        + li_card(
            "4051234590",
            1,
            "Senior Site Reliability Engineer",
            "Æblegård Systems ApS",
            "Berlin, Germany (Remote)",
            ["Actively recruiting", "2 company alumni work here"],
        )
        + li_card(
            "4051234612",
            2,
            "Staff Software Engineer, Payments",
            "Nordlys Betalinger",
            "Hamburg, Deutschland",
            ["Promoted"],
        )
        + '<div style="padding:16px 0"><a href="https://www.linkedin.com/comm/jobs/search?keywords=software%20engineer'
        '&location=Germany&trk=eml-fict">See all jobs</a></div>'
        '<div style="font-size:12px;color:#888">This email was intended for Sam Example. '
        '<a href="https://www.linkedin.com/comm/jobs/alerts?trk=eml-fict">Manage job alerts</a> · '
        '<a href="https://www.linkedin.com/comm/psettings/email-unsubscribe?lipi=fict">Unsubscribe</a><br>'
        "© 2026 FICTIONAL fixture.</div></div>"
    )
    text = f"""Your job alert for software engineer in Germany
3 new jobs match your preferences.

Backend Engineer (Kotlin)
Kühn & Söhne Software
München, Bayern, Deutschland (Hybrid)
View job: {li("4051234567", 0)}

---------------------------------------------------------

Senior Site Reliability Engineer
Æblegård Systems ApS
Berlin, Germany (Remote)
View job: {li("4051234590", 1)}

---------------------------------------------------------

Staff Software Engineer, Payments
Nordlys Betalinger
Hamburg, Deutschland
View job: {li("4051234612", 2)}

---------------------------------------------------------

See all jobs: https://www.linkedin.com/comm/jobs/search?keywords=software%20engineer&location=Germany
Unsubscribe: https://www.linkedin.com/comm/psettings/email-unsubscribe?lipi=fict
"""
    save(
        "holdout_p9_linkedin_newtemplate_b64",
        build(
            "holdout_p9_linkedin_newtemplate_b64",
            "LinkedIn <jobs-listings@linkedin.com>",
            "Backend Engineer (Kotlin) bei Kühn & Söhne Software und 2 weitere",
            "Thu, 29 Oct 2026 18:05:00 -0700",
            text=text,
            html=html,
            cte="base64",
        ),
    )

    # 3. Indeed alert forwarded from Outlook, SafeLinks-wrapped links, multipart/alternative ------------------------
    def safelink(u: str) -> str:
        return (
            f"https://apc01.safelinks.protection.outlook.com/?url={enc(u)}"
            "&data=05%7C02%7Cpriya.example%40example.com%7Cfict0001%7C0%7C0%7C638600000000000000%7CUnknown"
            "&sdata=RmljdGlvbmFsU2lnbmF0dXJl%3D&reserved=0"
        )

    i1 = "https://in.indeed.com/rc/clk?jk=5d4c3b2a1f0e9d8c&from=ja&qd=fictionalqd&rd=1&tk=1hfict001&alid=fictalert"
    i2 = "https://in.indeed.com/rc/clk?jk=7e6f5a4b3c2d1e0f&from=ja&qd=fictionalqd&rd=1&tk=1hfict001&alid=fictalert"
    html = page(
        '<div class="WordSection1"><p class="MsoNormal">Hi Sam, can you look at these two? &#8211; Priya</p>'
        '<p class="MsoNormal">&nbsp;</p>'
        '<div style="border:none;border-top:solid #E1E1E1 1.0pt;padding:3.0pt 0in 0in 0in">'
        '<p class="MsoNormal"><b>From:</b> Indeed &lt;alert@indeed.com&gt;<br><b>Sent:</b> Wednesday, October 28, '
        "2026 9:12 AM<br><b>To:</b> priya.example@example.com<br><b>Subject:</b> 2 new jobs for "
        "&quot;accountant&quot; in Mumbai</p></div>"
        '<p class="MsoNormal">&nbsp;</p>'
        '<table class="MsoNormalTable" border="0" cellpadding="0" width="100%"><tr><td>'
        '<p class="MsoNormal"><b>2 new jobs for accountant in Mumbai, Maharashtra</b></p></td></tr>'
        '<tr><td style="padding:12px 0">'
        f'<p class="MsoNormal"><a href="{safelink(i1)}"><b><span style="color:#2557A7">Accounts Executive</span></b></a></p>'
        '<p class="MsoNormal">Marigold Fintrade LLP</p>'
        '<p class="MsoNormal">Andheri East, Mumbai, Maharashtra</p>'
        '<p class="MsoNormal">₹25,000 - ₹35,000 a month</p>'
        '<p class="MsoNormal"><span style="color:#767676">Easily apply</span></p>'
        '<p class="MsoNormal"><span style="color:#595959">Maintain books of accounts, reconcile bank '
        "statements and prepare monthly MIS reports for the finance team.</span></p></td></tr>"
        '<tr><td style="padding:12px 0">'
        f'<p class="MsoNormal"><a href="{safelink(i2)}"><b><span style="color:#2557A7">Senior Accountant (GST &amp; TDS)</span></b></a></p>'
        '<p class="MsoNormal">Saffron Ledger Advisors</p>'
        '<p class="MsoNormal">Mumbai, Maharashtra</p>'
        '<p class="MsoNormal"><span style="color:#595959">Handle GST returns, TDS filings and statutory '
        "audits for a portfolio of mid-size clients.</span></p></td></tr>"
        f'<tr><td><p class="MsoNormal"><a href="{safelink("https://in.indeed.com/jobs?q=accountant&l=Mumbai&from=ja")}">'
        "See more jobs</a> | "
        f'<a href="{safelink("https://in.indeed.com/alert/unsubscribe?token=fict")}">Unsubscribe</a></p>'
        "</td></tr></table></div>"
    )
    text = f"""Hi Sam, can you look at these two? – Priya

From: Indeed <alert@indeed.com>
Sent: Wednesday, October 28, 2026 9:12 AM
To: priya.example@example.com
Subject: 2 new jobs for "accountant" in Mumbai

2 new jobs for accountant in Mumbai, Maharashtra

Accounts Executive<{safelink(i1)}>
Marigold Fintrade LLP
Andheri East, Mumbai, Maharashtra
₹25,000 - ₹35,000 a month
Easily apply
Maintain books of accounts, reconcile bank statements and prepare monthly MIS reports for the finance team.

Senior Accountant (GST & TDS)<{safelink(i2)}>
Saffron Ledger Advisors
Mumbai, Maharashtra
Handle GST returns, TDS filings and statutory audits for a portfolio of mid-size clients.

See more jobs<{safelink("https://in.indeed.com/jobs?q=accountant&l=Mumbai&from=ja")}>
"""
    save(
        "holdout_p9_indeed_outlook_fwd",
        build(
            "holdout_p9_indeed_outlook_fwd",
            "Priya Example <priya.example@example.com>",
            'FW: 2 new jobs for "accountant" in Mumbai',
            "Thu, 29 Oct 2026 11:20:00 +0530",
            text=text,
            html=html,
            cte="quoted-printable",
        ),
    )

    # 4. Glassdoor (US) digest with ONE job, partner/jobListing.htm URL, rating, QP ----------------------------------
    g1 = (
        "https://www.glassdoor.com/partner/jobListing.htm?pos=101&ao=1136043&s=362&guid=0000018fictional"
        "&src=GD_JOB_AD&t=ESR&vt=e&cs=1_fict&cb=1730000000&jobListingId=1009601234567&jrtk=5-fict"
    )
    html = page(
        '<table width="100%" style="max-width:600px"><tr><td style="font-size:22px">'
        "A new Data Scientist job for you</td></tr>"
        '<tr><td><table width="100%" style="border:1px solid #ddd;border-radius:8px"><tr>'
        f'<td width="56" valign="top"><a href="{g1}"><img src="https://static.example.com/gd-logo.png" alt="" width="48"></a></td>'
        '<td valign="top">'
        '<div style="font-size:13px">Pinecrest Fictive Labs 4.2 ★</div>'
        f'<div><a href="{g1}" style="font-size:16px;font-weight:bold;color:#0caa41">Data Scientist</a></div>'
        '<div style="font-size:13px">Austin, TX</div>'
        '<div style="font-size:13px">$118K - $152K (Glassdoor est.)</div>'
        '<div style="font-size:12px;color:#666">Easy Apply</div>'
        '<div style="font-size:12px;color:#666">2d</div>'
        "</td></tr></table></td></tr>"
        '<tr><td style="padding-top:16px"><a href="https://www.glassdoor.com/Job/austin-data-scientist-jobs-'
        'SRCH_IL.0,6_IC1139761_KO7,21.htm?src=GD_JOB_AD">See more jobs</a></td></tr>'
        '<tr><td style="font-size:11px;color:#999">FICTIONAL fixture. '
        '<a href="https://www.glassdoor.com/profile/emailSettings.htm?unsub=fict">Unsubscribe</a></td></tr></table>'
    )
    save(
        "holdout_p9_glassdoor_single_qp",
        build(
            "holdout_p9_glassdoor_single_qp",
            "Glassdoor Jobs <noreply@glassdoor.com>",
            "Data Scientist at Pinecrest Fictive Labs",
            "Thu, 29 Oct 2026 14:00:00 +0000",
            html=html,
            cte="quoted-printable",
        ),
    )

    # 5. Wellfound: company row with tagline + job row, non-ASCII companies, EUR, employment pieces, QP -------------
    w1 = "https://wellfound.com/jobs/3012345-robotics-software-engineer?utm_source=job_alert&utm_medium=email&utm_campaign=fict"
    w2 = "https://wellfound.com/jobs/3012388-senior-product-designer?utm_source=job_alert&utm_medium=email&utm_campaign=fict"

    def wf(company_slug: str, company: str, tagline: str, url: str, title: str, comp: str, meta: str) -> str:
        return f"""
<table width="100%" cellpadding="0" cellspacing="0" style="margin-bottom:20px;border:1px solid #eee"><tr><td style="padding:12px">
 <a href="https://wellfound.com/company/{company_slug}?utm_source=job_alert" style="font-weight:bold;color:#000">{company}</a>
 <div style="color:#666;font-size:13px">{tagline}</div>
 <div style="margin-top:8px"><a href="{url}" style="font-size:15px;color:#0f6fff">{title}</a></div>
 <div style="font-size:13px">{comp}</div>
 <div style="font-size:13px;color:#666">{meta}</div>
</td></tr></table>"""

    html = page(
        "<div style='max-width:560px'><h2 style='font-size:18px'>New jobs matching your preferences</h2>"
        + wf(
            "nandu-robotics",
            "Ñandú Robotics",
            "Autonomous farm robots for smallholders",
            w1,
            "Robotics Software Engineer",
            "₹28L – ₹42L • 0.05% – 0.2%",
            "Bengaluru • Full-time • 3 years of exp",
        )
        + wf(
            "cooperatief-fietslab",
            "Coöperatief Fietslab",
            "Bike-sharing software for small towns",
            w2,
            "Senior Product Designer",
            "€70k – €90k",
            "Remote (Europe) • Contract",
        )
        + "<p><a href='https://wellfound.com/jobs?utm_source=job_alert'>Browse all jobs</a> · "
        "<a href='https://wellfound.com/settings/notifications?utm_source=job_alert'>Email settings</a></p>"
        "<p style='font-size:11px;color:#999'>FICTIONAL fixture.</p></div>"
    )
    save(
        "holdout_p9_wellfound_tagline_qp",
        build(
            "holdout_p9_wellfound_tagline_qp",
            "Wellfound <team@hi.wellfound.com>",
            "2 new jobs: Robotics Software Engineer at Ñandú Robotics",
            "Wed, 28 Oct 2026 16:30:00 +0000",
            html=html,
            cte="quoted-printable",
        ),
    )

    # 6. Instahyre: labelled rows ("Company:", "Location:", "Experience:"), single HTML part, 8bit -----------------
    s1 = "https://www.instahyre.com/job-298765-data-platform-engineer-at-velvetine-systems-pune/?utm_source=email&utm_medium=reco"
    s2 = "https://www.instahyre.com/job-298802-ml-engineer-search-at-kalpavriksha-ai-bangalore/?utm_source=email&utm_medium=reco"

    def ih(url: str, title: str, company: str, loc: str, exp: str) -> str:
        return f"""
<table width="100%" style="border:1px solid #e3e3e3;margin:12px 0" cellpadding="6">
<tr><td><a href="{url}" style="font-size:16px;font-weight:bold;color:#1b75bb">{title}</a></td></tr>
<tr><td>Company: {company}</td></tr>
<tr><td>Location: {loc}</td></tr>
<tr><td>Experience: {exp}</td></tr>
<tr><td><a href="{url}" style="background:#1b75bb;color:#fff;padding:6px 12px">View &amp; Apply</a></td></tr>
</table>"""

    html = page(
        "<div style='max-width:600px'><p>Hi Sam,</p><p>Here are new opportunities picked for you:</p>"
        + ih(s1, "Data Platform Engineer", "Velvetine Systems", "Pune, Mumbai", "4 - 8 years")
        + ih(s2, "ML Engineer – Search", "Kalpavriksha AI", "Bangalore", "2 - 5 years")
        + "<p><a href='https://www.instahyre.com/candidate/opportunities/?utm_source=email'>See all opportunities</a></p>"
        "<p style='font-size:11px'>FICTIONAL fixture. <a href='https://www.instahyre.com/candidate/settings/'>"
        "Notification settings</a></p></div>"
    )
    save(
        "holdout_p9_instahyre_labels_8bit",
        build(
            "holdout_p9_instahyre_labels_8bit",
            "Instahyre <noreply@instahyre.com>",
            "Sam, 2 new opportunities for you",
            "Tue, 27 Oct 2026 09:00:00 +0530",
            html=html,
            cte="8bit",
        ),
    )

    # 7. foundit: own click tracker (redirect_to=), icon rows, "Posted N days ago", multipart, QP -------------------
    f1 = "https://www.foundit.in/job/supply-chain-planner-orchard-lane-retail-pune-41234567?src=alert&utm_medium=email"
    f2 = "https://www.foundit.in/job/demand-planning-manager-kestrelwood-fmcg-mumbai-41234599?src=alert&utm_medium=email"

    def ftrack(u: str) -> str:
        return f"https://alerts.foundit.in/track/click?cid=fict01&redirect_to={enc(u)}"

    def fcard(url: str, title: str, company: str, loc: str, exp: str, sal: str, posted: str) -> str:
        return f"""
<table width="100%" style="border-bottom:1px solid #eee"><tr><td style="padding:10px 0">
 <a href="{ftrack(url)}" style="color:#6e00be;font-size:16px"><b>{title}</b></a>
 <div>{company}</div>
 <div><img src="https://static.example.com/pin.png" alt="location" width="12"> {loc}</div>
 <div><img src="https://static.example.com/bag.png" alt="experience" width="12"> {exp}</div>
 <div><img src="https://static.example.com/rupee.png" alt="salary" width="12"> {sal}</div>
 <div style="color:#888;font-size:12px">{posted}</div>
</td></tr></table>"""

    html = page(
        "<div style='max-width:600px'><h3>Jobs for you based on your profile</h3>"
        + fcard(
            f1,
            "Supply Chain Planner",
            "Orchard Lane Retail Pvt Ltd",
            "Pune, Maharashtra",
            "3-6 Years",
            "8-12 Lacs",
            "Posted 5 days ago",
        )
        + fcard(
            f2,
            "Demand Planning Manager",
            "Kestrelwood FMCG",
            "Mumbai, Thane",
            "10-15 Years",
            "Not Specified",
            "Posted 1 day ago",
        )
        + f"<p><a href='{ftrack('https://www.foundit.in/srp/results?query=supply+chain')}'>View more jobs</a></p>"
        "<p style='font-size:11px'>FICTIONAL fixture. <a href='https://www.foundit.in/seeker/unsubscribe?t=fict'>"
        "Unsubscribe</a></p></div>"
    )
    text = f"""Jobs for you based on your profile

Supply Chain Planner
Orchard Lane Retail Pvt Ltd
Pune, Maharashtra | 3-6 Years | 8-12 Lacs
Posted 5 days ago
{ftrack(f1)}

Demand Planning Manager
Kestrelwood FMCG
Mumbai, Thane | 10-15 Years | Not Specified
Posted 1 day ago
{ftrack(f2)}
"""
    save(
        "holdout_p9_foundit_tracked_qp",
        build(
            "holdout_p9_foundit_tracked_qp",
            "foundit <jobs@alerts.foundit.in>",
            "Supply Chain Planner and 1 more job for you",
            "Thu, 29 Oct 2026 07:45:00 +0530",
            text=text,
            html=html,
            cte="quoted-printable",
        ),
    )

    # 8. hirist.tech: "Company - Title (x-y yrs)" with a dash inside the title, multipart, QP ---------------------
    h1 = "https://www.hirist.tech/j/lumenfold-technologies-senior-frontend-engineer-react-5-9-yrs-1456789.html?ref=mailer&utm_source=jobalert"
    h2 = "https://www.hirist.tech/j/brindle-health-platform-engineer-3-6-yrs-1456802.html?ref=mailer&utm_source=jobalert"
    html = page(
        "<table width='600'><tr><td><h2 style='font-size:18px'>Jobs matching your profile</h2></td></tr>"
        f"<tr><td style='padding:8px 0;border-bottom:1px solid #ddd'><a href='{h1}' style='font-weight:bold'>"
        "Lumenfold Technologies - Senior Frontend Engineer - React (5-9 yrs)</a><br>"
        "<span style='color:#555'>Bangalore</span><br><span style='color:#999;font-size:12px'>1 day ago</span>"
        "</td></tr>"
        f"<tr><td style='padding:8px 0;border-bottom:1px solid #ddd'><a href='{h2}' style='font-weight:bold'>"
        "Brindle Health - Platform Engineer (3-6 yrs)</a><br>"
        "<span style='color:#555'>Noida/Gurgaon</span><br><span style='color:#999;font-size:12px'>4 days ago</span>"
        "</td></tr>"
        "<tr><td><a href='https://www.hirist.tech/search/jobs?ref=mailer'>See all matching jobs</a></td></tr>"
        "<tr><td style='font-size:11px'>FICTIONAL fixture. <a href='https://www.hirist.tech/unsubscribe?t=fict'>"
        "Unsubscribe</a></td></tr></table>"
    )
    text = f"""Jobs matching your profile

Lumenfold Technologies - Senior Frontend Engineer - React (5-9 yrs)
Bangalore
1 day ago
{h1}

Brindle Health - Platform Engineer (3-6 yrs)
Noida/Gurgaon
4 days ago
{h2}
"""
    save(
        "holdout_p9_hirist_multipart_qp",
        build(
            "holdout_p9_hirist_multipart_qp",
            "hirist.tech <info@hirist.tech>",
            "Senior Frontend Engineer - React at Lumenfold Technologies and more",
            "Wed, 28 Oct 2026 10:00:00 +0000",
            text=text,
            html=html,
            cte="quoted-printable",
        ),
    )

    # 9. Cutshort: "at Company" line, skills chips row, base64 HTML only -----------------------------------------
    c1 = "https://cutshort.io/job/Founding-Engineer-Full-stack-Bengaluru-Bangalore-Tulsi-Ledger-Qw8Er5Ty?utm_source=email_alert&utm_medium=email"
    c2 = "https://cutshort.io/job/Data-Scientist-Remote-Pallas-Earth-Mn4Bv7Cx?utm_source=email_alert&utm_medium=email"

    def cs(url: str, title: str, company: str, loc: str, sal: str | None, skills: str) -> str:
        sal_html = f'<div style="font-size:13px">{sal}</div>' if sal else ""
        return f"""
<div style="border:1px solid #e6e6e6;border-radius:6px;padding:12px;margin:10px 0">
 <a href="{url}" style="font-size:16px;font-weight:600;color:#222">{title}</a>
 <div style="font-size:13px;color:#555">at {company}</div>
 <div style="font-size:13px">{loc}</div>
 {sal_html}
 <div style="font-size:12px;color:#888">{skills}</div>
</div>"""

    html = page(
        "<div style='max-width:600px'><p>Hey Sam, new jobs that match your profile:</p>"
        + cs(
            c1,
            "Founding Engineer (Full-stack)",
            "Tulsi Ledger",
            "Bengaluru (Bangalore)",
            "₹30L - ₹45L / yr",
            "React · Node.js · PostgreSQL",
        )
        + cs(c2, "Data Scientist", "Pallas Earth", "Remote only", "₹18L - ₹26L / yr", "Python · SQL · Spark")
        + "<p><a href='https://cutshort.io/jobs?utm_source=email_alert'>See more jobs on Cutshort</a></p>"
        "<p style='font-size:11px'>FICTIONAL fixture.</p></div>"
    )
    save(
        "holdout_p9_cutshort_at_company_b64",
        build(
            "holdout_p9_cutshort_at_company_b64",
            "Cutshort <jobs@cutshort.io>",
            "2 new jobs for you",
            "Tue, 27 Oct 2026 12:00:00 +0000",
            html=html,
            cte="base64",
        ),
    )

    # 10. Naukri NON-alert from the same sender (profile views), no job links ------------------------------------
    html = page(
        "<div style='max-width:600px'><p>Hi Sam,</p>"
        "<p><b>3 recruiters viewed your profile</b> in the last 7 days.</p>"
        "<p>Recruiters from IT Services companies are looking at profiles like yours.</p>"
        "<p><a href='https://www.naukri.com/mnjuser/profile?id=fict&src=pvmailer'>Update your profile</a></p>"
        "<p>Explore: <a href='https://www.naukri.com/data-engineer-jobs?src=pvmailer'>Data Engineer jobs</a> · "
        "<a href='https://www.naukri.com/mnjuser/recommendedjobs?src=pvmailer'>Recommended jobs</a></p>"
        "<p style='font-size:11px'>FICTIONAL fixture. <a href='https://www.naukri.com/mnjuser/settings?unsub=1'>"
        "Unsubscribe</a></p></div>"
    )
    save(
        "holdout_p9_naukri_nonalert_profileviews",
        build(
            "holdout_p9_naukri_nonalert_profileviews",
            "Naukri <info@naukri.com>",
            "Sam, 3 recruiters viewed your profile",
            "Fri, 30 Oct 2026 09:30:00 +0530",
            html=html,
            cte="quoted-printable",
        ),
    )


# =================================================================================================================
# DEV (tuning set: parser changes may only be driven by failures here)
# =================================================================================================================


def dev() -> None:
    # D1. LinkedIn text alert quoted in a reply ("On ... wrote:" + "> " prefixes), plain text, 7bit --------------
    text = """Sharing this one, looks relevant for you.

On Wed, Oct 28, 2026 at 9:02 AM LinkedIn Job Alerts <jobalerts-noreply@linkedin.com> wrote:
> Your job alert for data analyst in Pune
> 2 new jobs match your preferences.
>
> Data Analyst II
> Pinewick Insights
> Pune, Maharashtra, India
> View job: https://www.linkedin.com/comm/jobs/view/4061112223/?trackingId=YWJj&refId=ZGVm
>
> ---------------------------------------------------------
>
> Analytics Engineer
> Larchmont Metrics
> Pune, Maharashtra, India (Hybrid)
> View job: https://www.linkedin.com/comm/jobs/view/4061112290/?trackingId=YWJj&refId=ZGVm
>
> ---------------------------------------------------------
>
> Unsubscribe: https://www.linkedin.com/comm/psettings/email-unsubscribe?lipi=fict
"""
    save(
        "dev_p9_linkedin_reply_quoted_text",
        build(
            "dev_p9_linkedin_reply_quoted_text",
            "Alex Example <alex.example@example.net>",
            "Re: Your job alert for data analyst in Pune",
            "Wed, 28 Oct 2026 10:15:00 +0000",
            text=text,
            cte="7bit",
        ),
    )

    # D2. Naukri HTML, doubly-encoded click tracker, "Hybrid - City", base64 ------------------------------------
    n1 = "https://www.naukri.com/job-listings-product-analyst-cobaltine-commerce-bengaluru-4-to-8-years-261026700111?src=jobalert"
    n2 = "https://www.naukri.com/job-listings-growth-analyst-wintergreen-edtech-remote-2-to-4-years-261026700222?src=jobalert"

    def ntrack(u: str) -> str:
        return f"https://click.naukri.com/clk?url={enc(enc(u))}&cid=fict"

    def ncard(url: str, title: str, company: str, exp: str, sal: str, loc: str, posted: str) -> str:
        return f"""
<table width="100%" style="border:1px solid #e5e5e5;margin:10px 0"><tr><td style="padding:12px">
 <a href="{ntrack(url)}" style="font-size:16px;color:#275df5;font-weight:600">{title}</a>
 <div style="font-size:13px">{company}</div>
 <table><tr><td>{exp}</td><td>{sal}</td></tr></table>
 <div style="font-size:13px">{loc}</div>
 <div style="font-size:12px;color:#888">{posted}</div>
 <a href="{ntrack(url)}">Apply</a>
</td></tr></table>"""

    html = page(
        "<div style='max-width:600px'><p>Jobs based on your profile</p>"
        + ncard(
            n1,
            "Product Analyst",
            "Cobaltine Commerce",
            "4-8 Yrs",
            "₹ 15-25 Lacs P.A.",
            "Hybrid - Bengaluru",
            "1 Day Ago",
        )
        + ncard(n2, "Growth Analyst", "Wintergreen Edtech", "2-4 Yrs", "Not disclosed", "Remote", "Just Now")
        + "<p><a href='https://www.naukri.com/mnjuser/recommendedjobs'>View all recommended jobs</a></p>"
        "<p style='font-size:11px'>FICTIONAL fixture.</p></div>"
    )
    save(
        "dev_p9_naukri_html_hybrid_b64",
        build(
            "dev_p9_naukri_html_hybrid_b64",
            "Naukri <jobs@naukrimail.com>",
            "Product Analyst and other jobs for you",
            "Mon, 26 Oct 2026 18:30:00 +0530",
            html=html,
            cte="base64",
        ),
    )

    # D3. Glassdoor plain text: company (with rating) above the title -------------------------------------------
    text = """Business Analyst jobs in Gurgaon

Northbeam Fictive Consulting 3.8 ★
Business Analyst
Gurgaon
₹7L - ₹11L (Glassdoor est.)
1d
https://www.glassdoor.co.in/job-listing/j?jl=1009700000101&src=GD_JOB_AD&utm_medium=email

Quayside Data Services
Senior Business Analyst
Gurugram, Haryana
24h
https://www.glassdoor.co.in/job-listing/j?jl=1009700000222&src=GD_JOB_AD&utm_medium=email

See more jobs: https://www.glassdoor.co.in/Job/gurgaon-business-analyst-jobs-SRCH_IL.0,7_IC2940587_KO8,24.htm
FICTIONAL fixture.
"""
    save(
        "dev_p9_glassdoor_text_only",
        build(
            "dev_p9_glassdoor_text_only",
            "Glassdoor Jobs <noreply@glassdoor.com>",
            "Business Analyst jobs in Gurgaon",
            "Mon, 26 Oct 2026 05:00:00 +0000",
            text=text,
            cte="quoted-printable",
        ),
    )

    # D4. Wellfound forwarded from Apple Mail, links rewritten by Proofpoint URL Defense (v3 and v2) ---------------
    w1 = "https://urldefense.com/v3/__https://wellfound.com/jobs/3020001-data-engineer?utm_source=job_alert__;!!FictTenant!YWJjZGVm$"
    w2 = (
        "https://urldefense.proofpoint.com/v2/url?u=https-3A__wellfound.com_jobs_3020044-2Dml-2Dengineer-3Futm-5Fsource"
        "-3Djob-5Falert&d=DwMFaQ&c=fictC&r=fictR&m=fictM&s=fictS&e="
    )
    html = page(
        "<div>FYI<br><br><div><blockquote type='cite'>"
        "<div><b>From: </b>Wellfound &lt;team@hi.wellfound.com&gt;</div>"
        "<div><b>Subject: </b>New jobs for you</div><div><b>Date: </b>27 October 2026 at 08:00:00 GMT</div><br>"
        f"<div><a href='{w1}'><b>Data Engineer</b></a><br>Brackenridge Analytics<br>Remote (US) • Full-time<br>"
        "$120k – $150k</div><br>"
        f"<div><a href='{w2}'><b>ML Engineer</b></a><br>Quillfeather AI<br>San Francisco, CA<br>"
        "$160k – $200k • 0.1% – 0.25%</div>"
        "</blockquote></div></div>"
    )
    save(
        "dev_p9_wellfound_applemail_urldefense",
        build(
            "dev_p9_wellfound_applemail_urldefense",
            "Jordan Example <jordan.example@example.net>",
            "Fwd: New jobs for you",
            "Tue, 27 Oct 2026 15:40:00 +0000",
            html=html,
            cte="quoted-printable",
        ),
    )

    # D5. iimjobs plain text, base64, "Location:" / "Posted:" labels ------------------------------------------
    text = """Dear Sam,

New jobs on iimjobs matching your profile:

Saltmarsh Capital - Associate Director - Credit Risk (7-11 yrs)
Location: Mumbai
Posted: 2 days ago
https://www.iimjobs.com/j/saltmarsh-capital-associate-director-credit-risk-7-11-yrs-1600123.html?ref=mailer

Ferngully Foods - Brand Manager (4-6 yrs)
Location: Bangalore
Posted: 1 week ago
https://www.iimjobs.com/j/ferngully-foods-brand-manager-4-6-yrs-1600188.html?ref=mailer

Regards,
Team iimjobs (FICTIONAL fixture)
"""
    save(
        "dev_p9_iimjobs_text_b64",
        build(
            "dev_p9_iimjobs_text_b64",
            "iimjobs <info@iimjobs.com>",
            "Associate Director - Credit Risk and 1 more job",
            "Sat, 24 Oct 2026 06:00:00 +0000",
            text=text,
            cte="base64",
        ),
    )

    # D6. foundit NON-alert (profile completion), only profile / search links -----------------------------------
    html = page(
        "<div><p>Hi Sam,</p><p>Your profile is 60% complete. Profiles with a resume get 3x more recruiter views.</p>"
        "<p><a href='https://www.foundit.in/seeker/profile?src=mailer'>Complete your profile</a></p>"
        "<p>Top searches: <a href='https://www.foundit.in/srp/results?query=data+analyst'>Data Analyst</a> · "
        "<a href='https://www.foundit.in/search/python-jobs'>Python jobs</a></p>"
        "<p style='font-size:11px'>FICTIONAL fixture.</p></div>"
    )
    save(
        "dev_p9_foundit_nonalert_profile",
        build(
            "dev_p9_foundit_nonalert_profile",
            "foundit <noreply@foundit.in>",
            "Sam, complete your profile",
            "Sun, 25 Oct 2026 07:00:00 +0530",
            html=html,
            cte="quoted-printable",
        ),
    )

    # D7. Instahyre alert forwarded AS AN ATTACHMENT (message/rfc822) ------------------------------------------
    s1 = "https://www.instahyre.com/job-305511-sre-at-tamarind-cloud-hyderabad/?utm_source=email"
    s2 = "https://www.instahyre.com/job-305577-backend-developer-at-moonseed-labs-chennai/?utm_source=email"
    inner_html = page(
        "<div><p>New opportunities for you</p>"
        f"<table><tr><td><a href='{s1}'><b>SRE</b></a></td></tr><tr><td>Tamarind Cloud</td></tr>"
        "<tr><td>📍 Hyderabad</td></tr><tr><td>3 - 6 years</td></tr></table>"
        f"<table><tr><td><a href='{s2}'><b>Backend Developer</b></a></td></tr><tr><td>Moonseed Labs</td></tr>"
        "<tr><td>📍 Chennai</td></tr><tr><td>1 - 3 years</td></tr></table></div>"
    )
    inner = build(
        "dev_p9_instahyre_inner",
        "Instahyre <noreply@instahyre.com>",
        "New opportunities for you",
        "Mon, 26 Oct 2026 09:00:00 +0530",
        html=inner_html,
        cte="quoted-printable",
    )
    outer = build(
        "dev_p9_instahyre_fwd_attachment",
        "Riya Example <riya.example@example.com>",
        "Fwd: New opportunities for you",
        "Mon, 26 Oct 2026 12:00:00 +0530",
        text="Forwarding the Instahyre mail as an attachment.\n",
        cte="7bit",
    )
    outer.add_attachment(inner, filename="New opportunities for you.eml")
    save("dev_p9_instahyre_fwd_attachment", outer)

    # D8. Indeed newer HTML: "Remote in City", "From ₹... a month", "Posted 30+ days ago", "Active 2 days ago" ---
    i1 = "https://in.indeed.com/pagead/clk?mo=r&ad=fictAD&vjk=0f1e2d3c4b5a6978&tk=fict&from=ja"
    i2 = "https://in.indeed.com/rc/clk?jk=1a2b3c4d5e6f7081&from=ja&tk=fict"

    def icard(url: str, title: str, company: str, loc: str, sal: str, when: str) -> str:
        return f"""
<tr><td style="padding:14px 0;border-bottom:1px solid #eee">
 <a href="{url}" style="font-size:16px;color:#2557a7;font-weight:bold">{title}</a>
 <div>{company}</div><div>{loc}</div>
 <div><span style="background:#f3f2f1;padding:2px 6px">{sal}</span></div>
 <div style="color:#767676;font-size:12px">{when}</div>
</td></tr>"""

    html = page(
        "<table width='600'><tr><td><h1 style='font-size:20px'>Jobs for customer success in Bengaluru</h1></td></tr>"
        + icard(
            i1,
            "Customer Success Associate",
            "Brightwater Fictive SaaS",
            "Remote in Bengaluru, Karnataka",
            "From ₹30,000 a month",
            "Posted 30+ days ago",
        )
        + icard(
            i2,
            "Inside Sales Executive",
            "Kettleby Fictive Learning",
            "Hybrid work in Pune, Maharashtra",
            "₹4,00,000 - ₹6,00,000 a year",
            "Active 2 days ago",
        )
        + "<tr><td><a href='https://in.indeed.com/jobs?q=customer+success&l=Bengaluru'>See all jobs</a></td></tr>"
        "<tr><td style='font-size:11px'>FICTIONAL fixture.</td></tr></table>"
    )
    save(
        "dev_p9_indeed_newtemplate_qp",
        build(
            "dev_p9_indeed_newtemplate_qp",
            "Indeed <donotreply@jobalert.indeed.com>",
            "Customer Success Associate at Brightwater Fictive SaaS and more",
            "Tue, 27 Oct 2026 03:00:00 +0000",
            html=html,
            cte="quoted-printable",
        ),
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--holdout", action="store_true")
    ap.add_argument("--dev", action="store_true")
    a = ap.parse_args()
    if a.holdout:
        holdout()
    if a.dev:
        dev()
