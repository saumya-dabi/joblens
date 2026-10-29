"""Structured (JSON lines) logging, so journald keeps one parseable record per event.

The API logs to stdout (`setup_logging`). CLI commands log to stderr (`setup_cli_logging`), so their stdout stays
the command's own JSON output; journald records both streams. `log_context(source=..., target=...)` attaches fields
to every record logged inside it on the current thread (the ingest runner wraps each source and each target fetch),
so lines from shared code such as the HTTP client say which source and board they belong to.
"""

from __future__ import annotations

import contextvars
import json
import logging
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager

_RESERVED = set(vars(logging.makeLogRecord({})).keys()) | {"message", "asctime"}
_CTX: contextvars.ContextVar[dict] = contextvars.ContextVar("joblens_log_ctx", default={})  # noqa: B039


@contextmanager
def log_context(**fields) -> Iterator[None]:
    """Add fields to every record logged on this thread (or asyncio task) inside the block."""
    token = _CTX.set({**_CTX.get(), **{k: v for k, v in fields.items() if v is not None}})
    try:
        yield
    finally:
        _CTX.reset(token)


def current_context() -> dict:
    return dict(_CTX.get())


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(record.created))
            + f".{int(record.msecs):03d}Z",
            "level": record.levelname.lower(),
            "logger": record.name,
            "msg": record.getMessage(),
        }
        payload.update(getattr(record, "_ctx", None) or _CTX.get())
        for key, value in vars(record).items():
            if key not in _RESERVED and not key.startswith("_"):
                payload[key] = value
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


class TextFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        line = f"{record.levelname} {record.name} {record.getMessage()}"
        extra = {**_CTX.get()}
        extra.update({k: v for k, v in vars(record).items() if k not in _RESERVED and not k.startswith("_")})
        if extra:
            line += " " + " ".join(f"{k}={v}" for k, v in extra.items())
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def setup_logging(level: str = "INFO", json_lines: bool = True) -> None:
    root = logging.getLogger()
    root.handlers.clear()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter() if json_lines else TextFormatter())
    root.addHandler(handler)
    root.setLevel(level.upper())
    for noisy in ("uvicorn.access",):
        logging.getLogger(noisy).setLevel(logging.WARNING)


class _StderrHandler(logging.StreamHandler):
    """Writes to whatever sys.stderr is at emit time (test runners swap it between tests)."""

    def __init__(self):
        super().__init__()

    @property
    def stream(self):  # type: ignore[override]
        return sys.stderr

    @stream.setter
    def stream(self, _value) -> None:
        pass


def setup_cli_logging(level: str = "INFO", json_lines: bool = True) -> None:
    """Idempotent: add one stderr handler to the root logger (other handlers, e.g. a test's, stay)."""
    root = logging.getLogger()
    handler = next((h for h in root.handlers if isinstance(h, _StderrHandler)), None)
    if handler is None:
        handler = _StderrHandler()
        root.addHandler(handler)
    handler.setFormatter(JsonFormatter() if json_lines else TextFormatter())
    root.setLevel(level.upper())
    for noisy in ("httpx", "httpcore"):  # one INFO line per request: the client logs what matters itself
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)
