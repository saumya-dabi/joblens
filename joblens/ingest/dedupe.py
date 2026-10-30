"""Near-duplicate detection for job postings: title normalization, MinHash over description shingles, and a
pairwise `is_duplicate` decision that explains itself.

Rule (see evals/dedupe/README.md): two listings are duplicates when a job seeker would see them as the same opening:
same company, the same role (title equal up to word order, gender tags, req ids, location suffixes and abbreviations;
seniority must match), and the same place (same city, or one side only gives the same country / remote in the same
country). Different cities are different listings, even with an identical description. Same title and place but a
materially different description (another team) is not a duplicate either.

Records are mappings (or objects) with: source_id, external_id, title, company_name, city, country_code, workplace,
canonical_url, and either description_text or a precomputed `desc_sig` (from `desc_signature`).
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

from joblens.ingest.normalize import norm_key

SHINGLE = 5
NUM_PERM = 128
DESC_NEAR_DUP = 0.9  # Jaccard on 5-shingles: "the same text"
DESC_SAME_JOB = 0.5  # same title and place: descriptions must not contradict (another team) when both exist
MIN_DESC_SHINGLES = 30  # shorter descriptions are too small to compare

_TOKEN = re.compile(r"[a-z0-9]+")


def _fold(s: str | None) -> str:
    return unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()


# --- descriptions ------------------------------------------------------------------------------------------------


def shingles(text: str | None, k: int = SHINGLE) -> set[int]:
    """Hashed word k-shingles of a description (lower-cased, punctuation dropped)."""
    toks = _TOKEN.findall(_fold(text))
    if len(toks) < k:
        return {_h(" ".join(toks))} if toks else set()
    return {_h(" ".join(toks[i : i + k])) for i in range(len(toks) - k + 1)}


def _h(s: str) -> int:
    return int.from_bytes(hashlib.blake2b(s.encode(), digest_size=8).digest(), "big")


def jaccard(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


@dataclass(frozen=True)
class DescSig:
    """MinHash signature of a description plus its shingle count (lets us estimate containment too)."""

    mins: tuple[int, ...]
    n: int

    def to_hex(self) -> str:
        return f"{self.n:x}:" + "".join(f"{m & 0xFFFFFFFF:08x}" for m in self.mins)

    @classmethod
    def from_hex(cls, s: str) -> DescSig:
        n, _, body = s.partition(":")
        return cls(tuple(int(body[i : i + 8], 16) for i in range(0, len(body), 8)), int(n, 16))


def desc_signature(text: str | None) -> DescSig:
    """One-permutation MinHash (one hash per shingle, NUM_PERM bins, rotation densification): pure Python and fast
    enough to sign every description at ingest time (~1 ms for a typical posting)."""
    sh = shingles(text)
    if not sh:
        return DescSig((), 0)
    empty = 1 << 64
    bins = [empty] * NUM_PERM
    for h in sh:
        b, v = h % NUM_PERM, h // NUM_PERM
        if v < bins[b]:
            bins[b] = v
    out = []
    for i in range(NUM_PERM):
        j, dist = i, 0
        while bins[j] == empty:  # borrow the next non-empty bin, tagged with the distance
            j, dist = (j + 1) % NUM_PERM, dist + 1
        out.append((bins[j] + dist * 0x9E3779B1) & 0xFFFFFFFF)
    return DescSig(tuple(out), len(sh))


def sig_similarity(a: DescSig, b: DescSig) -> tuple[float, float]:
    """(estimated Jaccard, estimated containment of the smaller in the larger)."""
    if not a.mins or not b.mins:
        return 0.0, 0.0
    j = sum(x == y for x, y in zip(a.mins, b.mins, strict=False)) / len(a.mins)
    inter = j * (a.n + b.n) / (1 + j)
    return j, min(1.0, inter / max(1, min(a.n, b.n)))


# --- titles ------------------------------------------------------------------------------------------------------

_GENDER = re.compile(
    r"\(?\b(?:[mwfdhxi]\s*/\s*){1,3}[mwfdhxi]\b\)?|\((?:all genders?|gn|genderneutral|m/w/d|w/m/d|f/m/x|h/f|f/h)\)"
    r"|\*innen|\binnen\b",
    re.I,
)
_REQ = re.compile(
    r"\(?\b(?:req(?:uisition)?|job)?\s*(?:id|#|no\.?)\s*:?\s*[a-z]*-?\d{3,}\b\)?|\b(?:r|jr|req)-?\d{4,}\b|#\d+",
    re.I,
)
_WORKPLACE = re.compile(
    r"\b(?:fully\s+)?(?:remote|hybrid|on-?site|in-?office|onsite|wfh|work from home)(?:\s+(?:first|friendly|eligible|"
    r"possible|optional|ok))?\b",
    re.I,
)
_ABBR = {
    "sr": "senior", "snr": "senior", "jr": "junior", "mgr": "manager", "assoc": "associate", "eng": "engineer",
    "engr": "engineer", "dev": "developer", "swe": "software engineer", "sde": "software development engineer",
    "vp": "vice president", "svp": "senior vice president", "evp": "executive vice president", "dir": "director",
    "acct": "account", "exec": "executive", "admin": "administrator", "ops": "operations", "rep": "representative",
    "coord": "coordinator", "spec": "specialist", "tech": "technician", "asst": "assistant", "intl": "international",
    "1": "i", "2": "ii", "3": "iii", "4": "iv", "5": "v", "and": "", "the": "", "of": "", "for": "", "a": "",
    "to": "", "in": "", "with": "", "f": "", "m": "", "w": "", "d": "", "x": "",
}  # fmt: skip
# Title words that happen to be place names ("Engineer - Mobile" is not Mobile, Alabama).
_NOT_PLACES = {
    "mobile", "reading", "normal", "enterprise", "commerce", "security", "energy", "platform", "growth", "media",
    "design", "data", "cloud", "web", "android", "ios", "payments", "billing", "search", "ads", "home", "lead",
    "independence", "liberty", "victoria", "florence", "orange", "salem", "phoenix", "aurora", "mercury", "apex",
    "nexus", "summit", "progress", "union", "unity", "harmony", "temple", "irving", "eugene", "troy", "marion",
    "jackson", "madison", "lincoln", "franklin", "clinton", "washington", "columbia", "charlotte", "austin",
}  # fmt: skip
SENIORITY = {
    "intern", "internship", "trainee", "apprentice", "junior", "graduate", "entry", "associate", "senior", "staff",
    "principal", "lead", "head", "director", "vice", "president", "chief", "distinguished", "fellow", "i", "ii",
    "iii", "iv", "v", "vi", "manager", "supervisor", "deputy", "mid",
}  # fmt: skip


@lru_cache(maxsize=100_000)
def normalize_title(title: str | None) -> str:
    """Canonical title text: 'Sr. Backend Engineer (m/w/d) - Remote, Berlin' -> 'senior backend engineer'.

    Seniority and level words are kept: 'Senior Engineer' and 'Engineer' are different jobs.
    """
    s = title or ""
    s = _GENDER.sub(" ", s)
    s = _REQ.sub(" ", s)
    s = _WORKPLACE.sub(" ", s)
    s = _strip_location_suffix(s)
    s = (
        _fold(s)
        .replace("c++", " cpp ")
        .replace("c#", " csharp ")
        .replace("&", " and ")
        .replace("+", " plus ")
    )
    out: list[str] = []
    for tok in _TOKEN.findall(s):
        tok = _ABBR.get(tok, tok)
        if tok:
            out.extend(tok.split())
    return " ".join(out)


def _strip_location_suffix(s: str) -> str:
    """Drop a trailing ' - London' / ' (Berlin, Germany)' / ', NYC' when that piece is a place."""
    from joblens.ingest.geo import parse_location

    for _ in range(2):
        m = re.search(r"(?:\s[-–—|/@]\s*|\s*\(|,\s*|\s+in\s+)([^-–—|/@(),]+?)\)?\s*$", s)
        if not m:
            break
        tail = m.group(1).strip()
        if not tail or len(tail.split()) > 4:
            break
        loc = parse_location(tail)
        if _fold(tail).strip() in _NOT_PLACES:
            break
        if loc.country_code or (loc.region and loc.city is None):
            s = s[: m.start()]
        else:
            break
    return s


def title_tokens(title: str | None) -> frozenset[str]:
    return frozenset(normalize_title(title).split())


def seniority_markers(title: str | None) -> frozenset[str]:
    return frozenset(t for t in title_tokens(title) if t in SENIORITY)


def title_similarity(a: str | None, b: str | None) -> float:
    return jaccard(set(title_tokens(a)), set(title_tokens(b)))


# --- pairwise decision -------------------------------------------------------------------------------------------


def _get(r: Any, key: str) -> Any:
    if isinstance(r, Mapping):
        return r.get(key)
    return getattr(r, key, None)


def _sig(r: Any) -> DescSig | None:
    sig = _get(r, "desc_sig")
    if isinstance(sig, str):
        sig = DescSig.from_hex(sig)
    if sig is None:
        sig = desc_signature(_get(r, "description_text"))
    return sig if sig.n >= MIN_DESC_SHINGLES else None


def description_similarity(a: Any, b: Any) -> tuple[float, float] | None:
    """(Jaccard, containment) between two records' descriptions; exact when both texts are present."""
    ta, tb = _get(a, "description_text"), _get(b, "description_text")
    if ta and tb:
        sa, sb = shingles(ta), shingles(tb)
        if len(sa) < MIN_DESC_SHINGLES or len(sb) < MIN_DESC_SHINGLES:
            return None
        inter = len(sa & sb)
        return inter / len(sa | sb), inter / min(len(sa), len(sb))
    siga, sigb = _sig(a), _sig(b)
    if siga is None or sigb is None:
        return None
    return sig_similarity(siga, sigb)


