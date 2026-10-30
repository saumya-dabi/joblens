"""The one HTTP client every provider call goes through: 10 s timeouts, no redirects, a swappable transport.

Tests install an `httpx.MockTransport` with `set_transport()`; production uses httpx's default transport.
"""

from __future__ import annotations

import httpx

TIMEOUT_S = 10.0
USER_AGENT = "JobLens/0.1 (+https://getjoblens.vercel.app)"

_transport: httpx.BaseTransport | None = None


def set_transport(transport: httpx.BaseTransport | None) -> None:
    """Route provider calls through `transport` (tests); None restores the network."""
    global _transport
    _transport = transport


def client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(TIMEOUT_S),
        transport=_transport,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT},
    )
