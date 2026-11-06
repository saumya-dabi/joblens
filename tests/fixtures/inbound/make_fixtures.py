"""Generate the inbound (alerts inbox) .eml fixtures in this directory.

FICTIONAL: every mailbox, address, code, link, IP and signature here is invented. Each fixture is one object as SES
stores it in S3 for `k7x2m9qpa4@alerts.joblens.club`: SES's own headers on top (Return-Path = the SMTP envelope
sender, Received, X-SES-Spam-Verdict, X-SES-Virus-Verdict, Received-SPF, Authentication-Results from authserv-id
amazonses.com, then X-SES-RECEIPT and X-SES-DKIM-SIGNATURE as the last two: AWS's documented order), then the headers
Gmail auto-forwarding adds (X-Forwarded-To, X-Forwarded-For, its Received line), then the original message with its
From and a (fictional) DKIM-Signature kept. The job alerts come from tests/fixtures/alerts/ (linkedin_cards,
naukri_jobalert, indeed_alert, non_alert_*).

A genuine Gmail auto-forward carries SES's spf=pass for `<user>+caf_=<local>=alerts.joblens.club@gmail.com` (the same
address as the Return-Path) in SES's Authentication-Results, in one of two shapes: `spf=pass smtp.mailfrom=<sender>`
(the `auth` helper) or AWS's documented `spf=pass client-ip=<ip>; envelope-from=<sender>; helo=<host>` (`aws_auth`,
the `*_aws` fixtures). That SPF pass, not the Return-Path alone, is what inbound.py accepts as the forwarding stamp.

    PYTHONPATH=$PWD .venv/bin/python tests/fixtures/inbound/make_fixtures.py

The .eml files are committed; the tests read them, not this script. Re-running is deterministic.
"""

from __future__ import annotations

from email.message import EmailMessage
from email.policy import SMTP
from pathlib import Path

HERE = Path(__file__).parent
ALERTS = HERE.parent / "alerts"

LOCAL = "k7x2m9qpa4"
INBOX = f"{LOCAL}@alerts.joblens.club"
MAILBOX = "asha.fictional@gmail.com"
OTHER_MAILBOX = "ravi.fictional@gmail.com"
DATE = "Thu, 29 Oct 2026 06:31:02 +0000"


def _caf(mailbox: str) -> str:
    """Gmail's auto-forward envelope sender: <user>+caf_=<inbox with @ as =>@gmail.com."""
    user, domain = mailbox.split("@")
    return f"{user}+caf_={INBOX.replace('@', '=')}@{domain}"


def ses_headers(envelope_from: str, auth_results: str, spam: str = "PASS", virus: str = "PASS") -> list[str]:
    return [
        f"Return-Path: <{envelope_from}>",
        "Received: from mail-sor-f41.google.com (mail-sor-f41.google.com [203.0.113.41])"
        " by inbound-smtp.ap-south-1.amazonaws.com with SMTP id fictional0inbound0id"
        f" for {INBOX}; {DATE}",
        f"X-SES-Spam-Verdict: {spam}",
        f"X-SES-Virus-Verdict: {virus}",
        "Received-SPF: pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
        f" client-ip=203.0.113.41; envelope-from={envelope_from}; helo=mail-sor-f41.google.com;",
        f"Authentication-Results: amazonses.com; {auth_results}",
        "X-SES-RECEIPT: AEFBQUFBQUFBQUFFZmljdGlvbmFsLXJlY2VpcHQtYmxvYg==",
        "X-SES-DKIM-SIGNATURE: a=rsa-sha256; q=dns/txt; b=RklDVElPTkFMLXNlcy1zaWduYXR1cmU=; c=relaxed/simple;"
        " s=fictionalses2026; d=amazonses.com; t=1793255462; v=1; bh=RklDVElPTkFMLXNlcy1ib2R5LWhhc2g=;"
        " h=From:To:Subject:Date;",
    ]


def gmail_forward_headers(mailbox: str) -> list[str]:
    return [
        f"X-Forwarded-To: {INBOX}",
        f"X-Forwarded-For: {mailbox} {INBOX}",
        f"Delivered-To: {mailbox}",
        f"Received: by 2002:a05:fictional with SMTP id fictional0gmail0id; {DATE}",
    ]


