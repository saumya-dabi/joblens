"""The PostHog client and its `before_send` scrub. Events carry no user content (no resume, JD or note text, no email,
name, URL or fit-report token) and only opaque ids; `$identify` is never sent. The scrub is the last line of defence:
it drops denied keys and any value that looks like content, and every event for a forgotten id."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Mapping
from typing import Any

from joblens.config import Settings

DENY_KEYS = frozenset(
    {
        "email",
        "name",
        "display_name",
        "resume",
        "resume_text",
        "text",
        "jd",
        "jd_text",
        "note",
        "notes",
        "url",
        "source_url",
        "apply_url",
        "token",
        "rid",
        "report",
        "prompt",
        "output",
    }
)
# The SDK adds the server's own OS and Python version to every event; they would hide the browser's OS (from
# $raw_user_agent) and say nothing about the user.
SERVER_CONTEXT_KEYS = frozenset({"$os", "$os_version", "$os_distro", "$python_runtime", "$python_version"})
PERSON_KEYS = ("$set", "$set_once")
MAX_VALUE_CHARS = 120

# Forgotten ids -> monotonic time they were denied. Bounded (M5): 48 h covers the events still in flight and the
# deletion queue's first pass (joblens purge, hourly); after that PostHog deletes the person and its events.
DENIED_MAX = 100_000
DENIED_TTL_S = 48 * 3600

_denied: OrderedDict[str, float] = OrderedDict()
_lock = threading.Lock()
_clock = time.monotonic


def deny(distinct_id: str) -> None:
    with _lock:
        _denied[distinct_id] = _clock()
        _denied.move_to_end(distinct_id)
        while len(_denied) > DENIED_MAX:
            _denied.popitem(last=False)


def is_denied(distinct_id: str | None) -> bool:
    if distinct_id is None:
        return False
    with _lock:
        at = _denied.get(distinct_id)
        if at is None:
            return False
        if _clock() - at > DENIED_TTL_S:
            del _denied[distinct_id]
            return False
        return True


def reset() -> None:
    with _lock:
        _denied.clear()


def _content_like(value: str) -> bool:
    return "@" in value or "/fit/" in value or len(value) > MAX_VALUE_CHARS


def _clean_value(value: Any) -> tuple[bool, Any]:
    """(keep, value): strings that look like content go; lists and dicts are cleaned item by item."""
    if isinstance(value, str):
        return (not _content_like(value), value)
    if isinstance(value, list | tuple):
        kept = []
        for item in value:
            keep, cleaned = _clean_value(item)
            if keep:
                kept.append(cleaned)
        return (True, kept)
    if isinstance(value, Mapping):
        return (True, _clean_props(value, top=False))
    return (True, value)


def _clean_props(props: Mapping, *, top: bool) -> dict:
    out: dict = {}
    for key, value in props.items():
        k = str(key)
        if k.lower() in DENY_KEYS or (top and k in SERVER_CONTEXT_KEYS):
            continue
        if k.startswith("$"):
            # SDK and PostHog keys ($ip, $raw_user_agent, $session_id, ...) are set by our own code and kept as is;
            # person properties are cleaned like event properties.
            out[k] = (
                _clean_props(value, top=False) if k in PERSON_KEYS and isinstance(value, Mapping) else value
            )
            continue
        keep, cleaned = _clean_value(value)
        if keep:
            out[k] = cleaned
    return out


def scrub(msg: dict) -> dict | None:
    """The client's `before_send`: None drops the event (a forgotten id), else the message with its properties
    cleaned. Never raises on a malformed message (the SDK would drop the event anyway)."""
    if is_denied(msg.get("distinct_id")):
        return None
    msg["properties"] = _clean_props(msg.get("properties") or {}, top=True)
    return msg


def make_client(settings: Settings):
    """A real PostHog client (queued, non-blocking capture). Only `joblens.analytics.init` calls this."""
    from posthog import Posthog

    return Posthog(
        settings.posthog_token,
        host=settings.posthog_host,
        disable_geoip=False,
        before_send=scrub,
        max_queue_size=10000,
        timeout=5,
    )
