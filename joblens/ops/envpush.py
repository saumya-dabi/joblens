"""Push the EC2 env file from the Oracle VM (Plan B, B6).

Usage: python -m joblens.ops.envpush [--dry-run] [--host H] [--key PATH]   (defaults: ubuntu@<EIP>, ~/.ssh/joblens_ec2)

The Oracle VM keeps every secret in ~/.hermes/.env (JOBLENS_SECRETS_FILE). The EC2 host gets only what the app needs,
in /srv/joblens/shared/.env (joblens:joblens, 0600), pushed over ssh by joblens-envpush.timer every 2 minutes:

- Allow-list: the production DEFAULTS of envsync (always the code values; the secrets file is Hermes' general env),
  the keys envsync copies to the Oracle .env (envsync.COPY) and JOBLENS_SECRET_KEY, JOBLENS_ORIGIN_KEY,
  SUPABASE_DB_URL, SUPABASE_SYNC_PASSWORD, plus USAJOBS_API_KEY, USAJOBS_EMAIL and OMNIROUTE_BASE_URL (the app reads
  them from the environment, and the joblens user on EC2 has no ~/.hermes/.env to fall back on) and
  JOBLENS_HOSTING_REGION (the privacy copy), JOBLENS_SUPA_RESTORE (the restore switch) and JOBLENS_ALERTS_INBOX
  (the alerts inbox switch). Each is pushed only when the secrets file sets it. The never-list wins over all of it:
  SUPABASE_DB_PASSWORD (admin), VERCEL_TOKEN, JOBLENS_VERCEL_PATH_SECRET, GITHUB_TOKEN, TELEGRAM_*, AWS_*. The EC2
  file is fully managed: a key removed from the secrets file is gone from EC2 after the next push.
- JOBLENS_SECRET_KEY must be the key Oracle already uses: from the secrets file, else from the Oracle project .env.
  Both set and different, or neither set, refuses (EC2 never gets a generated key: Gmail grants would be lost).
- Every remote file step runs as joblens (`sudo -n -u joblens`), the owner of /srv/joblens: root never acts on a path
  in a directory the app user controls (a swapped-in symlink would turn a root chown into an escalation). The sha256
  of the rendered file is compared with the remote file's (a missing file counts as changed). On change the expected
  sha256 and the content go over ssh stdin (never argv) into a mktemp file next to the target (umask 077): byte count
  and sha256 checked, chmod 0600, `mv -f -T` over the target (atomic; joblens owns what it writes and the setgid
  directory gives the group, so no chown), sha256 verified again. Root only runs `systemctl try-restart` for
  joblens-api and joblens-supa, one at a time. Exit 5 (unit not installed yet) is "skipped"; any other failure is
  reported, the push still counts.
- Every run prints one JSON line (journald) and appends it to logs/envpush.jsonl: key names, sha256 prefixes and
  statuses, never a value. Exit code 1 when the push failed.

Stdlib only.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shlex
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

from joblens import ops
from joblens.ops import PROJECT_ROOT, emit, envsync
from joblens.ops.envexec import parse_env, parse_env_text

LOG = "envpush"
LOG_MAX_BYTES = 10 * 1024 * 1024
REMOTE_ENV = "/srv/joblens/shared/.env"
# Owns /srv/joblens (deploy/aws/bootstrap.sh): every remote file step runs as this user, never as root.
REMOTE_USER = "joblens"
UNITS = ("joblens-api", "joblens-supa")
NOT_INSTALLED_RC = 5  # `systemctl try-restart` on a unit that does not exist (verified on the EC2 host)
SECRET_KEY = "JOBLENS_SECRET_KEY"
EC2_KEYS = (
    SECRET_KEY,
    "JOBLENS_ORIGIN_KEY",
    "SUPABASE_DB_URL",
    "SUPABASE_SYNC_PASSWORD",
    # Read from the environment only (the usajobs connector, the LLM client's OmniRoute endpoint); not in COPY.
    "USAJOBS_API_KEY",
    "USAJOBS_EMAIL",
    "OMNIROUTE_BASE_URL",
    # B11: the privacy copy's hosting statement (aws-mumbai on EC2); Oracle keeps the code default.
    "JOBLENS_HOSTING_REGION",
    # Restore-on-sign-in switch for joblens-api (docs/supabase.md section 8; default off). Pushed only when the secrets
    # file sets it, so runbook step 7 is `JOBLENS_SUPA_RESTORE=1` in ~/.hermes/.env + `joblens.ops.envpush`.
    "JOBLENS_SUPA_RESTORE",
    # Alerts inbox switch for joblens-api and joblens-alertsinbox (docs/user-sync.md section 4; default off). Pushed only
    # when the secrets file sets it: going live is `JOBLENS_ALERTS_INBOX=1` in ~/.hermes/.env + `joblens.ops.envpush`.
    # JOBLENS_ALERTS_DOMAIN / JOBLENS_INBOUND_BUCKET are not pushed: their code defaults are the production values.
    "JOBLENS_ALERTS_INBOX",
)
NEVER = frozenset({"SUPABASE_DB_PASSWORD", "VERCEL_TOKEN", "JOBLENS_VERCEL_PATH_SECRET", "GITHUB_TOKEN"})
NEVER_PREFIXES = ("TELEGRAM_", "AWS_")
HEADER = (
    "# JobLens EC2 env, pushed from the Oracle VM by joblens.ops.envpush (allow-list). Edits are overwritten."
)
SSH_OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=10")
SSH_TIMEOUT_S = 120  # a try-restart waits for the unit to stop and start again
RESOURCES = PROJECT_ROOT / "deploy" / "aws" / "resources.conf"
DEFAULT_KEY = Path("~/.ssh/joblens_ec2")

Runner = Callable[..., subprocess.CompletedProcess]


class SecretMismatch(RuntimeError):
    """JOBLENS_SECRET_KEY differs between the secrets file and the Oracle project .env."""


class RemoteError(RuntimeError):
    """A remote step failed; the message holds an exit code or an exception name and ssh's stderr, never a value."""

    def __init__(self, step: str, error: str):
        super().__init__(error)
        self.step = step


