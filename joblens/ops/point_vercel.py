"""`joblens ops point-vercel`: point https://getjoblens.vercel.app at an origin by hand (Plan B, B11 cutover).

A thin wrapper around joblens.ops.vercel.deploy_rewrite with three targets:

- `point-vercel <origin>`: any plain https URL (no query, fragment, credentials or whitespace).
- `point-vercel --cloudfront`: https://<CF_DOMAIN>/_o/<JOBLENS_VERCEL_PATH_SECRET>, built from deploy/aws/resources.conf
  and the secrets file (JOBLENS_SECRETS_FILE, default ~/.hermes/.env) so the secret never sits in argv or shell history.
- `point-vercel --oracle`: rollback to the Oracle VM's current quick tunnel (the newest URL in logs/tunnel.log, else
  the last one proxy-sync deployed). The tunnel must be registered and answer /healthz first. The deploy is recorded in
  proxy-sync's state file, so re-enabling joblens-proxy-sync.timer afterwards is a no-op, not a second deploy.

The CloudFront origin carries the gate's path secret: every line this prints or logs (logs/point-vercel.jsonl) goes
through `mask`, which turns `/_o/<secret>` into `/_o/***`, error messages from Vercel included.

Exit codes: 0 deployed (or would deploy with --dry-run), 1 deploy failed / no healthy tunnel, 2 refused input.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from joblens import ops
from joblens.ops import PROJECT_ROOT, emit, load_state, now_iso, save_state
from joblens.ops.health import check

LOG = "point-vercel"
RESOURCES = PROJECT_ROOT / "deploy" / "aws" / "resources.conf"
PATH_SECRET_KEY = "JOBLENS_VERCEL_PATH_SECRET"
PATH_SECRET_MIN_LEN = 24  # deploy/aws/cloudfront.py refuses shorter
_SAFE_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")
# `/_o/` (or JSON's `\/_o\/`) then everything up to a slash, whitespace, backslash, quote, `?`, `#` or `&`. The
# backslash matters: in json-escaped text the secret is followed by `\"` (review C1).
_MASK = re.compile(r"(\\?/_o\\?/)[^/\s\\\"'?#&]+")
# Path secrets of the current run, masked verbatim wherever they appear (belt and braces next to _MASK).
_KNOWN: set[str] = set()


class Refused(ValueError):
    """Input the command will not deploy; the message never holds the path secret."""


def mask(text: str) -> str:
    """Hide the CloudFront gate's path secret: `/_o/<secret>` -> `/_o/***`."""
    try:
        out = text if isinstance(text, str) else str(text)
    except Exception:  # noqa: BLE001 - a broken __str__ must not escape
        return "<unprintable>"
    for secret in sorted(_KNOWN, key=len, reverse=True):
        out = out.replace(secret, "***")
    return _MASK.sub(r"\1***", out)


def _remember_secret(origin: str | None) -> None:
    """Note the segment after `/_o/` of an origin so mask() also hides it verbatim."""
    if isinstance(origin, str) and "/_o/" in origin:
        seg = re.split(r"[/?#\s]", origin.split("/_o/", 1)[1], maxsplit=1)[0]
        if len(seg) >= 4:
            _KNOWN.add(seg)


def validate_origin(origin: str) -> str:
    """The origin without a trailing slash, or Refused. https only; a query, fragment, credentials or whitespace would
    end up inside the `<origin>/$1` rewrite destination."""
    if not isinstance(origin, str) or any(c.isspace() for c in origin):
        raise Refused("origin must be one https URL without whitespace")
    parts = urlsplit(origin)
    if parts.scheme != "https":
        raise Refused("origin must be an https:// URL")
    if not parts.hostname or parts.username or parts.password or "@" in parts.netloc:
        raise Refused("origin must be https://<host>[/path] (no credentials)")
    if parts.query or parts.fragment or "?" in origin or "#" in origin:
        raise Refused("origin must not carry a query or fragment")
    return origin.rstrip("/")


def _read_kv(path: Path) -> dict[str, str]:
    from joblens.ops.envexec import parse_env

    return parse_env(path)


def cloudfront_origin() -> str:
    """https://<CF_DOMAIN>/_o/<path secret>; Refused (naming keys, never the value) when either is missing/unsafe."""
    domain = _read_kv(RESOURCES).get("CF_DOMAIN", "").strip()
    if not domain or not re.fullmatch(r"[a-z0-9.-]+", domain):
        raise Refused(f"CF_DOMAIN missing or malformed in {RESOURCES}")
    secrets_file = Path(os.environ.get("JOBLENS_SECRETS_FILE") or Path.home() / ".hermes" / ".env")
    try:
        secret = _read_kv(secrets_file).get(PATH_SECRET_KEY, "").strip()
    except OSError:
        secret = ""
    if len(secret) < PATH_SECRET_MIN_LEN or not _SAFE_SEGMENT.fullmatch(secret):
        raise Refused(f"{PATH_SECRET_KEY} missing, shorter than {PATH_SECRET_MIN_LEN} or not URL-path safe "
                      f"in {secrets_file} (value not shown)")  # fmt: skip
    return f"https://{domain}/_o/{secret}"


