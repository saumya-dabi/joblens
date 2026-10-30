"""Safe fetching for "paste a job URL" (P6): SSRF guard, redirects, size/time caps and per-host spacing.

Rules (docs/user-sync.md):
- http/https only, default ports (80/443) or 8080/8443; no credentials in the URL.
- The host is resolved and EVERY address must be public (ipaddress `is_global`, not multicast): loopback, private
  (10/8, 172.16/12, 192.168/16), link-local (169.254/16, incl. the 169.254.169.254 metadata service), CGNAT,
  unique-local IPv6, IPv4-mapped private IPv6 and reserved ranges are refused as `blocked_host`. Names such as
  `localhost` or `*.internal` are refused without a lookup.
- Redirects are followed by hand (max 5) and every hop is checked again.
- The real connection is pinned too: a guarded httpcore network backend resolves, re-checks and connects to the
  checked address, so a DNS answer that changes between the check and the connect (rebinding) cannot reach an
  internal address. TLS still verifies the certificate against the hostname.
- 10 s for one fetch (all hops, body included), 3 MB body cap, no proxies from the environment, the ingest
  client's User-Agent (joblens.ingest.http.BOT_UA).
- Per-host spacing: requests to one host start at least 2 s apart across all users of this process; a request that
  would wait more than a few seconds fails fast (`fetch_failed`, "busy") instead of queueing.
"""

from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx

from joblens.ingest.http import BOT_UA

TIMEOUT_S = 10.0
MAX_BYTES = 3 * 1024 * 1024
MAX_REDIRECTS = 5
HOST_GAP_S = 2.0
MAX_WAIT_S = 4.0
ALLOWED_PORTS = (None, 80, 443, 8080, 8443)
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".lan", ".intranet", ".corp")

Resolver = Callable[[str, int], list[str]]


class PasteError(Exception):
    """A paste failure with a contract error code: unsupported_url | blocked_host | fetch_failed | no_job_found."""

    def __init__(self, code: str, detail: str):
        super().__init__(f"{code}: {detail}")
        self.code = code
        self.detail = detail


def system_resolver(host: str, port: int) -> list[str]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return sorted({str(i[4][0]) for i in infos})