def forbidden(key: str) -> bool:
    return key in NEVER or key.startswith(NEVER_PREFIXES)


def allowed_keys() -> list[str]:
    """Keys the EC2 env may hold, in file order. Read at call time: a key added to envsync.COPY later reaches EC2
    too, a never-list key never does."""
    return [k for k in dict.fromkeys([*envsync.DEFAULTS, *envsync.COPY, *EC2_KEYS]) if not forbidden(k)]


def render_remote_env(secrets: Mapping[str, str], defaults: Mapping[str, str]) -> str:
    """The EC2 .env text: allow-listed keys only, a default always beats the secrets file, fixed key order.

    Raises envsync.MissingSecret without a JOBLENS_SECRET_KEY of 32+ characters, and ValueError when a value would not
    read back unchanged through joblens.ops.envexec (a single quote, a line break). Messages name keys only.
    """
    values: dict[str, str] = {}
    for key in allowed_keys():
        value = defaults.get(key) or secrets.get(key)
        if value:
            values[key] = value
    if len(values.get(SECRET_KEY, "")) < envsync.SECRET_KEY_MIN_LEN:
        raise envsync.MissingSecret(
            f"{SECRET_KEY} is missing or shorter than {envsync.SECRET_KEY_MIN_LEN} characters; "
            "EC2 never gets a generated one"
        )
    text = envsync.render(values, header=HEADER)
    parsed = parse_env_text(text)
    if parsed != values:
        # Name allow-listed keys only: a key found only in `parsed` was cut out of a value.
        changed = [k for k, v in values.items() if parsed.get(k) != v]
        raise ValueError(
            f"cannot write {', '.join(changed) or 'the env'} to the EC2 .env unchanged "
            "(single quote or line break in the value); fix it in the secrets file"
        )
    return text