def dkim_signature(domain: str) -> str:
    return (
        f"DKIM-Signature: v=1; a=rsa-sha256; c=relaxed/relaxed; d={domain}; s=fictional2026;"
        " h=from:to:subject:date; bh=RklDVElPTkFMLWJvZHktaGFzaA==; b=RklDVElPTkFMLXNpZ25hdHVyZQ=="
    )


def wrap(top: list[str], original: bytes) -> bytes:
    return "\r\n".join(top).encode() + b"\r\n" + original


def alert(name: str) -> bytes:
    raw = (ALERTS / f"{name}.eml").read_bytes()
    return raw.replace(b"To: sam.example@example.com", f"To: {MAILBOX}".encode(), 1)


def forwarded(
    out: str, src: str, dkim_domain: str, auth: str, mailbox: str = MAILBOX, extra: list[str] | None = None
) -> None:
    top = ses_headers(_caf(mailbox), auth) + gmail_forward_headers(mailbox) + [dkim_signature(dkim_domain)]
    (HERE / f"{out}.eml").write_bytes(wrap(top + (extra or []), alert(src)))


def auth(dkim: str, dmarc_from: str, mailbox: str = MAILBOX) -> str:
    """SES's results for a mail Gmail auto-forwarded from `mailbox`: SPF passes for the +caf_ envelope sender (Gmail's
    servers send it), plus the original sender's DKIM result as `dkim`."""
    return (
        "spf=pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
        f" smtp.mailfrom={_caf(mailbox)}; {dkim}; dmarc=pass header.from={dmarc_from};"
    )


def aws_auth(dkim: str, dmarc_from: str, mailbox: str = MAILBOX) -> str:
    """The same results in the shape AWS documents for SES receiving (receiving-email-action-lambda-event): the spf
    clause carries only client-ip, and the envelope sender follows as its own `envelope-from=` clause, then helo."""
    return (
        "spf=pass (spfCheck: domain of gmail.com designates 203.0.113.41 as permitted sender)"
        f" client-ip=203.0.113.41; envelope-from={_caf(mailbox)}; helo=mail-sor-f41.google.com; {dkim};"
        f" dmarc=pass header.from={dmarc_from};"
    )


# Indeed sends through an ESP that signs too (here Amazon SES outbound, d=amazonses.com): SES receiving writes one
# adjacent dkim= clause per signature, each exactly `dkim=<result> header.i=@<domain>` (or header.d=; fix E).
INDEED_DKIM = "dkim=pass header.i=@indeed.com; dkim=pass header.i=@amazonses.com"

# --- forwarded job alerts, one per platform -----------------------------------------------------------------------
forwarded(
    "linkedin_forwarded",
    "linkedin_cards",
    "linkedin.com",
    auth("dkim=pass header.i=@linkedin.com", "linkedin.com"),
)
forwarded(
    "naukri_forwarded",
    "naukri_jobalert",
    "naukri.com",
    auth("dkim=pass header.d=naukri.com", "naukri.com"),
)
forwarded(
    "indeed_forwarded",
    "indeed_alert",
    "indeed.com",
    auth(INDEED_DKIM, "indeed.com"),
)

# --- the same alerts with SES's results in AWS's documented shape (`client-ip=...; envelope-from=...; helo=...`) ------
forwarded(
    "linkedin_forwarded_aws",
    "linkedin_cards",
    "linkedin.com",
    aws_auth("dkim=pass header.i=@linkedin.com", "linkedin.com"),
)
forwarded(
    "naukri_forwarded_aws",
    "naukri_jobalert",
    "naukri.com",
    aws_auth("dkim=pass header.d=naukri.com", "naukri.com"),
)
forwarded("indeed_forwarded_aws", "indeed_alert", "indeed.com", aws_auth(INDEED_DKIM, "indeed.com"))
forwarded(
    "linkedin_other_mailbox_aws",
    "linkedin_cards",
    "linkedin.com",
    aws_auth("dkim=pass header.i=@linkedin.com", "linkedin.com", mailbox=OTHER_MAILBOX),
    mailbox=OTHER_MAILBOX,
)

