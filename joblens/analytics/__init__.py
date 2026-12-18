"""Server-side product analytics (PostHog, spec 2026-11-05 sections 5-8).

Handlers call `track(...)`; it never raises, never blocks (the SDK queues events for its own consumer thread) and does
nothing until the web app's lifespan has called `init` with a token. The CLI, timers, evals and scripts never call
`init`, so they never send. Ids are opaque (`identity`); `client.scrub` is the last line of defence against content.
"""

from __future__ import annotations

import contextvars
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from joblens.analytics import client as _client
from joblens.analytics import identity
from joblens.config import Settings, get_settings

log = logging.getLogger("joblens.analytics")

SERVER_ID = "joblens-server"
INTERNAL_IDS_MAX = 10_000
INTERNAL_IDS_TTL_S = 48 * 3600
LAST_SESSION_MAX = 50_000

_lock = threading.Lock()
_ph: Any = None  # the PostHog client (or a test recorder); None = analytics off
_owned = False  # True when `init` created `_ph` (the lifespan may shut it down); False for `use(...)`
_settings: Settings | None = None
_internal_ids: OrderedDict[str, float] = OrderedDict()  # ids seen on internal requests -> monotonic time
_last_session: OrderedDict[str, str] = (
    OrderedDict()
)  # distinct_id -> last $session_id (background events reuse it)
_bound: contextvars.ContextVar[str | None] = contextvars.ContextVar("joblens_analytics_id", default=None)


def release_for(path: Path) -> str:
    """The release name: the `<x>` of `/srv/joblens/releases/<x>/...`, else "dev"."""
    parts = Path(path).parts
    for i, part in enumerate(parts[:-1]):
        if part == "releases" and i >= 1 and parts[i - 1] == "joblens":
            return parts[i + 1]
    return "dev"


def _release() -> str:
    """`JOBLENS_RELEASE`, else the `RELEASE` file a deploy build writes next to the package (Vercel: the git commit,
    deploy/vercel/app/build.sh), else the release folder name, else "dev"."""
    import os

    import joblens

    given = (os.environ.get("JOBLENS_RELEASE") or "").strip()
    if given:
        return given[:40]
    stamp = Path(joblens.__file__).resolve().parent / "RELEASE"
    try:
        text = stamp.read_text(encoding="utf-8").strip()
        if text:
            return text[:40]
    except OSError:
        pass
    return release_for(Path(joblens.__file__))


RELEASE = _release()


def _cfg() -> Settings:
    return _settings or get_settings()


def _internal_ips() -> set[str]:
    return {ip.strip() for ip in (_cfg().internal_ips or "").split(",") if ip.strip()}


def internal_email(email: str | None) -> bool:
    """True for an address listed in JOBLENS_INTERNAL_EMAILS (the address itself is never sent)."""
    if not email:
        return False
    listed = {e.strip().lower() for e in (_cfg().internal_emails or "").split(",") if e.strip()}
    return email.strip().lower() in listed


def init(settings: Settings) -> None:
    """Called by the web app's lifespan after `migrate`. Creates the client only with a token and the switch on. An
    installed test client (`use`) is left alone."""
    global _ph, _owned, _settings
    _settings = settings
    identity.configure(settings)
    with _lock:
        installed = _ph is not None and not _owned
    if installed:
        _attach_errors()
        return
    with _lock:
        if not (settings.posthog_token and settings.analytics_enabled):
            _ph, _owned = None, False
            return
    try:
        made = _client.make_client(settings)
    except Exception:  # noqa: BLE001 - a broken SDK must never stop the app
        log.warning("analytics_init_failed", exc_info=True)
        return
    with _lock:
        _ph, _owned = made, True
    _attach_errors()
    log.info("analytics_on", extra={"release": RELEASE})


def _attach_errors() -> None:
    """Logged tracebacks become `$exception` events (B5). Idempotent; never raises."""
    try:
        from joblens.analytics import errors

        errors.attach()
    except Exception:  # noqa: BLE001
        log.debug("analytics_errors_attach_failed", exc_info=True)


def _detach_errors() -> None:
    try:
        from joblens.analytics import errors

        errors.detach()
    except Exception:  # noqa: BLE001
        log.debug("analytics_errors_detach_failed", exc_info=True)


def shutdown(timeout_s: float = 3.0) -> None:
    """Flush and stop the client `init` created, waiting at most `timeout_s` (the SDK's own shutdown has no bound, so
    it runs in a daemon thread). A test client installed with `use` is left in place."""
    global _ph, _owned
    _detach_errors()
    with _lock:
        if not _owned:
            return
        ph, _ph, _owned = _ph, None, False
    if ph is None:
        return

    def stop() -> None:
        try:
            ph.flush(timeout_s)
            ph.shutdown()
        except Exception:  # noqa: BLE001
            log.debug("analytics_shutdown_failed", exc_info=True)

    worker = threading.Thread(target=stop, name="joblens-analytics-shutdown", daemon=True)
    worker.start()
    worker.join(timeout_s)


def enabled() -> bool:
    return _ph is not None


