"""Shared helpers for feed connectors: API keys from the environment or ~/.hermes/.env, and env-tunable caps.

Values are never logged or printed. Keyed connectors call `get_keys(...)` and stay inert (no targets) when it
returns None.
"""

from __future__ import annotations

import os
from pathlib import Path

# Tests point this at a tmp file.
ENV_FILE: Path = Path.home() / ".hermes" / ".env"


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return out
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].strip()
        name, _, value = line.partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[name.strip()] = value
    return out


def get_key(name: str) -> str | None:
    """os.environ first, then ENV_FILE. Empty strings count as missing."""
    value = os.environ.get(name)
    if value:
        return value
    return _parse_env_file(ENV_FILE).get(name) or None


def get_keys(*names: str) -> dict[str, str] | None:
    """All named keys, or None if any is missing."""
    out = {}
    for n in names:
        v = get_key(n)
        if not v:
            return None
        out[n] = v
    return out


def env_int(name: str, default: int) -> int:
    """A positive int override from the environment (e.g. JOBLENS_FEED_MAX_PAGES for short live checks)."""
    try:
        v = int(os.environ.get(name, ""))
    except ValueError:
        return default
    return v if v > 0 else default


def feed_max_pages(default: int) -> int:
    """Page cap for paged feeds; JOBLENS_FEED_MAX_PAGES can only lower it."""
    return min(default, env_int("JOBLENS_FEED_MAX_PAGES", default))
