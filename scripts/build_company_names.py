"""Build data/seeds/company_names.tsv (ats<TAB>slug<TAB>name) for ATS boards whose API carries no company name.

Free sources, checked live on 2026-10-29:
- The open job board directory used by scripts/seed_merge.py has a `company` column, but for Lever and Ashby it
  only repeats the slug (2,486/2,486 Ashby and 163/163 Lever rows), so it is not used.
- The Ashby posting API (api.ashbyhq.com/posting-api/job-board/<slug>) returns only {jobs, apiVersion}. The hosted
  board page jobs.ashbyhq.com/<slug> embeds `"organization":{"organizationId":..,"name":"<name>"` and has
  `<title><name> Jobs</title>`; unknown slugs return 404 with `"organization":null`.
- Lever hosted pages jobs.lever.co/<slug> (or jobs.eu.lever.co/<slug>) have `<title><name></title>`; unknown
  slugs return 404 with the title 'Not found – 404 error'.

One request per slug per host, 1 request/second per host (Lever and Ashby run in parallel). Already-named slugs are
skipped, so the script can be re-run to fill gaps. Slugs with no name found are left out: the connectors fall back
to joblens.ingest.seeds.prettify_slug at runtime.

Usage: .venv/bin/python scripts/build_company_names.py [--ats lever --ats ashby] [--limit N] [--interval 1.0]
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import threading
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from joblens.ingest.seeds import NAMES_FILE, SEED_DIR, load_seeds  # noqa: E402

UA = "JobLensBot/0.1 (+https://getjoblens.vercel.app)"
HEADER = (
    "# ats\tslug\tname - company display names from each board's own hosted page "
    "(jobs.lever.co/<slug> <title>, jobs.ashbyhq.com/<slug> organization.name), built by "
    "scripts/build_company_names.py"
)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_ASHBY_ORG = re.compile(r'"organization":\{"organizationId":"[^"]*","name":("(?:[^"\\]|\\.)*")')
_BAD_TITLES = {"", "jobs", "not found – 404 error", "not found - 404 error", "lever", "ashby"}


def clean_name(name: str | None) -> str | None:
    if not name:
        return None
    n = re.sub(r"\s+", " ", html.unescape(name)).strip()
    n = re.sub(r"\s*\[[^\]]*\]$", "", n)  # 'Hightouch - Analytics [old]'
    n = re.sub(r"\s+(Careers|Jobs)$", "", n, flags=re.I).strip()  # 'Radical Health Careers'
    if n.lower() in _BAD_TITLES or "404" in n or len(n) > 120:
        return None
    return n


def name_from_lever_html(text: str) -> str | None:
    m = _TITLE.search(text or "")
    return clean_name(m.group(1)) if m else None


def name_from_ashby_html(text: str) -> str | None:
    m = _ASHBY_ORG.search(text or "")
    if m:
        try:
            return clean_name(json.loads(m.group(1)))
        except ValueError:
            pass
    m = _TITLE.search(text or "")
    if m:
        t = re.sub(r"\s+Jobs$", "", html.unescape(m.group(1)).strip())
        return clean_name(t)
    return None


def name_from_lever_posting(page_html: str, job_title: str) -> str | None:
    """A posting page's <title> is '<Company> - <Job title>'."""
    m = _TITLE.search(page_html or "")
    if not m:
        return None
    t = re.sub(r"\s+", " ", html.unescape(m.group(1))).strip()
    suffix = " - " + re.sub(r"\s+", " ", job_title).strip()
    return clean_name(t[: -len(suffix)]) if job_title and t.endswith(suffix) else None


def fetch_lever(client: httpx.Client, slug: str) -> str | None:
    for host in ("https://jobs.lever.co", "https://jobs.eu.lever.co"):
        r = client.get(f"{host}/{slug}")
        if r.status_code == 200:
            return name_from_lever_html(r.text)
        if r.status_code == 429:
            raise RuntimeError("lever 429")
    # Some boards hide the index page (404) but serve postings: read one posting's page title.
    for api in ("https://api.lever.co", "https://api.eu.lever.co"):
        r = client.get(f"{api}/v0/postings/{slug}?mode=json&limit=1")
        if r.status_code == 200 and isinstance(r.json(), list) and r.json():
            post = r.json()[0]
            page = client.get(post.get("hostedUrl") or "")
            if page.status_code == 200:
                return name_from_lever_posting(page.text, post.get("text") or "")
            return None
    return None


def fetch_ashby(client: httpx.Client, slug: str) -> str | None:
    r = client.get(f"https://jobs.ashbyhq.com/{slug}")
    if r.status_code == 429:
        raise RuntimeError("ashby 429")
    return name_from_ashby_html(r.text) if r.status_code == 200 else None


FETCHERS = {"lever": fetch_lever, "ashby": fetch_ashby}


def read_tsv(path: Path) -> dict[tuple[str, str], str]:
    out: dict[tuple[str, str], str] = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("#") or not line.strip():
                continue
            parts = line.split("\t")
            if len(parts) >= 3 and parts[2].strip():
                out[(parts[0], parts[1])] = parts[2].strip()
    return out


def write_tsv(path: Path, names: dict[tuple[str, str], str]) -> None:
    names = {
        k: clean_name(v) or v for k, v in names.items()
    }  # re-clean on every write (cleaning rules evolve)
    lines = [HEADER] + [
        f"{a}\t{s}\t{n}" for (a, s), n in sorted(names.items(), key=lambda kv: (kv[0][0], kv[0][1].lower()))
    ]
    tmp = path.with_suffix(".tmp")
    tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tmp.replace(path)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--ats", action="append", choices=sorted(FETCHERS))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--interval", type=float, default=1.0, help="seconds between requests per host")
    ap.add_argument("--out", type=Path, default=SEED_DIR / NAMES_FILE)
    args = ap.parse_args()

    names = read_tsv(args.out)
    lock = threading.Lock()
    stats: dict[str, list[int]] = {}

    def work(ats: str) -> None:
        todo = [s for s in load_seeds(ats) if (ats, s) not in names]
        if args.limit:
            todo = todo[: args.limit]
        stats[ats] = [len(todo), 0, 0]
        with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": UA}) as client:
            for i, slug in enumerate(todo, 1):
                t0 = time.monotonic()
                try:
                    name = FETCHERS[ats](client, slug)
                except RuntimeError as exc:
                    print(f"{ats}: {exc}; stopping this ATS", flush=True)
                    break
                except httpx.HTTPError:
                    name = None
                with lock:
                    if name:
                        names[(ats, slug)] = name
                        stats[ats][1] += 1
                    else:
                        stats[ats][2] += 1
                    if i % 100 == 0:
                        write_tsv(args.out, names)
                        print(
                            f"{ats}: {i}/{len(todo)} named={stats[ats][1]} missing={stats[ats][2]}",
                            flush=True,
                        )
                time.sleep(max(0.0, args.interval - (time.monotonic() - t0)))

    threads = [threading.Thread(target=work, args=(a,)) for a in (args.ats or sorted(FETCHERS))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    write_tsv(args.out, names)
    for ats, (n, ok, miss) in stats.items():
        print(f"{ats}: fetched={n} named={ok} missing={miss}")
    print(f"total names in {args.out}: {len(names)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