_LIST_SPLIT = re.compile(r"\s*(?:[;,/|&+•]|\s-\s|\band\b|\bor\b|\(|\))\s*")


@lru_cache(maxsize=100_000)
def countries_mentioned(raw: str | None) -> frozenset[str]:
    """Every country a (possibly multi-location) location string names: 'Germany, Ireland, Sweden' -> {DE, IE, SE}."""
    from joblens.ingest.geo import parse_location

    if not raw:
        return frozenset()
    out = {parse_location(raw).country_code}
    out.update(
        parse_location(piece).country_code for piece in _LIST_SPLIT.split(raw) if piece and len(piece) > 1
    )
    return frozenset(c for c in out if c)


_LOC_NOISE = {
    "remote", "hybrid", "onsite", "on", "site", "office", "in", "the", "only", "based", "usa", "us", "uk", "united",
    "states", "kingdom", "of", "america", "metro", "area", "greater",
}  # fmt: skip


@lru_cache(maxsize=100_000)
def site_qualifier(raw: str | None) -> str:
    """What a location string says beyond city/region/country: 'Mesa, AZ: Alma School/ US 60' -> 'alma school 60'.

    Two postings on the same board with the same city but different qualifiers are different sites (gyms, yards,
    stores)."""
    from joblens.ingest.geo import country_name, parse_location
    from joblens.ingest.geo_data import tables

    if not raw:
        return ""
    loc = parse_location(raw)
    known = set(
        _TOKEN.findall(
            _fold(" ".join(x for x in (loc.city, loc.region, country_name(loc.country_code)) if x))
        )
    )
    t = tables()

    def is_code(tok: str) -> bool:  # the region's or country's own abbreviation ("TX", "DE", "NSW")
        up = tok.upper()
        if up == loc.country_code or t.iso3.get(up) == loc.country_code:
            return True
        return any(cc == loc.country_code and t.admin_names.get((cc, code), "").endswith(loc.region or "?")
                   for cc, code in t.admin_abbr.get(up, ()))  # fmt: skip

    toks = [
        tok
        for tok in _TOKEN.findall(_fold(raw))
        if tok not in known and tok not in _LOC_NOISE and not is_code(tok)
    ]
    return " ".join(toks)