# --- a LinkedIn alert forwarded by a different Gmail mailbox (not the inbox's confirmed one) ----------------------
forwarded(
    "linkedin_other_mailbox",
    "linkedin_cards",
    "linkedin.com",
    auth("dkim=pass header.i=@linkedin.com", "linkedin.com", mailbox=OTHER_MAILBOX),
    mailbox=OTHER_MAILBOX,
)

# --- forged: SES says DKIM failed; a non-SES Authentication-Results and a lower "amazonses.com" one claim a pass ---
forwarded(
    "linkedin_forged",
    "linkedin_cards",
    "linkedin.com",
    auth("dkim=fail header.i=@linkedin.com", "linkedin.com"),
    extra=[
        "Authentication-Results: mx.fictional-relay.example; dkim=pass header.i=@linkedin.com; spf=pass",
        "Authentication-Results: amazonses.com; dkim=pass header.i=@linkedin.com",
    ],
)

# --- SPF passes, no DKIM at all: SPF alone never counts -------------------------------------------------------------
forwarded("linkedin_spf_only", "linkedin_cards", "linkedin.com", auth("dkim=none", "linkedin.com"))

# --- not job alerts: a newsletter (sender not a platform) and a LinkedIn notification without jobs ----------------
forwarded(
    "newsletter_forwarded",
    "non_alert_newsletter",
    "fictional-careers.example",
    auth("dkim=pass header.i=@fictional-careers.example", "fictional-careers.example"),
)
forwarded(
    "linkedin_notification_forwarded",
    "non_alert_linkedin_notification",
    "linkedin.com",
    auth("dkim=pass header.i=@linkedin.com", "linkedin.com"),
)


# --- Gmail's forwarding confirmation (sent by Google straight to the inbox, not forwarded) -----------------------
def confirmation(out: str, code: str, link_id: str, dkim: str = "dkim=pass header.i=@google.com") -> None:
    link = f"https://mail-settings.google.com/mail/vf-%5BANGjdJ{link_id}%5D-fictional"
    body = (
        f"{MAILBOX} has requested to automatically forward mail to your email\r\n"
        f"address {INBOX}.\r\n"
        f"Confirmation code: {code}\r\n\r\n"
        f"To allow {MAILBOX} to automatically forward mail to your address,\r\n"
        "please click the link below to confirm the request:\r\n\r\n"
        f"{link}\r\n\r\n"
        "If you click the link and it appears to be broken, please copy and paste it\r\n"
        "into a new browser window. (FICTIONAL fixture)\r\n"
    )
    msg = EmailMessage(policy=SMTP)
    msg["From"] = "Gmail Team <forwarding-noreply@google.com>"
    msg["To"] = INBOX
    msg["Subject"] = f"(#{code}) Gmail Forwarding Confirmation - Receive Mail from {MAILBOX}"
    msg["Date"] = DATE
    msg["Message-ID"] = f"<{out}@fixtures.joblens.invalid>"
    msg["X-Fixture"] = "fictional"
    msg.set_content(body, cte="quoted-printable")
    sender = "3fictional-bounce@accounts.google.com"
    top = ses_headers(
        sender,
        f"spf=pass (spfCheck: domain of accounts.google.com designates 203.0.113.42 as permitted sender)"
        f" smtp.mailfrom={sender}; {dkim}; dmarc=pass header.from=google.com;",
    ) + [dkim_signature("google.com")]
    (HERE / f"{out}.eml").write_bytes(wrap(top, msg.as_bytes()))


confirmation("gmail_confirmation", "123456789", "Fictional1")
confirmation("gmail_confirmation_second", "987654321", "Fictional2")
confirmation("gmail_confirmation_forged", "555555555", "Forged3", dkim="dkim=fail header.i=@google.com")


