"""A polite HTTP client: per-host spacing, per-domain schedules for multi-tenant ATS domains, 429 back-off per
rate key, retries with backoff, daily caps, block detection, and a total deadline and size cap on every request.

Rate keys. Every request is spaced per host (the host lock is held for the request, so one host sees one request
at a time, `min_interval` apart). Hosts under a multi-tenant ATS domain (`DOMAIN_RULES`: every customer board is
its own subdomain, but the vendor rate-limits the whole domain) also share a domain schedule: request *starts* on
the domain are at least the domain interval apart, however many worker threads there are. Recruitee answered 429 at
~5.6 req/s spread over its subdomains (2026-10-29), which per-host spacing alone allowed.

429 handling. With `retry_429 > 0`, a 429 pauses the request's rate key (the domain for multi-tenant hosts, else the
host) for `Retry-After` seconds or an exponential back-off (30, 60, 120, 240 s, max 15 min), slows that key down
(interval x2 per 429, max x8, for the rest of the run) and retries. After `retry_429` consecutive 429s on a key the
key is blocked for the rest of this client's life: further requests to it fail fast with SourceBlocked, without
touching the network. 999 (LinkedIn's block answer) always raises at once, and `retry_429 = 0` (the default, used by
LinkedIn) raises SourceBlocked on the first 429 so the caller pauses the source.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import defaultdict
from urllib.parse import urlparse

import httpx

log = logging.getLogger("joblens.http")

BOT_UA = "JobLensBot/0.1 (+https://getjoblens.vercel.app)"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"

# Multi-tenant domains: (host suffix, labels kept in the rate key, seconds between request starts on that key).
# docs/sources.md has the table and the reasoning. The single-host APIs (boards-api.greenhouse.io, api.ashbyhq.com,
# apply.workable.com, api.smartrecruiters.com, api.lever.co) are already one key per vendor via per-host spacing.
DOMAIN_RULES: tuple[tuple[str, int, float], ...] = (
    ("recruitee.com", 2, 1.0),  # every <slug>.recruitee.com board shares one 1 req/s schedule
    ("myworkdayjobs.com", 3, 0.5),  # one schedule per Workday data centre (wd1, wd5, ...): 2 req/s each
)
BACKOFF_429_BASE = 30.0
BACKOFF_429_MAX = 900.0
MAX_SLOWDOWN = 8.0
TOTAL_TIMEOUT = 120.0  # seconds for a whole request including the body (httpx's timeout is per operation)
MAX_BYTES = 64 * 1024 * 1024  # biggest body accepted (a whole Greenhouse board with content is a few MB)


def domain_rule(host: str) -> tuple[str, float] | None:
    """(rate key, interval) for a host under a multi-tenant domain, else None.
    'acme.recruitee.com' -> ('recruitee.com', 1.0); 'x.wd5.myworkdayjobs.com' -> ('wd5.myworkdayjobs.com', 0.5)."""
    h = host.lower().split(":", 1)[0]
    for suffix, labels, interval in DOMAIN_RULES:
        if h == suffix or h.endswith("." + suffix):
            return ".".join(h.split(".")[-labels:]), interval
    return None


def rate_key(host: str) -> str:
    rule = domain_rule(host)
    return rule[0] if rule else host.lower().split(":", 1)[0]


class SourceBlocked(Exception):
    """The source answered 429/999 (or a challenge). `key` is the blocked rate key: the host, or the shared
    multi-tenant domain when `shared`. `cached` means no request was made (the key was already blocked)."""

    def __init__(
        self, host: str, status: int, key: str | None = None, shared: bool = False, cached: bool = False
    ):
        what = f"{key} (domain)" if shared and key else host
        super().__init__(f"{what} answered {status}" + (" earlier; request skipped" if cached else ""))
        self.host = host
        self.status = status
        self.key = key or host
        self.shared = shared
        self.cached = cached


class CapReached(Exception):
    pass


class PoliteClient:
    """Thread-safe. `min_interval` is seconds between requests to the same host (default 1 s)."""

    def __init__(
        self,
        min_interval: float = 1.0,
        host_intervals: dict[str, float] | None = None,
        host_caps: dict[str, int] | None = None,
        timeout: float = 25.0,
        retries: int = 3,
        user_agent: str = BOT_UA,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
        retry_429: int = 0,
        domain_intervals: dict[str, float] | None = None,
        total_timeout: float = TOTAL_TIMEOUT,
        max_bytes: int = MAX_BYTES,
    ):
        self.min_interval = min_interval
        self.host_intervals = host_intervals or {}
        self.host_caps = host_caps or {}
        self.retries = retries
        self.retry_429 = retry_429
        self.domain_intervals = domain_intervals or {}  # overrides DOMAIN_RULES intervals, keyed by rate key
        self.total_timeout = total_timeout
        self.max_bytes = max_bytes
        self.user_agent = user_agent
        self._sleep = sleep
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._last: dict[str, float] = {}
        self.requests: dict[str, int] = defaultdict(int)
        # Per rate key: next free start slot (shared keys), pause end, consecutive 429s, slowdown, blocked status.
        self._klock = threading.Lock()
        self._next_start: dict[str, float] = {}
        self._paused_until: dict[str, float] = {}
        self._consec_429: dict[str, int] = defaultdict(int)
        self._slowdown: dict[str, float] = defaultdict(lambda: 1.0)
        self.blocked_keys: dict[str, int] = {}
        self.count_429: dict[str, int] = defaultdict(int)
        self._tl = threading.local()
        self._client = httpx.Client(
            timeout=timeout, follow_redirects=True, transport=transport, headers={"User-Agent": user_agent}
        )

    def close(self) -> None:
        self._client.close()

    # --- request counting: a worker thread fetches one target at a time, so a per-thread count is exact ---------

    def reset_thread_requests(self) -> None:
        self._tl.n = 0

    def thread_requests(self) -> int:
        return getattr(self._tl, "n", 0)

    @property
    def total_requests(self) -> int:
        return sum(self.requests.values())

    def key_blocked(self, host_or_key: str) -> bool:
        return rate_key(host_or_key) in self.blocked_keys

    # --- scheduling ----------------------------------------------------------------------------------------------

    def _reserve_domain_slot(self, key: str, interval: float) -> float:
        """Reserve the next start slot on a shared domain key; returns the seconds to wait for it."""
        with self._klock:
            now = time.monotonic()
            start = max(now, self._next_start.get(key, 0.0), self._paused_until.get(key, 0.0))
            self._next_start[key] = start + self.domain_intervals.get(key, interval) * self._slowdown[key]
            return start - now

    def _wait_pause(self, key: str) -> None:
        with self._klock:
            wait = self._paused_until.get(key, 0.0) - time.monotonic()
        if wait > 0:
            self._sleep(wait)

    def _on_429(self, host: str, key: str, shared: bool, resp: httpx.Response) -> None:
        """Pause and slow down the key, or block it once its retries are spent (then raise SourceBlocked)."""
        with self._klock:
            self.count_429[key] += 1
            self._consec_429[key] += 1
            k = self._consec_429[key]
            if k > self.retry_429:
                self.blocked_keys[key] = resp.status_code
                pause = None
            else:
                pause = _retry_after(resp) or min(BACKOFF_429_MAX, BACKOFF_429_BASE * 2 ** (k - 1))
                self._paused_until[key] = max(self._paused_until.get(key, 0.0), time.monotonic() + pause)
                self._slowdown[key] = min(MAX_SLOWDOWN, self._slowdown[key] * 2)
        if pause is None:
            log.warning(
                "rate key blocked after repeated 429s",
                extra={"host": host, "rate_key": key, "n_429": k, "shared": shared},
            )
            raise SourceBlocked(host, resp.status_code, key=key, shared=shared)
        log.warning(
            "429: pausing rate key",
            extra={"host": host, "rate_key": key, "pause_s": round(pause, 1), "n_429": k, "shared": shared},
        )

    # --- requests ------------------------------------------------------------------------------------------------

    def _send(self, method: str, url: str, **kw) -> httpx.Response:
        """One HTTP exchange with a total deadline and a body size cap. httpx's timeout applies per connect/read
        operation, so a server that trickles a body could otherwise hold a worker (and its board) for hours."""
        deadline = time.monotonic() + self.total_timeout
        req = self._client.build_request(method, url, **kw)
        resp = self._client.send(req, stream=True)
        if resp.is_stream_consumed:  # already in memory (in-process transports such as httpx.MockTransport)
            resp.close()
            return resp
        try:
            chunks, size = [], 0
            for chunk in resp.iter_raw():
                size += len(chunk)
                if size > self.max_bytes:
                    raise httpx.ReadError(f"response body over {self.max_bytes} bytes", request=resp.request)
                if time.monotonic() > deadline:
                    raise httpx.ReadTimeout(
                        f"request took over {self.total_timeout:.0f}s", request=resp.request
                    )
                chunks.append(chunk)
        finally:
            resp.close()
        return httpx.Response(
            resp.status_code,
            headers=resp.headers,
            content=b"".join(chunks),
            request=resp.request,
            extensions=resp.extensions,
        )

    def request(self, method: str, url: str, **kw) -> httpx.Response:
        host = urlparse(url).netloc
        rule = domain_rule(host)
        shared = rule is not None
        key = rule[0] if rule else host.lower()
        attempt = 0
        while True:
            if key in self.blocked_keys:  # this key used up its 429 retries: no more requests to it
                raise SourceBlocked(host, self.blocked_keys[key], key=key, shared=shared, cached=True)
            if not shared:
                self._wait_pause(key)
            with self._locks[host]:
                cap = self.host_caps.get(host)
                if cap is not None and self.requests[host] >= cap:
                    raise CapReached(f"cap {cap} reached for {host}")
                gap = self.host_intervals.get(host, self.min_interval) * (
                    1.0 if shared else self._slowdown[key]
                )
                wait = self._last.get(host, 0.0) + gap - time.monotonic()
                if wait > 0:
                    self._sleep(wait)
                if shared:
                    slot_wait = self._reserve_domain_slot(key, rule[1])
                    if slot_wait > 0:
                        self._sleep(slot_wait)
                self.requests[host] += 1
                self._tl.n = getattr(self._tl, "n", 0) + 1
                try:
                    resp = self._send(method, url, **kw)
                except httpx.TransportError as exc:
                    resp = None
                    err: Exception | None = exc
                else:
                    err = None
                finally:
                    self._last[host] = time.monotonic()
            if resp is not None and resp.status_code == 999:
                raise SourceBlocked(host, 999, key=key, shared=shared)
            if resp is not None and resp.status_code == 429:
                if self.retry_429 <= 0:
                    raise SourceBlocked(host, 429, key=key, shared=shared)
                self._on_429(host, key, shared, resp)  # raises once the key is out of retries
                continue
            if resp is not None:
                with self._klock:
                    self._consec_429[key] = 0
            retryable = resp is None or resp.status_code in (500, 502, 503, 504)
            if retryable and attempt < self.retries:
                attempt += 1
                backoff = min(30.0, 2.0**attempt)
                log.warning(
                    "retry",
                    extra={
                        "host": host,
                        "attempt": attempt,
                        "backoff": backoff,
                        "status": resp.status_code if resp is not None else None,
                        "err": repr(err) if err else None,
                    },
                )
                self._sleep(backoff)
                continue
            if resp is None:
                raise err  # type: ignore[misc]
            return resp

    def get(self, url: str, **kw) -> httpx.Response:
        return self.request("GET", url, **kw)

    def post(self, url: str, **kw) -> httpx.Response:
        return self.request("POST", url, **kw)

    def get_json(self, url: str, **kw):
        r = self.get(url, **kw)
        r.raise_for_status()
        return r.json()


def _retry_after(resp: httpx.Response) -> float | None:
    """Retry-After in seconds (numeric form only), clamped to [1, BACKOFF_429_MAX]."""
    v = (resp.headers.get("Retry-After") or "").strip()
    try:
        secs = float(v)
    except ValueError:
        return None
    return min(BACKOFF_429_MAX, max(1.0, secs)) if secs >= 0 else None