def location_relation(a: Any, b: Any) -> str:
    """'same' | 'compatible' (one side vaguer, or a multi-location list that includes the other) | 'different'."""
    cca, ccb = _get(a, "country_code"), _get(b, "country_code")
    cia, cib = norm_key(_get(a, "city")), norm_key(_get(b, "city"))
    ra = _get(a, "workplace") == "remote"
    rb = _get(b, "workplace") == "remote"
    if cca and ccb and cca != ccb:
        # "Sweden (Remote)" vs "Germany, Ireland, Spain, Sweden, UK": a remote listing open in several countries
        # names the other's country. An on-site multi-office listing ("NYC, US or London, UK") does not make a
        # London copy the same row: the merged job would show one office only (scorecard S4), so it stays apart.
        if (ra or rb) and (
            ccb in countries_mentioned(_get(a, "location_raw"))
            or cca in countries_mentioned(_get(b, "location_raw"))
        ):
            return "compatible"
        return "different"
    if cia and cib:
        if cia != cib:
            return "different" if not (ra and rb) else ("same" if cca and cca == ccb else "compatible")
        if _get(a, "source_id") == _get(b, "source_id"):
            qa, qb = site_qualifier(_get(a, "location_raw")), site_qualifier(_get(b, "location_raw"))
            if qa != qb:
                return (
                    "different"  # same board, same city, different site ("Dallas, TX" vs "Dallas, TX (NE)")
                )
        return "same"
    if ra and rb:
        return "same" if cca == ccb else "compatible"
    if not cia and not cib and cca == ccb:
        return "same"
    return "compatible"  # one side has a city, the other only a country (or nothing)