# --- fix F: SES's block in the REAL shape (two public SES receiving samples, 2024 ap-northeast-1 and 2025 us-east-1,
# Gmail sender), adapted to a fictional user and the alerts domain: SES's Received folded before `by` / `for` / the
# date, a one-line (2024) or folded (2025) Received-SPF, and an Authentication-Results that folds after
# `amazonses.com;` and after every clause, AWS's `client-ip=...; envelope-from=...; helo=...;` spf shape, then one
# `dkim=pass header.i=@<d>` and a last `dmarc=pass header.from=<d>`. 2025 folds again between `client-ip=...;` and
# `envelope-from=...`. Same order as before: Return-Path, Received, verdicts, Received-SPF, Authentication-Results,
# X-SES-RECEIPT, X-SES-DKIM-SIGNATURE.
REAL_IP = "203.0.113.41"
REAL_HELO = "mail-sor-f41.google.com"
REAL_SPF_COMMENT = f"(spfCheck: domain of _spf.google.com designates {REAL_IP} as permitted sender)"
REAL_REGION = {"2024": "ap-northeast-1", "2025": "us-east-1"}


def real_ses_headers(layout: str, envelope_from: str, dkim_domain: str, dmarc_from: str) -> list[str]:
    """SES's block as the real samples show it (`layout` "2024" or "2025"); folds are CRLF + one space."""
    spf_tail = f"client-ip={REAL_IP};" + ("\r\n " if layout == "2025" else " ")
    spf_tail += f"envelope-from={envelope_from}; helo={REAL_HELO};"
    return [
        f"Return-Path: <{envelope_from}>",
        f"Received: from {REAL_HELO} ({REAL_HELO} [{REAL_IP}])\r\n"
        f" by inbound-smtp.{REAL_REGION[layout]}.amazonaws.com with SMTP id fictional0real0inbound0id{layout}\r\n"
        f" for {INBOX};\r\n"
        f" {DATE} (UTC)",
        "X-SES-Spam-Verdict: PASS",
        "X-SES-Virus-Verdict: PASS",
        f"Received-SPF: pass {REAL_SPF_COMMENT} {spf_tail}",
        "Authentication-Results: amazonses.com;\r\n"
        f" spf=pass {REAL_SPF_COMMENT} {spf_tail}\r\n"
        f" dkim=pass header.i=@{dkim_domain};\r\n"
        f" dmarc=pass header.from={dmarc_from};",
        "X-SES-RECEIPT: AEFBQUFBQUFBQUFFZmljdGlvbmFsLXJlYWwtc2hhcGUtcmVjZWlwdA==",
        "X-SES-DKIM-SIGNATURE: a=rsa-sha256; q=dns/txt; b=RklDVElPTkFMLXJlYWwtc2hhcGU=; c=relaxed/simple;"
        " s=fictionalses2026; d=amazonses.com; t=1793255462; v=1; bh=RklDVElPTkFMLXJlYWwtYm9keQ==;"
        " h=From:To:Subject:Date;",
    ]


def real_confirmation(layout: str) -> None:
    """Gmail's forwarding confirmation as SES stores it in the real shape: Google signs (dkim=pass
    header.i=@google.com) and DMARC passes for google.com (fix F: required for a confirmation)."""
    src = (HERE / "gmail_confirmation.eml").read_bytes()
    original = src[
        src.index(b"\r\nDKIM-Signature: ") + 2 :
    ]  # Google's signature and the message, as generated
    top = real_ses_headers(layout, "forwarding-noreply@google.com", "google.com", "google.com")
    (HERE / f"gmail_confirmation_real{layout}.eml").write_bytes(wrap(top, original))


def real_forwarded(layout: str) -> None:
    """A LinkedIn alert Gmail auto-forwarded from MAILBOX, SES's block in the real shape."""
    top = real_ses_headers(layout, _caf(MAILBOX), "linkedin.com", "linkedin.com")
    top += gmail_forward_headers(MAILBOX) + [dkim_signature("linkedin.com")]
    (HERE / f"linkedin_forwarded_real{layout}.eml").write_bytes(wrap(top, alert("linkedin_cards")))


for _layout in ("2024", "2025"):
    real_confirmation(_layout)
    real_forwarded(_layout)

if __name__ == "__main__":
    print("fixtures written to", HERE)
