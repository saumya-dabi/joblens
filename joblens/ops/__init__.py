"""P7 operations helpers run by systemd timers: proxy-sync (Vercel -> current tunnel) and the uptime check.

Each run prints one JSON line per event to stdout (journald) and appends it to logs/<name>.jsonl (logrotate).
Small state files live in .cache/ops/ (gitignored).
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent  # no joblens.config import: stdlib only

LOG_DIR = Path(os.environ.get("JOBLENS_OPS_LOG_DIR", PROJECT_ROOT / "logs"))
STATE_DIR = Path(os.environ.get("JOBLENS_OPS_STATE_DIR", PROJECT_ROOT / ".cache" / "ops"))
PUBLIC_URL = os.environ.get("PUBLIC_BASE_URL", "https://getjoblens.vercel.app").rstrip("/")
LOCAL_URL = f"http://127.0.0.1:{os.environ.get('JOBLENS_PORT', '8710')}"


def now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def emit(log_name: str, event: str, **fields) -> dict:
    rec = {"ts": now_iso(), "event": event, **fields}
    line = json.dumps(rec, separators=(",", ":"))
    print(line, flush=True)
    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(LOG_DIR / f"{log_name}.jsonl", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass  # journald still has the line
    return rec


def rotate(path: Path, max_bytes: int = 10 * 1024 * 1024, keep: int = 3) -> bool:
    """copytruncate-style rotation: path -> path.1 (.1 -> .2 ... up to `keep`), then truncate path in place.

    Used instead of logrotate: logrotate runs as logrotate_t, which SELinux (enforcing) does not allow to write
    user_home_t files under /home. The writer (cloudflared) appends with O_APPEND, so truncating in place is safe;
    lines written between the copy and the truncate can be lost, like with logrotate's copytruncate.
    """
    try:
        if path.stat().st_size < max_bytes:
            return False
    except OSError:
        return False
    for i in range(keep - 1, 0, -1):
        older = path.with_name(f"{path.name}.{i}")
        if older.exists():
            os.replace(older, path.with_name(f"{path.name}.{i + 1}"))
    with open(path, "rb") as src, open(path.with_name(path.name + ".1"), "wb") as dst:
        while chunk := src.read(1024 * 1024):
            dst.write(chunk)
    os.truncate(path, 0)
    return True


def rotate_logs(max_bytes: int = 10 * 1024 * 1024, keep: int = 3) -> list[str]:
    """Rotate logs/tunnel.log and the ops JSON-line logs when they exceed max_bytes."""
    names = ["tunnel.log", "proxy-sync.jsonl", "uptime.jsonl"]
    return [n for n in names if rotate(LOG_DIR / n, max_bytes, keep)]


def load_state(name: str) -> dict:
    try:
        return json.loads((STATE_DIR / f"{name}.json").read_text())
    except (OSError, ValueError):
        return {}


def save_state(name: str, state: dict) -> None:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=STATE_DIR, prefix=f".{name}.")
    try:
        with os.fdopen(fd, "w") as fh:
            json.dump(state, fh, indent=1)
        os.replace(tmp, STATE_DIR / f"{name}.json")
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
