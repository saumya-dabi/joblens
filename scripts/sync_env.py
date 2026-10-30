#!/usr/bin/env python3
"""Create or update the project .env that the systemd units load through joblens.ops.envexec (P7).

- Keeps every line already in .env (manual edits win, except for keys copied from the secrets file, which are
  refreshed so a rotated key reaches the service).
- Sets PUBLIC_BASE_URL and the production defaults when they are missing.
- Generates JOBLENS_SECRET_KEY once (never rotates it: that would make stored Gmail grants unreadable).
- Copies the API keys in joblens.ops.envsync.COPY from ~/.hermes/.env (JOBLENS_SECRETS_FILE) when present.
- Writes atomically with mode 0600 and prints key NAMES only, never values.

joblens-proxy-sync runs the same sync every 2 minutes when a managed key changed and restarts joblens-api, so
running this by hand is only needed for a first install or to add the defaults.

Usage: python3 scripts/sync_env.py [--env PATH] [--secrets PATH]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

# Stdlib-only modules; this script runs under any python3.
from joblens.ops.envexec import parse_env  # noqa: E402, F401 (re-exported for callers and tests)
from joblens.ops.envsync import COPY, DEFAULTS, SECRETS_PATH, render, sync  # noqa: E402, F401


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--env", type=Path, default=ROOT / ".env")
    ap.add_argument("--secrets", type=Path, default=SECRETS_PATH)
    args = ap.parse_args()

    res = sync(args.env, args.secrets)
    print(f"wrote {args.env} (0600): {res['keys']} keys")
    print("added:", ", ".join(res["added"]) or "-")
    print("refreshed:", ", ".join(res["refreshed"]) or "-")
    print("not in secrets file (optional):", ", ".join(res["missing"]) or "-")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
