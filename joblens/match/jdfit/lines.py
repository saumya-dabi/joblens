"""Resume text -> addressable evidence lines L1..Ln.

The engine cites resume lines by id, so a resume has to be split into stable, short lines first. Rules:
- Bullets ('-', '*', '•', '·', '▪', '–', '◦' or '1.') are evidence lines. A following line that starts in lower
  case (a PDF wrap) is joined to the previous line.
- A non-bullet line shorter than 130 chars that doesn't end in '.' and isn't a list (no 'Label: values' and fewer
  than 3 commas, unless it carries a year or 'Present', as role lines do) is a header: it becomes the
  section/role context of the lines below it.
- Other paragraphs are split into sentences; each sentence of at least 25 chars is a line.
- Contact lines (email, phone, URL only) are dropped. Lines are capped at 400 chars and 80 lines in total.

Ids depend only on the text, so the same resume always yields the same ids (the cache relies on that).
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

MAX_LINES = 80
MAX_LINE_CHARS = 400
BULLET = re.compile(r"^\s*(?:[-*•·▪–◦●■]|\d{1,2}[.)])\s+")
CONTACT = re.compile(r"@|https?://|www\.|linkedin\.com|github\.com|^\+?[\d\s()./-]{7,}$", re.IGNORECASE)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(])")


@dataclass(frozen=True)
class ResumeLine:
    id: str
    section: str
    text: str


def resume_sha256(text: str) -> str:
    """Hash of the whitespace-normalised resume text (the match_cache key)."""
    norm = re.sub(r"\s+", " ", text or "").strip()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def _is_header(line: str) -> bool:
    if len(line) >= 130 or line.endswith((".", ";")):
        return False
    if re.search(r":\s*\S.{15,}", line):  # "Product: roadmapping, PRDs, ..." is content
        return False
    return line.count(",") < 3 or bool(re.search(r"\b(?:19|20)\d\d\b|present", line, re.IGNORECASE))


def resume_lines(text: str) -> list[ResumeLine]:
    raw_items: list[tuple[str, str]] = []  # (section, text)
    section = "Resume"
    last_was_bullet = False
    for raw in (text or "").splitlines():
        line = re.sub(r"\s+", " ", raw).strip()
        if not line:
            last_was_bullet = False
            continue
        if CONTACT.search(line) and len(line) < 120:
            continue
        if BULLET.match(line):
            raw_items.append((section, BULLET.sub("", line).strip()))
            last_was_bullet = True
            continue
        if last_was_bullet and raw_items and line[:1].islower():
            sec, prev = raw_items[-1]
            raw_items[-1] = (sec, f"{prev} {line}")
            continue
        last_was_bullet = False
        if _is_header(line):
            section = line.strip(" :|")
            continue
        for sent in SENTENCE_SPLIT.split(line):
            sent = sent.strip()
            if len(sent) >= 25:
                raw_items.append((section, sent))
    out: list[ResumeLine] = []
    for sec, t in raw_items:
        t = t.strip(" \t•-*·")
        if len(t) < 3:
            continue
        out.append(ResumeLine(f"L{len(out) + 1}", sec[:160], t[:MAX_LINE_CHARS]))
        if len(out) >= MAX_LINES:
            break
    return out
