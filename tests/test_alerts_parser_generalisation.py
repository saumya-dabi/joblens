"""Alert-parser generalisation fixes (P9 / scorecard S11), driven by root causes, not by hold-out content.

FICTIONAL: every email, company, id and address below is synthetic and written for these tests only.
"""

from __future__ import annotations

import base64
import quopri
from urllib.parse import quote

from joblens.alerts.parse import parse_alert_email, unwrap_url

# ---- tracking redirects: any parameter name, base64 targets -----------------------------------------------


def test_unwrap_redirect_target_in_unlisted_parameter_names():
    target = "https://www.foundit.in/job/fictional-analyst-acme-delhi-77711122"
    for name in ("redirect_to", "returnUrl", "landing", "zz"):
        url = f"https://track.example.invalid/c?cid=1&{name}={quote(target, safe='')}&e=x"
        assert unwrap_url(url) == target, name


def test_unwrap_base64_encoded_redirect_target():
    target = "https://www.naukri.com/job-listings-fictional-tester-zeta-labs-pune-2-to-4-years-123456789012"
    for enc in (base64.urlsafe_b64encode, base64.b64encode):
        b64 = enc(target.encode()).decode().rstrip("=")
        url = f"https://click.example.invalid/l?id=9&p={quote(b64, safe='')}"
        assert unwrap_url(url) == target


def test_unwrap_leaves_plain_and_non_url_parameters_alone():
    url = "https://www.foundit.in/job/fictional-role-acme-pune-77711123?src=alert&token=c29tZXRoaW5n"
    assert unwrap_url(url) == url


def test_tracked_foundit_links_in_quoted_printable_email_become_jobs():
    def tracked(slug: str) -> str:
        return "https://mailer.foundit.in/t/c?k=FICT&go_to=" + quote(
            f"https://www.foundit.in/job/{slug}?src=mail", safe=""
        )

    url1 = tracked("fictional-qa-lead-nimbus-widgets-chennai-55500011")
    url2 = tracked("fictional-sre-quill-ventures-kochi-55500022")
    html = (
        "<html><body><h3>Recommended jobs</h3>"
        f"<table><tr><td><a href='{url1}'><b>QA Lead</b></a><div>Nimbus Widgets (Fictional)</div>"
        "<div>Chennai, Tamil Nadu</div><div>4-7 Years</div><div>9-14 Lacs</div><div>Posted 2 days ago</div>"
        "</td></tr></table>"
        f"<table><tr><td><a href='{url2}'><b>Site Reliability Engineer</b></a><div>Quill Ventures (Fictional)</div>"
        "<div>Kochi, Kerala</div><div>2-5 Years</div><div>Not Specified</div><div>Posted 1 day ago</div>"
        "</td></tr></table></body></html>"
    )

    body = quopri.encodestring(html.encode()).decode()
    eml = (
        "From: foundit <alerts@mailer.foundit.in>\r\nSubject: jobs\r\nDate: Mon, 02 Nov 2026 10:00:00 +0000\r\n"
        "X-Fixture: fictional\r\nMIME-Version: 1.0\r\nContent-Type: text/html; charset=utf-8\r\n"
        "Content-Transfer-Encoding: quoted-printable\r\n\r\n" + body
    )
    r = parse_alert_email(eml.encode())
    assert r.platform == "foundit"
    got = {j.external_id: j for j in r.jobs}
    assert set(got) == {"foundit:55500011", "foundit:55500022"}
    j = got["foundit:55500011"]
    assert j.apply_url == "https://www.foundit.in/job/fictional-qa-lead-nimbus-widgets-chennai-55500011"
    assert (j.title, j.company_name, j.location_raw, j.salary_raw) == (
        "QA Lead",
        "Nimbus Widgets (Fictional)",
        "Chennai, Tamil Nadu",
        "9-14 Lacs",
    )
    assert j.extra["posted_text"] == "2 days ago"
    assert j.posted_at == "2026-10-31T10:00:00Z"
    assert got["foundit:55500022"].salary_raw is None


# ---- plain-text alerts: numbered titles, combined meta rows ----------------------------------------------


def test_plaintext_numbered_cards_and_pipe_meta_row():
    text = (
        "From: Naukri <alerts@naukri.com>\nSubject: jobs\nDate: Tue, 03 Nov 2026 06:00:00 +0000\n"
        "X-Fixture: fictional\nContent-Type: text/plain; charset=utf-8\n\n"
        "Hello,\n\nJobs matching your search.\n\n"
        "1. Backend Developer\nOrbitly Fictional Systems\n4-8 Yrs | 18-25 Lacs P.A. | Chennai, Coimbatore\n"
        "Posted: 2 Days Ago\nApply: https://www.naukri.com/job-listings-backend-developer-orbitly-chennai-"
        "4-to-8-years-111122223333\n\n"
        "12) Data Analyst - Risk\nLumen Fictional Bank\n1-3 Yrs | Not disclosed | Mumbai(Hybrid)\n"
        "Posted: Today\nApply: https://www.naukri.com/job-listings-data-analyst-risk-lumen-mumbai-"
        "1-to-3-years-111122224444\n"
    )
    r = parse_alert_email(text)
    got = {j.external_id: j for j in r.jobs}
    a, b = got["naukri:111122223333"], got["naukri:111122224444"]
    assert (a.title, a.company_name, a.location_raw, a.salary_raw) == (
        "Backend Developer",
        "Orbitly Fictional Systems",
        "Chennai, Coimbatore",
        "18-25 Lacs P.A.",
    )
    assert a.extra["experience_text"] == "4-8 Yrs"
    assert (b.title, b.company_name, b.location_raw, b.salary_raw) == (
        "Data Analyst - Risk",
        "Lumen Fictional Bank",
        "Mumbai(Hybrid)",
        None,
    )


def test_whole_salary_line_without_experience_stays_whole():
    html = (
        "<div><a href='https://wellfound.com/jobs/4440001-fictional-engineer'>Fictional Engineer</a>"
        "<div>Fictional Startup</div><div>Remote</div><div>$90k – $120k • 0.5% – 1% equity</div></div>"
    )
    j = parse_alert_email(html).jobs[0]
    assert j.salary_raw == "$90k – $120k • 0.5% – 1% equity"


def test_title_with_leading_number_that_is_not_a_list_marker_is_kept():
    html = (
        "<div><a href='https://wellfound.com/jobs/4440002-x'>3D Artist</a><div>Fictional Pixels</div></div>"
    )
    assert parse_alert_email(html).jobs[0].title == "3D Artist"


# ---- "at Company" / "@ Company" lines --------------------------------------------------------------------


def test_at_company_line_is_the_company_name():
    for prefix in ("at ", "@ ", "@"):
        html = (
            "<div><a href='https://cutshort.io/job/Fictional-Role-Remote-Zx9Yw8Vu'>ML Engineer</a>"
            f"<div>{prefix}Fictional Orchard Labs</div><div>Remote only</div><div>₹20L - ₹30L / yr</div></div>"
        )
        j = parse_alert_email(html).jobs[0]
        assert (j.company_name, j.location_raw) == ("Fictional Orchard Labs", "Remote only"), prefix


def test_company_starting_with_at_word_is_kept():
    html = (
        "<div><a href='https://cutshort.io/job/Fictional-Role-Pune-Ab1Cd2Ef'>Analyst</a>"
        "<div>Atlas Fictional Corp</div><div>Pune</div></div>"
    )
    assert parse_alert_email(html).jobs[0].company_name == "Atlas Fictional Corp"
