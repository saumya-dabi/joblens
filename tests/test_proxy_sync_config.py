"""The generated Vercel config (rewrite + X-Robots-Tag policy) and proxy-sync redeploying when that config changes.

Background (scorecard S6): the Cloudflare quick tunnel adds `x-robots-tag: none` (twice) to every response, which
Vercel's external rewrite passes through, so Lighthouse's is-crawlable audit failed on the public landing page.
A `headers` rule in vercel.json replaces the upstream header (measured on a throwaway Vercel project, 30 Oct 2026).
"""

from __future__ import annotations

import json
import re

import pytest

from joblens.ops import vercel
from joblens.ops.vercel import PUBLIC_PATHS, config_sha, vercel_json

ORIGIN = "https://abc-def.trycloudflare.com"


def _source_regex(source: str) -> re.Pattern:
    # Our sources are a literal path or "/(<regex>)": path-to-regexp treats (...) as a raw regex group.
    return re.compile("^" + source + "$")


def _robots_values(cfg: dict, path: str) -> list[str]:
    values = []
    for rule in cfg["headers"]:
        if _source_regex(rule["source"]).match(path):
            values += [h["value"] for h in rule["headers"] if h["key"].lower() == "x-robots-tag"]
    return values


def test_config_keeps_the_single_catch_all_rewrite():
    cfg = vercel_json(ORIGIN + "/")
    assert cfg["rewrites"] == [{"source": "/(.*)", "destination": f"{ORIGIN}/$1"}]
    assert set(cfg) == {"rewrites", "headers"}  # nothing else: no static files, no builds, no routes
    json.dumps(cfg)


@pytest.mark.parametrize(
    "path", ["/", "/start", "/connect", "/privacy", "/terms", "/jobs/sample", "/robots.txt", "/sitemap.xml"]
)
def test_public_pages_are_indexable(path):
    assert _robots_values(vercel_json(ORIGIN), path) == ["all"]


@pytest.mark.parametrize(
    "path",
    [
        "/p/abc123",
        "/p/abc123/feed",
        "/feed/1",
        "/saved",
        "/tracker",
        "/my-jobs",
        "/profile/1",
        "/demo",
        "/delete",
        "/api/auth/providers",
        "/jobs/42",
        "/jobs/samplex",
        "/jobs/sample/fit",
        "/healthz",
        "/static/app.css",
        "/startx",
        "/privacy/",
        "/robotsxtxt",
    ],
)
def test_everything_else_is_noindex(path):
    assert _robots_values(vercel_json(ORIGIN), path) == ["noindex"]


def test_public_paths_cover_the_sitemap():
    from joblens.web.router import ROBOTS_DISALLOW, SITEMAP_PATHS

    assert set(SITEMAP_PATHS) <= set(PUBLIC_PATHS)
    assert not any(p.startswith(d) for p in PUBLIC_PATHS for d in ROBOTS_DISALLOW if d != "/")


def test_config_sha_tracks_origin_and_config(monkeypatch):
    a = config_sha(ORIGIN)
    assert a == config_sha(ORIGIN + "/") and len(a) == 64
    assert config_sha("https://other.trycloudflare.com") != a
    monkeypatch.setattr(vercel, "PUBLIC_PATHS", ("/",))
    assert config_sha(ORIGIN) != a


def test_request_error_lines_do_not_hide_the_registration(tmp_path):
    """cloudflared ERR lines carry `dest=https://<tunnel>/path`; only the start banner `|  https://...  |` counts."""
    from joblens.ops.proxy_sync import newest_tunnel

    log = tmp_path / "tunnel.log"
    log.write_text(
        "2026-10-30T01:27:27Z INF |  https://rates-trials-build-badly.trycloudflare.com          |\n"
        "2026-10-30T01:27:28Z INF Registered tunnel connection connIndex=0 location=bom10 protocol=quic\n"
        '2026-10-30T12:09:16Z ERR Request failed error="context canceled" connIndex=0 '
        "dest=https://rates-trials-build-badly.trycloudflare.com/p/6/feed event=0 type=http\n"
        "2026-10-30T12:09:17Z ERR Request failed dest=https://stale-old-host.trycloudflare.com/x type=http\n"
    )
    assert newest_tunnel(log) == ("https://rates-trials-build-badly.trycloudflare.com", True)


# --- proxy-sync decision: redeploy on a config change, not only on a tunnel change --------------------------------


@pytest.fixture
def sync(tmp_path, monkeypatch):
    import joblens.ops as ops
    from joblens.ops import proxy_sync

    monkeypatch.setattr(ops, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ops, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setattr(proxy_sync, "rotate_logs", lambda: [])
    monkeypatch.setattr(proxy_sync, "sync_env_check", lambda dry_run=False: "in_sync")
    monkeypatch.setattr(proxy_sync, "newest_tunnel", lambda: (ORIGIN, True))
    monkeypatch.setattr(proxy_sync, "check", lambda url, timeout=15, doh_fallback=False: {"ok": True})
    deploys = []

    def fake_deploy(origin):
        deploys.append(origin)
        return {"id": f"dpl_{len(deploys)}", "url": "https://x.vercel.app", "state": "READY"}

    monkeypatch.setattr(vercel, "deploy_rewrite", fake_deploy)

    def events():
        path = tmp_path / "logs" / "proxy-sync.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    return proxy_sync, deploys, events


def test_same_tunnel_but_new_config_redeploys_once(sync):
    from joblens.ops import load_state, save_state

    proxy_sync, deploys, events = sync
    # State written before this change: same tunnel, no config hash recorded.
    save_state("proxy-sync", {"deployed_url": ORIGIN, "deployed_at_epoch": 0, "deployment_id": "dpl_old"})
    assert proxy_sync.run() == 0
    assert deploys == [ORIGIN]
    deployed = [e for e in events() if e["event"] == "deployed"]
    assert deployed[0]["reason"] == "config_changed" and deployed[0]["config_sha"] == config_sha(ORIGIN)
    state = load_state("proxy-sync")
    assert state["config_sha"] == config_sha(ORIGIN) and state["deployed_url"] == ORIGIN
    # Next run: nothing changed -> no deploy.
    assert proxy_sync.run() == 0
    assert deploys == [ORIGIN] and events()[-1]["event"] == "noop"


def test_config_hash_match_is_a_noop(sync):
    from joblens.ops import save_state

    proxy_sync, deploys, events = sync
    save_state(
        "proxy-sync", {"deployed_url": ORIGIN, "config_sha": config_sha(ORIGIN), "deployed_at_epoch": 0}
    )
    assert proxy_sync.run() == 0
    assert deploys == [] and events()[-1]["event"] == "noop"


def test_tunnel_change_still_wins_as_reason(sync):
    from joblens.ops import save_state

    proxy_sync, deploys, events = sync
    save_state("proxy-sync", {"deployed_url": "https://old.trycloudflare.com", "config_sha": "x"})
    assert proxy_sync.run() == 0
    assert deploys == [ORIGIN]
    assert [e["reason"] for e in events() if e["event"] == "deployed"] == ["tunnel_changed"]


def test_dry_run_reports_config_change_without_deploying(sync):
    from joblens.ops import load_state, save_state

    proxy_sync, deploys, events = sync
    save_state("proxy-sync", {"deployed_url": ORIGIN, "config_sha": "stale"})
    assert proxy_sync.run(dry_run=True) == 0
    assert deploys == []
    last = events()[-1]
    assert last["event"] == "would_deploy" and last["reason"] == "config_changed"
    assert load_state("proxy-sync")["config_sha"] == "stale"
