"""Fetch a public page and print the sentences that match keywords (evidence helper for RESEARCH-2).

    .venv/bin/python docs/design/research2/tools/grep_page.py URL kw1 kw2 ...

Stores the plain text in the scratch dir so quotes can be checked later.
"""

from __future__ import annotations

import hashlib
import html
import re
import sys
from pathlib import Path

import httpx

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/141.0.0.0 Safari/537.36"
OUT = Path.home() / ".hermes/cache/scratch/joblens-r2/text"
OUT.mkdir(parents=True, exist_ok=True)


def text_of(url: str) -> str:
    r = httpx.get(url, headers={"User-Agent": UA, "Accept-Language": "en"}, follow_redirects=True, timeout=30)
    h = r.text
    h = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", h)
    h = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>|</div>", "\n", h)
    t = html.unescape(re.sub(r"<[^>]+>", " ", h))
    t = re.sub(r"[ \t\r\f\v]+", " ", t)
    t = re.sub(r"\n\s*\n+", "\n", t)
    return f"[{r.status_code}] " + t


def main() -> None:
    url, kws = sys.argv[1], sys.argv[2:]
    t = text_of(url)
    (OUT / (hashlib.md5(url.encode()).hexdigest()[:10] + ".txt")).write_text(url + "\n" + t)
    print(url, "chars", len(t), t[:6])
    sents = re.split(r"(?<=[.!?])\s+|\n", t)
    seen = set()
    for s in sents:
        s2 = s.strip()
        if len(s2) < 20 or s2 in seen:
            continue
        if any(k.lower() in s2.lower() for k in kws):
            seen.add(s2)
            print("  >", s2[:400])


if __name__ == "__main__":
    main()