def load_secrets(secrets_file: Path, project_env: Path) -> dict[str, str]:
    """The secrets file, plus JOBLENS_SECRET_KEY from the Oracle project .env when the secrets file has none.

    Raises FileNotFoundError without a secrets file (an empty push would drop every OAuth key on EC2) and
    SecretMismatch when both files set different keys. Nothing else is read from the project .env.
    """
    if not secrets_file.is_file():
        raise FileNotFoundError(f"secrets file {secrets_file} not found")
    values = parse_env(secrets_file)
    own, project = values.get(SECRET_KEY, ""), parse_env(project_env).get(SECRET_KEY, "")
    if own and project and own != project:
        raise SecretMismatch(
            f"{SECRET_KEY} differs between {secrets_file} and {project_env}; refusing to push"
        )
    if project and not own:
        values[SECRET_KEY] = project
    return values


def secrets_path() -> Path:
    return Path(os.environ.get("JOBLENS_SECRETS_FILE") or Path.home() / ".hermes" / ".env")


def default_host() -> str | None:
    eip = parse_env(RESOURCES).get("EIP")
    return f"ubuntu@{eip}" if eip else None


# --- ssh ----------------------------------------------------------------------------------------------------------


def _run_ssh(argv: list[str], stdin: bytes | None = None) -> subprocess.CompletedProcess:
    """Run ssh. Without content its stdin is /dev/null, never the terminal or the unit's stdin."""
    if stdin is None:
        return subprocess.run(
            argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=SSH_TIMEOUT_S, check=False
        )
    return subprocess.run(argv, input=stdin, capture_output=True, timeout=SSH_TIMEOUT_S, check=False)


def _ssh_argv(host: str, key_path: Path, command: str) -> list[str]:
    return ["ssh", "-i", str(key_path), *SSH_OPTIONS, "--", host, command]


def _as_joblens(script: str) -> str:
    """Run a POSIX sh script (dash on Ubuntu) as joblens. /srv/joblens/shared is joblens's own setgid directory
    (2770): a root step in there would follow whatever path the app user put there."""
    return f"sudo -n -u {REMOTE_USER} sh -c " + shlex.quote(script)


def _hash_command() -> str:
    dst = shlex.quote(REMOTE_ENV)
    return _as_joblens(f"if [ -f {dst} ]; then sha256sum {dst}; else echo missing; fi")


def _write_command(size: int) -> str:
    """Stdin is the content's sha256 on one line, then the content: into a mktemp file in the target's directory,
    byte count and sha256 checked, chmod 0600, renamed over the target. Runs as joblens.

    A short or corrupted transfer or any failed step leaves the old file in place (the trap removes the temp file).
    """
    dst = shlex.quote(REMOTE_ENV)
    return _as_joblens(
        "set -eu\n"
        "umask 077\n"
        "IFS= read -r want\n"
        f"tmp=$(mktemp {dst}.tmp.XXXXXX)\n"
        "trap 'rm -f \"$tmp\"' EXIT\n"
        'cat > "$tmp"\n'
        f'[ "$(stat -c %s "$tmp")" -eq {size} ] || {{ echo "envpush: short write" >&2; exit 3; }}\n'
        'got=$(sha256sum < "$tmp")\n'
        '[ "${got%% *}" = "$want" ] || { echo "envpush: sha256 mismatch" >&2; exit 4; }\n'
        'chmod 0600 "$tmp"\n'
        f'mv -f -T "$tmp" {dst}\n'
    )


def _restart_command(unit: str) -> str:
    return f"sudo -n systemctl try-restart {shlex.quote(unit)}"


def _stderr(proc: subprocess.CompletedProcess) -> str:
    err = proc.stderr or b""
    text = err.decode("utf-8", "replace") if isinstance(err, bytes) else str(err)
    return f"exit {proc.returncode}: {text.strip()[-200:]}" if text.strip() else f"exit {proc.returncode}"


def _remote(
    run: Runner, host: str, key_path: Path, step: str, command: str, stdin: bytes | None = None
) -> subprocess.CompletedProcess:
    try:
        return run(_ssh_argv(host, key_path, command), stdin)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RemoteError(step, type(exc).__name__) from exc


def _remote_sha(run: Runner, host: str, key_path: Path, step: str) -> str:
    """The remote file's sha256, or "missing"."""
    proc = _remote(run, host, key_path, step, _hash_command())
    if proc.returncode != 0:
        raise RemoteError(step, _stderr(proc))
    out = (proc.stdout or b"").decode("utf-8", "replace").split()
    if out[:1] == ["missing"]:
        return "missing"
    if out and re.fullmatch(r"[0-9a-f]{64}", out[0]):
        return out[0]
    raise RemoteError(step, "unexpected sha256sum output")