def flush(timeout_s: float = 2.0) -> None:
    """Send the queued events now, waiting at most `timeout_s`. A serverless function (Vercel) freezes as soon as the
    response is done, so the SDK's consumer thread may never run again: events then arrive late, with the next request
    on the same instance, or never (2026-12-18: 18 of 20 probe pageviews in 5 minutes). The web app calls this after
    each response when `JOBLENS_ANALYTICS_FLUSH` is on. Never raises; a test client is left alone."""
    with _lock:
        ph = _ph if _owned else None
    if ph is None:
        return
    worker = threading.Thread(target=_flush_now, args=(ph,), name="joblens-analytics-flush", daemon=True)
    worker.start()
    worker.join(timeout_s)


def _flush_now(ph: Any) -> None:
    try:
        ph.flush()
    except Exception:  # noqa: BLE001
        log.debug("analytics_flush_failed", exc_info=True)


def lazy[T](fn: Callable[[], T], default: T | None = None) -> T | None:
    """Analytics-only work done outside `track` (id lookups, HMACs, demo checks, owner and status reads): `default`
    while analytics is off, so it never runs, and `default` when it raises, so it never breaks a handler (spec 3, 8).
    """
    if _ph is None:
        return default
    try:
        return fn()
    except Exception:  # noqa: BLE001 - analytics must never raise into a handler
        log.debug("analytics_lazy_failed", exc_info=True)
        return default


def use(client: Any) -> None:
    """Tests only: install a client (e.g. `testing.Recorder`), or None to turn analytics off and reset every piece of
    in-memory state (deny set, internal ids, sessions, daily keys)."""
    global _ph, _owned, _settings
    with _lock:
        _ph, _owned = client, False
        if client is None:
            _settings = None
            _internal_ids.clear()
            _last_session.clear()
    if client is None:
        _client.reset()
        identity.reset()


@contextmanager
def bind(distinct_id: str | None) -> Iterator[None]:
    """Background work: events tracked inside this block (same thread/context) belong to `distinct_id`."""
    token = _bound.set(distinct_id)
    try:
        yield
    finally:
        _bound.reset(token)


def forget(distinct_id: str) -> None:
    """Drop every later event for this id (Delete my data). PostHog-side deletion is queued separately (B4)."""
    _client.deny(distinct_id)
    with _lock:
        _internal_ids.pop(distinct_id, None)
        _last_session.pop(distinct_id, None)


def _mark_internal(distinct_id: str) -> None:
    now = time.monotonic()
    with _lock:
        _internal_ids[distinct_id] = now
        _internal_ids.move_to_end(distinct_id)
        while len(_internal_ids) > INTERNAL_IDS_MAX:
            _internal_ids.popitem(last=False)


def _seen_internal(distinct_id: str) -> bool:
    with _lock:
        at = _internal_ids.get(distinct_id)
        if at is None:
            return False
        if time.monotonic() - at > INTERNAL_IDS_TTL_S:
            del _internal_ids[distinct_id]
            return False
        return True


def _remember_session(distinct_id: str, session: str) -> None:
    with _lock:
        _last_session[distinct_id] = session
        _last_session.move_to_end(distinct_id)
        while len(_last_session) > LAST_SESSION_MAX:
            _last_session.popitem(last=False)


def _properties(event: str, request, distinct_id: str | None, props: Mapping | None) -> tuple[str, dict]:
    out: dict[str, Any] = {"app": "joblens", "release": RELEASE}
    if request is not None:
        from joblens.main import client_ip  # lazy: joblens.main imports this package

        did = distinct_id or identity.for_request(request)
        ip = client_ip(request)
        internal = ip in _internal_ips()
        if internal:
            _mark_internal(did)
        session = identity.session_id(request)
        _remember_session(did, session)
        out.update(
            {
                "$ip": ip,
                "$raw_user_agent": request.headers.get("user-agent", ""),
                "$session_id": session,
                "internal": internal or _seen_internal(did),
                "is_demo": bool(getattr(request.state, "analytics_is_demo", False)),
            }
        )
    else:
        did = distinct_id or _bound.get() or SERVER_ID
        out.update({"$geoip_disable": True, "internal": _seen_internal(did), "is_demo": False})
        with _lock:
            session = _last_session.get(did)
        if session:
            out["$session_id"] = session
    out["signed_in"] = did.startswith("u_")
    if not out["signed_in"]:
        out["$process_person_profile"] = False
    if props:
        out.update(props)
    return did, out


def track(
    event: str,
    *,
    request=None,
    distinct_id: str | None = None,
    props: Mapping | None = None,
    set_props: Mapping | None = None,
    set_once: Mapping | None = None,
) -> None:
    """Queue one event. Never raises and never blocks; a no-op while analytics is off. A request from a crawler or link
    preview (`web.notes.is_crawler`) sends nothing (spec 3: bots are never counted). Headless browsers still count:
    the live QA drives one."""
    ph = _ph
    if ph is None:
        return None
    try:
        if request is not None:
            from joblens.web.notes import is_crawler  # lazy: keeps this package free of web imports

            if is_crawler(request):
                return None
        did, properties = _properties(event, request, distinct_id, props)
        if _client.is_denied(did):
            return None
        if properties["signed_in"]:
            if set_props:
                properties["$set"] = dict(set_props)
            if set_once:
                properties["$set_once"] = dict(set_once)
        ph.capture(event, distinct_id=did, properties=properties)
    except Exception:  # noqa: BLE001 - analytics must never raise into a handler
        log.debug("analytics_track_failed", extra={"event": event}, exc_info=True)
    return None
