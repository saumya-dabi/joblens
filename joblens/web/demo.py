"""One-click demo (P9, scorecard S12): a first-time visitor sees a ranked feed without uploading or signing in.

The sample resume (`demo_resume.txt`) is FICTIONAL ("Alex Rivera (fictional sample)") and labelled so in the file
and in the UI. It is parsed once per process (rules parser, the same path as POST /api/profile) and the cached
result is cloned into the visitor's own guest session as a normal profile row, so save, track, detail and the deep
check work exactly as after a real upload, and the 24 h guest purge and "Delete my data" apply unchanged.

Bot safety: GET /demo is disallowed in robots.txt; a session that already holds the demo profile reuses it; a
session holding a real profile gets a confirm page instead of losing it; and a per-IP and a global hourly cap
bound how many demo sessions anonymous clients can create.
"""

from __future__ import annotations

import hashlib
import logging
import sqlite3
import threading
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from joblens.profile.extract import extract_text
from joblens.profile.models import Preferences, Profile, default_preferences
from joblens.profile.rules import parse_text

log = logging.getLogger("joblens.web.demo")

SAMPLE_PATH = Path(__file__).resolve().parent / "demo_resume.txt"
SAMPLE_NAME = "Alex Rivera"
SAMPLE_ROLE = "a senior product manager in Austin, TX, open to remote"

PER_IP_PER_HOUR = 30
GLOBAL_PER_HOUR = 600
_WINDOW_S = 3600.0


@dataclass(frozen=True)
class Sample:
    sha256: str  # resume_sha256 of the profile row: marks a profile as the demo
    text: str
    profile: Profile
    prefs: Preferences


def _sample_bytes() -> bytes:
    return SAMPLE_PATH.read_bytes()


def demo_sha256() -> str:
    """sha256 of the sample file, as POST /api/profile would record it (cheap; no parse)."""
    return _sha(_sample_bytes())


@lru_cache(maxsize=1)
def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_demo_profile(conn: sqlite3.Connection, profile_id: int | None) -> bool:
    """True when the profile was cloned from the fictional sample (its resume_sha256 is demo_sha256()). The demo is
    never a user's own data: a guest's demo profile stays with the guest session at sign-in (auth.store, R11b)."""
    if not profile_id:
        return False
    row = conn.execute("SELECT resume_sha256 FROM profiles WHERE id = ?", (profile_id,)).fetchone()
    return bool(row) and row[0] == demo_sha256()


@lru_cache(maxsize=4)
def _parse(data: bytes, as_of: tuple[int, int]) -> tuple[str, Profile, Preferences]:
    text = extract_text(data, len(data) + 1).text  # the same text extraction as an upload
    profile = parse_text(text, as_of)
    return text, profile, default_preferences(profile)


def sample(as_of: tuple[int, int]) -> Sample:
    """The parsed sample, cached per (file content, month): years of experience are computed as of the month."""
    data = _sample_bytes()
    text, profile, prefs = _parse(data, as_of)
    # model_copy: callers may not mutate the cached objects
    return Sample(_sha(data), text, profile.model_copy(deep=True), prefs.model_copy(deep=True))


_warm_started: set[tuple[int, int]] = set()
_warm_lock = threading.Lock()


def _warm(data: bytes, as_of: tuple[int, int], db_path: str | None) -> None:
    _text, profile, prefs = _parse(data, as_of)
    if not db_path or db_path == ":memory:":
        return
    # One throwaway ranking on its own read-only connection loads the per-database job metadata snapshot, the
    # vector index and the query embedding, so the first demo feed (and the first real upload) after a restart
    # doesn't pay for them.
    import sqlite3

    from joblens.match.feed import pool_seniority, rank_feed
    from joblens.match.retrieve import FeedOptions

    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            rank_feed(
                conn, profile, prefs, links=[], options=FeedOptions(seniority=pool_seniority(prefs, None))
            )
        finally:
            conn.close()
    except Exception:  # best effort: a cold first click still works, only slower
        log.warning("demo warm-up ranking failed", exc_info=True)


def warm(as_of: tuple[int, int], db_path: str | None = None) -> bool:
    """Parse the sample (and warm the ranking caches for `db_path`) in a daemon thread, once per month per process,
    so the first demo click after a restart is fast. Called from the landing page. True when it started a thread."""
    with _warm_lock:
        if as_of in _warm_started:
            return False
        _warm_started.add(as_of)
    threading.Thread(
        target=_warm, args=(_sample_bytes(), as_of, db_path), name="demo-warm", daemon=True
    ).start()
    return True


class CreationLimiter:
    """Sliding one-hour window of demo-session creations, per client IP and in total (in memory, per process)."""

    def __init__(
        self, per_ip: int = PER_IP_PER_HOUR, total: int = GLOBAL_PER_HOUR, window_s: float = _WINDOW_S
    ):
        self.per_ip, self.total, self.window_s = per_ip, total, window_s
        self._by_ip: dict[str, deque[float]] = defaultdict(deque)
        self._all: deque[float] = deque()
        self._lock = threading.Lock()

    def _trim(self, q: deque[float], now: float) -> None:
        while q and q[0] <= now - self.window_s:
            q.popleft()

    def allow(self, ip: str | None, now: float | None = None) -> bool:
        now = time.monotonic() if now is None else now
        key = ip or "-"
        with self._lock:
            self._trim(self._all, now)
            q = self._by_ip[key]
            self._trim(q, now)
            if len(q) >= self.per_ip or len(self._all) >= self.total:
                return False
            q.append(now)
            self._all.append(now)
            if len(self._by_ip) > 10_000:  # drop idle keys so the map stays bounded
                for k in [k for k, v in self._by_ip.items() if not v]:
                    del self._by_ip[k]
            return True

    def reset(self) -> None:
        with self._lock:
            self._by_ip.clear()
            self._all.clear()


limiter = CreationLimiter()
