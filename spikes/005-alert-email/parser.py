"""Deterministic parser spike for synthetic job alert emails."""
import re
from email import message_from_string
from pathlib import Path

URL = re.compile(r"https?://[^\s<>]+", re.I)
SOURCES = {"linkedin.com": "LinkedIn", "naukri.com": "Naukri", "indeed.": "Indeed", "glassdoor.": "Glassdoor"}

def parse(text: str) -> dict:
    msg = message_from_string(text)
    body = msg.get_payload()
    if not isinstance(body, str):
        decoded = msg.get_payload(decode=True)
        body = decoded.decode("utf-8", errors="replace") if isinstance(decoded, bytes) else str(decoded)
    lines = [re.sub(r"^\s+|\s+$", "", x) for x in body.splitlines()]
    lines = [x for x in lines if x]
    url = next((u.rstrip(".,)") for u in URL.findall(body)), None)
    domain = (url or "").lower()
    source = next((v for k, v in SOURCES.items() if k in domain), "unknown")
    title = next((x for x in lines if x.lower() not in (msg.get("subject", "").lower(), "apply now:" ) and not URL.search(x) and not x.lower().startswith(("subject:", "apply now"))), None)
    company = location = None
    for line in lines:
        if line == title or URL.search(line):
            continue
        sep = next((candidate for candidate in ("\u00b7", "|", " - ") if candidate in line), None)
        if sep:
            company, location = (part.strip() for part in line.split(sep, 1))
            break
    return {"source": source, "title": title, "company": company, "location": location, "apply_url": url}

if __name__ == "__main__":
    for p in sorted(Path(__file__).parent.glob("*.eml")):
        print(p.stem, parse(p.read_text()))
