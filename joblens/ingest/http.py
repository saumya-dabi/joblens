"""A polite HTTP client: per-host spacing, retries with backoff, daily caps and block detection."""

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


class SourceBlocked(Exception):
    """The source answered 429/999 (or a challenge). The caller must pause the source."""

    def __init__(self, host: str, status: int):
        super().__init__(f"{host} answered {status}")
        self.host = host
        self.status = status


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
    ):
        self.min_interval = min_interval
        self.host_intervals = host_intervals or {}
        self.host_caps = host_caps or {}
        self.retries = retries
        self.user_agent = user_agent
        self._sleep = sleep
        self._locks: dict[str, threading.Lock] = defaultdict(threading.Lock)
        self._last: dict[str, float] = {}
        self.requests: dict[str, int] = defaultdict(int)
        self._client = httpx.Client(
            timeout=timeout, follow_redirects=True, transport=transport, headers={"User-Agent": user_agent}
        )

    def close(self) -> None:
        self._client.close()

    def request(self, method: str, url: str, **kw) -> httpx.Response:
        host = urlparse(url).netloc
        attempt = 0
        while True:
            attempt += 1
            with self._locks[host]:
                cap = self.host_caps.get(host)
                if cap is not None and self.requests[host] >= cap:
                    raise CapReached(f"cap {cap} reached for {host}")
                gap = self.host_intervals.get(host, self.min_interval)
                wait = self._last.get(host, 0.0) + gap - time.monotonic()
                if wait > 0:
                    self._sleep(wait)
                self.requests[host] += 1
                try:
                    resp = self._client.request(method, url, **kw)
                except httpx.TransportError as exc:
                    resp = None
                    err: Exception | None = exc
                else:
                    err = None
                finally:
                    self._last[host] = time.monotonic()
            if resp is not None and resp.status_code in (429, 999):
                raise SourceBlocked(host, resp.status_code)
            retryable = resp is None or resp.status_code in (500, 502, 503, 504)
            if retryable and attempt <= self.retries:
                backoff = min(30.0, 2.0**attempt)
                log.warning(
                    "retry", extra={"host": host, "attempt": attempt, "backoff": backoff, "err": str(err)}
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