def ip_allowed(ip: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip.split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        mapped = addr.ipv4_mapped or addr.sixtofour
        if mapped is not None:
            addr = mapped
        elif addr.teredo:
            return False
    return bool(addr.is_global) and not addr.is_multicast and not addr.is_reserved and not addr.is_unspecified


def check_url(url: str) -> tuple[str, int]:
    """(host, port) of an acceptable URL, else PasteError(unsupported_url | blocked_host). No network."""
    try:
        p = urlsplit(url.strip())
        port = p.port
    except ValueError as exc:
        raise PasteError("unsupported_url", "That is not a valid URL.") from exc
    if p.scheme not in ("http", "https"):
        raise PasteError("unsupported_url", "Only http and https links can be fetched.")
    host = (p.hostname or "").rstrip(".").lower()
    if not host:
        raise PasteError("unsupported_url", "The link has no host.")
    if p.username or p.password:
        raise PasteError("unsupported_url", "Links with credentials are not fetched.")
    if port not in ALLOWED_PORTS:
        raise PasteError("blocked_host", "Only the standard web ports are fetched.")
    if host == "localhost" or host.endswith(_BLOCKED_SUFFIXES) or "." not in host and ":" not in host:
        raise PasteError("blocked_host", "That host is not on the public internet.")
    try:
        ipaddress.ip_address(host)
        literal = True
    except ValueError:
        literal = False
    if literal and not ip_allowed(host):
        raise PasteError("blocked_host", "That address is not on the public internet.")
    return host, port or (443 if p.scheme == "https" else 80)


def resolve_public(host: str, port: int, resolver: Resolver) -> list[str]:
    try:
        ipaddress.ip_address(host)
        ips = [host]
    except ValueError:
        try:
            ips = resolver(host, port)
        except (OSError, UnicodeError) as exc:
            raise PasteError("fetch_failed", "The host name could not be resolved.") from exc
    if not ips:
        raise PasteError("fetch_failed", "The host name could not be resolved.")
    if not all(ip_allowed(ip) for ip in ips):
        raise PasteError("blocked_host", "That host resolves to a private or reserved address.")
    return ips


class _GuardedBackend(httpcore.NetworkBackend):
    """Resolves, re-checks and connects to the checked IP (DNS-rebinding safe); TLS SNI keeps the hostname."""

    def __init__(self, resolver: Resolver):
        self._inner = httpcore.SyncBackend()
        self._resolver = resolver

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        ips = resolve_public(host, port, self._resolver)
        return self._inner.connect_tcp(ips[0], port, timeout, local_address, socket_options)

    def connect_unix_socket(self, path, timeout=None, socket_options=None):  # pragma: no cover
        raise httpcore.ConnectError("unix sockets are not allowed")

    def sleep(self, seconds: float) -> None:  # pragma: no cover
        time.sleep(seconds)


def guarded_transport(resolver: Resolver = system_resolver) -> httpx.HTTPTransport:
    t = httpx.HTTPTransport(retries=0, trust_env=False)
    old = t._pool
    t._pool = httpcore.ConnectionPool(
        ssl_context=old._ssl_context,
        max_connections=20,
        max_keepalive_connections=5,
        keepalive_expiry=5.0,
        http1=True,
        http2=False,
        retries=0,
        network_backend=_GuardedBackend(resolver),
    )
    old.close()
    return t


class Spacer:
    """Process-wide start slots per host (>= gap seconds apart)."""

    def __init__(self, gap: float = HOST_GAP_S, clock: Callable[[], float] = time.monotonic):
        self.gap = gap
        self.clock = clock
        self._next: dict[str, float] = {}
        self._lock = threading.Lock()

    def reserve(self, host: str, max_wait: float) -> float:
        with self._lock:
            now = self.clock()
            start = max(now, self._next.get(host, 0.0))
            wait = start - now
            if wait > max_wait:
                raise PasteError(
                    "fetch_failed", f"{host} was fetched moments ago; try again in a few seconds."
                )
            self._next[host] = start + self.gap
            if len(self._next) > 5000:  # forget old hosts
                self._next = {h: t for h, t in self._next.items() if t > now}
            return wait


SPACER = Spacer()


@dataclass
class Fetched:
    url: str  # final URL after redirects
    status: int
    headers: httpx.Headers
    content: bytes

    @property
    def content_type(self) -> str:
        return self.headers.get("content-type", "").split(";", 1)[0].strip().lower()

    def text(self) -> str:
        enc = None
        ct = self.headers.get("content-type", "")
        if "charset=" in ct:
            enc = ct.split("charset=", 1)[1].split(";", 1)[0].strip().strip("\"'")
        try:
            return self.content.decode(enc or "utf-8", errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    def json(self):
        import json

        return json.loads(self.content)


class SafeFetcher:
    def __init__(
        self,
        transport: httpx.BaseTransport | None = None,
        resolver: Resolver = system_resolver,
        spacer: Spacer | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
        timeout: float = TIMEOUT_S,
        max_bytes: int = MAX_BYTES,
        max_redirects: int = MAX_REDIRECTS,
        max_wait: float = MAX_WAIT_S,
    ):
        self.resolver = resolver
        self.spacer = spacer or SPACER
        self.sleep = sleep
        self.clock = clock
        self.timeout = timeout
        self.max_bytes = max_bytes
        self.max_redirects = max_redirects
        self.max_wait = max_wait
        self.requests = 0
        self._client = httpx.Client(
            transport=transport or guarded_transport(resolver),
            follow_redirects=False,
            trust_env=False,
            timeout=httpx.Timeout(timeout, connect=5.0),
            headers={"User-Agent": BOT_UA, "Accept-Language": "en"},
        )

    def close(self) -> None:
        self._client.close()

    def get(
        self,
        url: str,
        accept: str = "text/html,application/xhtml+xml,*/*;q=0.8",
        deadline: float | None = None,
    ):
        end = self.clock() + self.timeout
        if deadline is not None:
            end = min(end, deadline)
        current = url
        for _hop in range(self.max_redirects + 1):
            host, port = check_url(current)
            resolve_public(host, port, self.resolver)
            wait = self.spacer.reserve(host, self.max_wait)
            if wait > 0:
                self.sleep(wait)
            if self.clock() >= end:
                raise PasteError("fetch_failed", "The page took too long to answer.")
            resp = self._send(current, accept, end)
            if resp.status in (301, 302, 303, 307, 308) and resp.headers.get("location"):
                current = urljoin(current, resp.headers["location"].strip())
                continue
            return resp
        raise PasteError("fetch_failed", f"More than {self.max_redirects} redirects.")

    def _send(self, url: str, accept: str, end: float) -> Fetched:
        self.requests += 1
        try:
            req = self._client.build_request("GET", url, headers={"Accept": accept})
            resp = self._client.send(req, stream=True)
        except PasteError:
            raise
        except httpx.TimeoutException as exc:
            raise PasteError("fetch_failed", "The page took too long to answer.") from exc
        except httpx.HTTPError as exc:
            cause = exc.__context__ or exc.__cause__
            if isinstance(cause, PasteError):  # raised by the guarded backend at connect time
                raise cause from exc
            raise PasteError("fetch_failed", "The page could not be fetched.") from exc
        try:
            declared = resp.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > self.max_bytes:
                raise PasteError("fetch_failed", "The page is larger than 3 MB.")
            chunks, size = [], 0
            if resp.is_stream_consumed:  # in-memory transports (tests)
                chunks, size = [resp.content], len(resp.content)
            else:
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > self.max_bytes:
                        raise PasteError("fetch_failed", "The page is larger than 3 MB.")
                    if self.clock() > end:
                        raise PasteError("fetch_failed", "The page took too long to answer.")
                    chunks.append(chunk)
            if size > self.max_bytes:
                raise PasteError("fetch_failed", "The page is larger than 3 MB.")
        except httpx.HTTPError as exc:
            raise PasteError("fetch_failed", "The page could not be read.") from exc
        finally:
            resp.close()
        return Fetched(url=url, status=resp.status_code, headers=resp.headers, content=b"".join(chunks))