def title_location(title: str | None) -> tuple[str | None, str | None]:
    """(city, country) named in a title suffix: 'Data Collector - Vienna, Austria' -> ('Vienna', 'AT')."""
    from joblens.ingest.geo import parse_location

    stripped = _strip_location_suffix(title or "")
    if stripped == (title or ""):
        return None, None
    loc = parse_location((title or "")[len(stripped) :].strip(" -–—|/@(),"))
    return norm_key(loc.city) or None, loc.country_code


def _ext_id(r: Any) -> str:
    return str(_get(r, "external_id") or "").rsplit(":", 1)[-1]


def is_duplicate(a: Any, b: Any) -> tuple[bool, str]:
    """Decide whether two postings are the same opening. Returns (is_dup, reason)."""
    if _get(a, "source_id") == _get(b, "source_id") and _get(a, "external_id") == _get(b, "external_id"):
        return True, "same source id"
    ua, ub = _get(a, "canonical_url"), _get(b, "canonical_url")
    if ua and ua == ub:
        return True, "same canonical url"
    if (
        _get(a, "source_id") == _get(b, "source_id")
        and _ext_id(a).isdigit()
        and len(_ext_id(a)) >= 6
        and _ext_id(a) == _ext_id(b)
    ):
        return True, "same ATS job id on two boards"
    if norm_key(_get(a, "company_name")) != norm_key(_get(b, "company_name")):
        return False, "different company"
    if seniority_markers(_get(a, "title")) != seniority_markers(_get(b, "title")):
        return False, "different seniority/level"
    loc = location_relation(a, b)
    if loc == "different":
        return False, "different location"
    tla, tlb = title_location(_get(a, "title")), title_location(_get(b, "title"))
    if tla != (None, None) and tlb != (None, None) and tla != tlb:
        return False, "different location named in the titles"
    same_title = title_tokens(_get(a, "title")) == title_tokens(_get(b, "title"))
    sim = description_similarity(a, b)
    if same_title:
        if sim is None:
            return (
                (True, "same company/title/location") if loc == "same" else (False, "vague location, no text")
            )
        j, cont = sim
        if loc == "same" and (j >= DESC_SAME_JOB or cont >= 0.8):
            return True, f"same company/title/location, text J={j:.2f} C={cont:.2f}"
        if loc == "compatible" and j >= DESC_NEAR_DUP:
            return True, f"same company/title, compatible location, near-identical text J={j:.2f}"
        return False, f"same title but text differs (J={j:.2f} C={cont:.2f}, location {loc})"
    tsim = title_similarity(_get(a, "title"), _get(b, "title"))
    if sim is not None and tsim >= 0.8:
        j, _ = sim
        if j >= DESC_NEAR_DUP:
            return True, f"near-duplicate text J={j:.2f}, title sim {tsim:.2f}"
    return False, f"different title (sim {tsim:.2f})"


def fingerprint_rule(a: Any, b: Any) -> tuple[bool, str]:
    """Baseline: the store's current rule (source id, canonical URL, company|title|city|country fingerprint)."""
    from joblens.ingest.normalize import fingerprint

    if _get(a, "source_id") == _get(b, "source_id") and _get(a, "external_id") == _get(b, "external_id"):
        return True, "same source id"
    if _get(a, "canonical_url") and _get(a, "canonical_url") == _get(b, "canonical_url"):
        return True, "same canonical url"

    def fp(r: Any) -> str:
        return fingerprint(
            _get(r, "company_name") or "",
            _get(r, "title") or "",
            _get(r, "city"),
            _get(r, "country_code"),
            _get(r, "workplace") or "",
        )

    return (True, "fingerprint") if fp(a) == fp(b) else (False, "fingerprint differs")


def candidate_pairs(records: Iterable[Any], bands: int = 32) -> set[tuple[int, int]]:
    """LSH over MinHash signatures: index pairs whose descriptions likely have Jaccard >= ~0.8 (32 bands x 4 rows)."""
    rows = NUM_PERM // bands
    buckets: dict[tuple[int, tuple[int, ...]], list[int]] = {}
    for idx, r in enumerate(records):
        sig = _sig(r)
        if sig is None:
            continue
        for band in range(bands):
            buckets.setdefault((band, sig.mins[band * rows : (band + 1) * rows]), []).append(idx)
    out: set[tuple[int, int]] = set()
    for ids in buckets.values():
        if 1 < len(ids) <= 200:
            out.update((ids[i], ids[j]) for i in range(len(ids)) for j in range(i + 1, len(ids)))
    return out
