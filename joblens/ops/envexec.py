"""Load a dotenv file into the environment, then exec a command: `python -m joblens.ops.envexec .env -- cmd ...`.

Why not systemd EnvironmentFile=: with SELinux enforcing, PID 1 (init_t) may not read user_home_t files, so
EnvironmentFile=/home/opc/projects/joblens/.env fails with "Permission denied". The unit's own process (running
as opc) can read it. Variables already set in the environment (e.g. the unit's Environment=) win. The file is
parsed, never executed. Values are never printed.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path


def parse_env(path: Path) -> dict[str, str]:
    """KEY=VALUE lines; `export ` prefix, comments and matching quotes are handled. Nothing is executed."""
    if not path.exists():
        return {}
    return parse_env_text(path.read_text(encoding="utf-8", errors="replace"))


def parse_env_text(text: str) -> dict[str, str]:
    """parse_env for text already in memory (joblens.ops.envpush checks its rendered file reads back unchanged)."""
    out: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[len("export ") :].lstrip()
        key, _, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        if key.replace("_", "").isalnum():
            out[key] = value
    return out


def main(argv: list[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("usage: python -m joblens.ops.envexec ENV_FILE -- command [args...]", file=sys.stderr)
        return 2
    path, cmd = Path(argv[0]), argv[2:]
    if not path.exists():
        print(f"envexec: {path} not found (run scripts/sync_env.py)", file=sys.stderr)
        return 1
    for key, value in parse_env(path).items():
        os.environ.setdefault(key, value)
    os.execvp(cmd[0], cmd)
    return 127  # not reached


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