def oracle_tunnel() -> tuple[str | None, str]:
    """(tunnel URL, source): the newest registered quick tunnel, else the last one proxy-sync deployed."""
    from joblens.ops import proxy_sync

    url, registered = proxy_sync.newest_tunnel(proxy_sync.TUNNEL_LOG)
    if url:
        return (url, "tunnel_log") if registered else (None, "unregistered")
    last = load_state(proxy_sync.LOG).get("deployed_url")
    if last and "trycloudflare.com" in last:
        return last, "proxy_sync_state"
    return None, "none"


def _record_oracle_deploy(url: str, dep: dict) -> None:
    """Write proxy-sync's state as if it had deployed `url`, so its timer (re-enabled after a rollback) is a no-op."""
    import time

    from joblens.ops import proxy_sync
    from joblens.ops.vercel import config_sha

    state = load_state(proxy_sync.LOG)
    state.update(
        deployed_url=url,
        previous_url=state.get("deployed_url"),
        deployed_at=now_iso(),
        deployed_at_epoch=time.time(),
        deployment_id=dep.get("id"),
        config_sha=config_sha(url),
        deployed_by=LOG,
    )
    save_state(proxy_sync.LOG, state)


def _masked(value):
    """A JSON-safe copy of `value` with every string masked; no JSON round trip (review C1)."""
    if isinstance(value, str):
        return mask(value)
    if value is None or isinstance(value, bool | int):
        return value
    if isinstance(value, float):
        return value if value == value and value not in (float("inf"), float("-inf")) else str(value)
    if isinstance(value, dict):
        return {mask(k): _masked(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set):
        return [_masked(v) for v in value]
    return mask(value)


def _emit(event: str, **fields) -> dict:
    """emit() with every string value masked. Never raises: on any failure one minimal masked line is printed."""
    try:
        return emit(LOG, event, **{k: _masked(v) for k, v in fields.items()})
    except Exception as exc:  # noqa: BLE001 - output must never turn into a traceback carrying the secret
        safe_event = re.sub(r"[^A-Za-z0-9_]", "", str(event))[:40]
        safe_error = re.sub(r"[^A-Za-z0-9_]", "", type(exc).__name__)[:60]
        with contextlib.suppress(Exception):
            print(f'{{"event":"emit_failed","for":"{safe_event}","error":"{safe_error}"}}', flush=True)
        return {"event": "emit_failed"}


def run(target: str, *, origin: str | None = None, dry_run: bool = False) -> int:
    """_run() under a catch-all: any unexpected exception becomes one masked `error` line and exit 1, never a raw
    traceback (whose text or chained cause could carry the path secret, review C1)."""
    _KNOWN.clear()
    _remember_secret(origin)
    try:
        return _run(target, origin=origin, dry_run=dry_run)
    except Exception as exc:  # noqa: BLE001
        _emit("error", target=target, error=f"{type(exc).__name__}: {mask(exc)}"[:300])
        return 1
    finally:
        _KNOWN.clear()


def _run(target: str, *, origin: str | None = None, dry_run: bool = False) -> int:
    from joblens.ops import vercel

    ops.rotate(ops.LOG_DIR / f"{LOG}.jsonl")
    try:
        if target == "oracle":
            url, source = oracle_tunnel()
            if not url:
                _emit("no_tunnel", target=target, source=source)
                return 1
            direct = check(url, timeout=15, doh_fallback=True)
            if not direct.get("ok"):
                _emit("tunnel_unhealthy", target=target, origin=url, source=source, direct=direct)
                return 1
            origin = url
        elif target == "cloudfront":
            origin = cloudfront_origin()
            _remember_secret(origin)
        origin = validate_origin(origin or "")
    except Refused as exc:
        _emit("refused", target=target, error=str(exc))
        return 2
    if dry_run:
        _emit("would_deploy", target=target, origin=origin)
        return 0
    try:
        dep = vercel.deploy_rewrite(origin)
    except Exception as exc:  # noqa: BLE001 - VercelError, httpx and file errors alike: one readable, masked line
        _emit("deploy_failed", target=target, origin=origin, error=f"{type(exc).__name__}: {mask(exc)}"[:300])
        return 1
    if target == "oracle":
        _record_oracle_deploy(origin, dep)
    _emit("deployed", target=target, origin=origin, deployment=dep)
    return 0


def add_parser(ops_sub) -> None:
    p = ops_sub.add_parser(
        "point-vercel",
        help="point getjoblens.vercel.app at an origin (B11 cutover); --oracle rolls back to the quick tunnel",
    )
    grp = p.add_mutually_exclusive_group(required=True)
    grp.add_argument(
        "origin", nargs="?", help="https origin (a CloudFront /_o/<secret> path is masked in all output)"
    )
    grp.add_argument(
        "--cloudfront", action="store_true", help="CF_DOMAIN + JOBLENS_VERCEL_PATH_SECRET from files"
    )
    grp.add_argument("--oracle", action="store_true", help="rollback: the Oracle VM's current quick tunnel")
    p.add_argument("--dry-run", action="store_true", help="validate and log the masked origin; no deploy")
    p.set_defaults(func=cmd_point_vercel)


def cmd_point_vercel(args: argparse.Namespace) -> int:
    target = "oracle" if args.oracle else "cloudfront" if args.cloudfront else "origin"
    return run(target, origin=args.origin, dry_run=args.dry_run)