def _restart(run: Runner, host: str, key_path: Path, unit: str) -> dict:
    try:
        proc = _remote(run, host, key_path, "restart", _restart_command(unit))
    except RemoteError as exc:
        return {"status": "failed", "error": str(exc)}
    if proc.returncode == 0:
        return {"status": "ok", "rc": 0}
    if proc.returncode == NOT_INSTALLED_RC:
        return {"status": "skipped", "rc": NOT_INSTALLED_RC}
    return {"status": "failed", "rc": proc.returncode, "error": _stderr(proc)}


# --- push ---------------------------------------------------------------------------------------------------------


def push(
    host: str,
    key_path: Path,
    dry_run: bool = False,
    *,
    secrets_file: Path | None = None,
    project_env: Path | None = None,
    runner: Runner | None = None,
) -> dict:
    """Render the EC2 env and push it when its sha256 differs from the remote file's; returns the logged record.

    Events: "would_push" (dry run: render only, no ssh), "in_sync", "pushed" (with per-unit restart statuses),
    "error" (with the failed step). Key names, sha256 prefixes and statuses only.
    """
    ops.rotate(ops.LOG_DIR / f"{LOG}.jsonl", LOG_MAX_BYTES)
    secrets_file = secrets_file or secrets_path()
    project_env = project_env or envsync.ENV_PATH
    try:
        secrets = load_secrets(secrets_file, project_env)
    except (OSError, SecretMismatch) as exc:
        return emit(LOG, "error", host=host, step="secrets", error=str(exc))
    try:
        text = render_remote_env(secrets, envsync.DEFAULTS)
    except (envsync.MissingSecret, ValueError) as exc:
        return emit(LOG, "error", host=host, step="render", error=str(exc))
    data = text.encode("utf-8")
    digest = hashlib.sha256(data).hexdigest()
    base = {"host": host, "sha256": digest[:12], "keys": sorted(parse_env_text(text))}
    if dry_run:
        return emit(LOG, "would_push", **base)

    run = runner or _run_ssh
    try:
        previous = _remote_sha(run, host, key_path, "hash")
        if previous == digest:
            return emit(LOG, "in_sync", changed=False, **base)
        # The expected sha256 rides on stdin ahead of the content: argv and the remote sudo log carry no digest.
        proc = _remote(run, host, key_path, "write", _write_command(len(data)), f"{digest}\n".encode() + data)
        if proc.returncode != 0:
            raise RemoteError("write", _stderr(proc))
        if _remote_sha(run, host, key_path, "verify") != digest:
            raise RemoteError("verify", "the remote sha256 differs after the write")
    except RemoteError as exc:
        return emit(LOG, "error", step=exc.step, error=str(exc), **base)
    restart = {unit: _restart(run, host, key_path, unit) for unit in UNITS}
    return emit(LOG, "pushed", changed=True, previous=previous[:12], restart=restart, **base)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Push the allow-listed EC2 env from the secrets file over ssh.")
    ap.add_argument("--dry-run", action="store_true", help="render and log key names only; no ssh")
    ap.add_argument("--host", help="ssh destination (default: ubuntu@ + EIP from deploy/aws/resources.conf)")
    ap.add_argument("--key", type=Path, help="ssh private key (default: ~/.ssh/joblens_ec2)")
    ap.add_argument(
        "--secrets", type=Path, help="secrets file (default: $JOBLENS_SECRETS_FILE or ~/.hermes/.env)"
    )
    ap.add_argument("--project-env", type=Path, help="Oracle project .env, read for JOBLENS_SECRET_KEY only")
    args = ap.parse_args(argv)
    host = args.host or default_host()
    if not host:
        emit(LOG, "error", step="config", error=f"no --host and no EIP in {RESOURCES}")
        return 1
    res = push(
        host,
        (args.key or DEFAULT_KEY).expanduser(),
        dry_run=args.dry_run,
        secrets_file=args.secrets,
        project_env=args.project_env,
    )
    return 1 if res["event"] == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
