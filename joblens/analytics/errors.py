"""`$exception` events from the tracebacks the app already logs (spec 2026-11-05 section 6.1, PostHog Error Tracking).

`init` attaches one `ExceptionHandler` to the root logger and `shutdown` detaches it. The handler acts only on ERROR
records that carry `exc_info`. Content rule: an event carries the exception type and its stack frames (module,
function, line, in-app flag) and nothing else from the code: no source-context lines, no variables. The message is
dropped for types that echo their input (JSON, Unicode, pydantic, httpx errors) and otherwise redacted: emails, URLs,
quoted strings and digit runs of 4+ are removed and the rest cut to 160 characters. Rate-limited to 30 events a minute.
"""

from __future__ import annotations

import contextlib
import json
import logging
import re
import threading
import time
from collections import deque
from collections.abc import Callable

RATE_LIMIT = 30
RATE_WINDOW_S = 60.0
MAX_MESSAGE_CHARS = 160
IGNORED_LOGGERS = ("posthog", "urllib3", "joblens.analytics")
FRAME_DROP_KEYS = ("pre_context", "context_line", "post_context", "vars", "code_variables")

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_URL = re.compile(r"(?:[a-z][a-z0-9+.-]*://|www\.)\S+", re.IGNORECASE)
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"|`[^`]*`")
_DIGITS = re.compile(r"\d{4,}")
_SPACES = re.compile(r"\s+")
_FIT = re.compile(r"^/fit/[^/]+")
_ID_SEGMENT = re.compile(r"^\d+$")


def _silent_types() -> tuple[type[BaseException], ...]:
    """Exception types whose message can carry user content (the input they failed on, a URL)."""
    types: list[type[BaseException]] = [json.JSONDecodeError, UnicodeDecodeError]
    try:
        import httpx

        types.append(httpx.HTTPError)
    except ImportError:  # pragma: no cover
        pass
    try:
        import pydantic

        types.append(pydantic.ValidationError)
    except ImportError:  # pragma: no cover
        pass
    return tuple(types)


def redact_message(message: str) -> str:
    out = _EMAIL.sub("", message or "")
    out = _URL.sub("", out)
    out = _QUOTED.sub("", out)
    out = _DIGITS.sub("", out)
    return _SPACES.sub(" ", out).strip()[:MAX_MESSAGE_CHARS]


def normalise_path(path: str | None) -> str | None:
    """A request path as a route template: the query goes, `/fit/<token>` becomes `/fit/:rid`, an all-digit segment
    becomes `:id` (and any other digit run of 4+ is replaced too)."""
    if not path:
        return None
    path = str(path).split("?", 1)[0].split("#", 1)[0]
    path = _FIT.sub("/fit/:rid", path)
    segments = [":id" if _ID_SEGMENT.match(s) else _DIGITS.sub(":id", s) for s in path.split("/")]
    return "/".join(segments) or "/"


def _chain(exc: BaseException | None) -> list[BaseException]:
    """The exception, its causes/contexts and the members of any exception group (as PostHog walks them)."""
    seen: list[BaseException] = []
    todo = [exc]
    while todo and len(seen) < 50:
        cur = todo.pop()
        if cur is None or any(cur is s for s in seen):
            continue
        seen.append(cur)
        todo.append(cur.__cause__ or (None if cur.__suppress_context__ else cur.__context__))
        if isinstance(cur, BaseExceptionGroup):
            todo.extend(cur.exceptions)
    return seen


def exception_list(exc_info) -> list[dict]:
    """PostHog's `$exception_list` for `exc_info`, with source context and variables removed and messages redacted."""
    from posthog.exception_utils import exceptions_from_error_tuple

    entries = exceptions_from_error_tuple(exc_info)
    silent = _silent_types()
    silent_names = {type(e).__name__ for e in _chain(exc_info[1]) if isinstance(e, silent)}
    for entry in entries:
        entry["value"] = (
            "" if entry.get("type") in silent_names else redact_message(str(entry.get("value") or ""))
        )
        for frame in (entry.get("stacktrace") or {}).get("frames") or []:
            for key in FRAME_DROP_KEYS:
                frame.pop(key, None)
    return entries


class ExceptionHandler(logging.Handler):
    """Root-logger handler: each ERROR record with a traceback becomes one scrubbed `$exception` event."""

    def __init__(self, *, clock: Callable[[], float] = time.monotonic) -> None:
        super().__init__(level=logging.ERROR)
        self.clock = clock
        self._sent: deque[float] = deque()
        self._rate_lock = threading.Lock()

    def _allow(self) -> bool:
        now = self.clock()
        with self._rate_lock:
            while self._sent and now - self._sent[0] >= RATE_WINDOW_S:
                self._sent.popleft()
            if len(self._sent) >= RATE_LIMIT:
                return False
            self._sent.append(now)
            return True

    def emit(self, record: logging.LogRecord) -> None:
        from joblens import analytics

        try:
            if not record.exc_info or record.exc_info[0] is None:
                return
            if record.name.startswith(IGNORED_LOGGERS) or not analytics.enabled():
                return
            exc = record.exc_info[1]
            if exc is not None and getattr(exc, "_joblens_reported", False):
                return  # the same exception logged again (e.g. the 500 handler, then the server re-raising it)
            if not self._allow():
                return
            if exc is not None:
                with contextlib.suppress(Exception):  # some exception types refuse new attributes
                    exc._joblens_reported = True  # type: ignore[attr-defined]
            props: dict = {
                "$exception_list": exception_list(record.exc_info),
                "$exception_level": "error",
                "logger": record.name,
            }
            path = normalise_path(getattr(record, "path", None))
            if path:
                props["path"] = path
            analytics.track("$exception", props=props)
        except Exception:  # noqa: BLE001 - reporting an error must never raise another one
            pass


def is_attached(root: logging.Logger | None = None) -> bool:
    return any(isinstance(h, ExceptionHandler) for h in (root or logging.getLogger()).handlers)


def attach() -> None:
    """Idempotent: add the handler to the root logger once."""
    root = logging.getLogger()
    if not is_attached(root):
        root.addHandler(ExceptionHandler())


def detach() -> None:
    root = logging.getLogger()
    for h in [h for h in root.handlers if isinstance(h, ExceptionHandler)]:
        root.removeHandler(h)


def reset() -> None:
    """Tests only: remove any attached handler."""
    detach()
