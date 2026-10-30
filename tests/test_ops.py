"""P7 ops helpers: tunnel URL discovery, self-rotation, the Vercel rewrite body and the .env sync parser."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from joblens.ops import rotate
from joblens.ops.proxy_sync import newest_tunnel
from joblens.ops.vercel import vercel_json

ROOT = Path(__file__).resolve().parent.parent

START_A = (
    "2026-10-30T01:00:00Z INF |  https://first-alpha-beta.trycloudflare.com  |\n"
    "2026-10-30T01:00:02Z INF Registered tunnel connection connIndex=0 location=bom01 protocol=quic\n"
)
START_B = "2026-10-30T02:00:00Z INF |  https://second-gamma-delta.trycloudflare.com  |\n"


def test_newest_tunnel_waits_for_registration(tmp_path):
    log = tmp_path / "tunnel.log"
    log.write_text(START_A + START_B)
    assert newest_tunnel(log) == ("https://second-gamma-delta.trycloudflare.com", False)
    with open(log, "a") as fh:
        fh.write("2026-10-30T02:00:03Z INF Registered tunnel connection connIndex=0\n")
    assert newest_tunnel(log) == ("https://second-gamma-delta.trycloudflare.com", True)


def test_newest_tunnel_falls_back_to_rotated_file(tmp_path):
    log = tmp_path / "tunnel.log"
    (tmp_path / "tunnel.log.1").write_text(START_A)
    log.write_text("2026-10-30T03:00:00Z INF connection events only\n")
    assert newest_tunnel(log) == ("https://first-alpha-beta.trycloudflare.com", True)
    log.unlink()
    (tmp_path / "tunnel.log.1").unlink()
    assert newest_tunnel(log) == (None, False)


def test_rotate_copytruncate_keeps_inode(tmp_path):
    log = tmp_path / "tunnel.log"
    log.write_bytes(b"x" * 100)
    inode = log.stat().st_ino
    assert rotate(log, max_bytes=50, keep=3)
    assert log.stat().st_ino == inode and log.stat().st_size == 0
    assert (tmp_path / "tunnel.log.1").read_bytes() == b"x" * 100
    log.write_bytes(b"y" * 60)
    assert rotate(log, max_bytes=50, keep=3)
    assert (tmp_path / "tunnel.log.2").read_bytes() == b"x" * 100
    assert not rotate(log, max_bytes=50, keep=3)  # empty now


def test_vercel_json_rewrites_everything_to_the_tunnel():
    body = vercel_json("https://abc.trycloudflare.com/")
    assert body["rewrites"] == [{"source": "/(.*)", "destination": "https://abc.trycloudflare.com/$1"}]
    assert set(body) == {"rewrites", "headers"}  # X-Robots-Tag rules: tests/test_proxy_sync_config.py
    json.dumps(body)


def test_sync_env_parser(tmp_path):
    spec = importlib.util.spec_from_file_location("sync_env", ROOT / "scripts" / "sync_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    f = tmp_path / "secrets.env"
    f.write_text("# c\nexport A_KEY='q v'\nB=\"x\"\nC=plain\nbad line\n")
    assert mod.parse_env(f) == {"A_KEY": "q v", "B": "x", "C": "plain"}
    out = mod.render({"A_KEY": "q v", "C": "plain"})
    g = tmp_path / "out.env"
    g.write_text(out)
    assert mod.parse_env(g) == {"A_KEY": "q v", "C": "plain"}


# --- env auto-sync (proxy-sync picks up keys added to the secrets file) --------------------------------------------

FAKE_SECRET = "fake-value-not-a-real-key-0123456789"


def _ops_env(tmp_path, monkeypatch, restart_ok=True):
    """Point the ops state/log dirs at tmp_path and stub the systemctl restart; returns (env, secrets, calls)."""
    import joblens.ops as ops
    import joblens.ops.uptime as uptime
    from joblens.ops.envsync import COPY

    for key in COPY:  # a sync exports changed keys into os.environ; restore them after the test
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    monkeypatch.setattr(ops, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ops, "LOG_DIR", tmp_path / "logs")
    calls = []

    def fake_restart(unit):
        calls.append(unit)
        return {"ok": restart_ok, "cmd": "systemctl", "rc": 0 if restart_ok else 1, "stderr": ""}

    monkeypatch.setattr(uptime, "restart", fake_restart)
    env = tmp_path / ".env"
    env.write_text(
        "PUBLIC_BASE_URL=https://getjoblens.vercel.app\nJOBLENS_SECRET_KEY=" + "k" * 40 + "\nCUSTOM=1\n"
    )
    secrets_file = tmp_path / "secrets.env"
    secrets_file.write_text("UNRELATED_TOKEN=zzz\n")
    return env, secrets_file, calls


def _log_lines(tmp_path):
    path = tmp_path / "logs" / "proxy-sync.jsonl"
    return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


def test_managed_drift_names_changed_keys_only(tmp_path):
    from joblens.ops.envsync import managed_drift

    env, secrets_file = tmp_path / ".env", tmp_path / "secrets.env"
    env.write_text("GEMINI_API_KEY=same\nADZUNA_APP_ID=old\n")
    secrets_file.write_text("GEMINI_API_KEY=same\nADZUNA_APP_ID=new\nJOOBLE_API_KEY=added\nNOT_MANAGED=x\n")
    assert managed_drift(env, secrets_file) == ["ADZUNA_APP_ID", "JOOBLE_API_KEY"]
    env.write_text("GEMINI_API_KEY=same\nADZUNA_APP_ID=new\nJOOBLE_API_KEY=added\n")
    assert managed_drift(env, secrets_file) == []
    # A key removed from the secrets file is left alone in .env (same rule as the full sync).
    secrets_file.write_text("GEMINI_API_KEY=same\n")
    assert managed_drift(env, secrets_file) == []
    assert managed_drift(env, tmp_path / "missing.env") == []


def test_env_check_noop_when_in_sync(tmp_path, monkeypatch):
    from joblens.ops.proxy_sync import sync_env_check

    env, secrets_file, calls = _ops_env(tmp_path, monkeypatch)
    before = env.read_text()
    assert sync_env_check(env=env, secrets_file=secrets_file) == "in_sync"
    assert calls == [] and env.read_text() == before and _log_lines(tmp_path) == []


def test_env_check_syncs_new_key_and_restarts_api(tmp_path, monkeypatch):
    import os

    from joblens.ops.envexec import parse_env
    from joblens.ops.proxy_sync import sync_env_check

    env, secrets_file, calls = _ops_env(tmp_path, monkeypatch)
    secrets_file.write_text(f"JOBLENS_GITHUB_CLIENT_ID={FAKE_SECRET}\nUNRELATED_TOKEN=zzz\n")
    assert sync_env_check(env=env, secrets_file=secrets_file) == "synced"
    assert calls == ["joblens-api.service"]
    values = parse_env(env)
    assert values["JOBLENS_GITHUB_CLIENT_ID"] == FAKE_SECRET
    assert values["CUSTOM"] == "1" and values["JOBLENS_SECRET_KEY"] == "k" * 40  # manual lines and key kept
    assert "UNRELATED_TOKEN" not in values
    assert env.stat().st_mode & 0o777 == 0o600
    assert os.environ["JOBLENS_GITHUB_CLIENT_ID"] == FAKE_SECRET
    lines = _log_lines(tmp_path)
    assert [ln["event"] for ln in lines] == ["env_synced"]
    assert lines[0]["keys"] == ["JOBLENS_GITHUB_CLIENT_ID"] and lines[0]["restart"]["ok"] is True
    assert FAKE_SECRET not in (tmp_path / "logs" / "proxy-sync.jsonl").read_text()
    assert FAKE_SECRET not in (tmp_path / "state" / "env-sync.json").read_text()
    # The next run is a no-op: no second restart.
    assert sync_env_check(env=env, secrets_file=secrets_file) == "in_sync"
    assert calls == ["joblens-api.service"]


def test_env_check_dry_run_writes_nothing(tmp_path, monkeypatch):
    from joblens.ops.proxy_sync import sync_env_check

    env, secrets_file, calls = _ops_env(tmp_path, monkeypatch)
    secrets_file.write_text(f"ADZUNA_APP_KEY={FAKE_SECRET}\n")
    before = env.read_text()
    assert sync_env_check(dry_run=True, env=env, secrets_file=secrets_file) == "would_sync"
    assert calls == [] and env.read_text() == before
    (line,) = _log_lines(tmp_path)
    assert line["event"] == "would_sync_env" and line["keys"] == ["ADZUNA_APP_KEY"]


def test_env_check_retries_failed_restart_then_gives_up(tmp_path, monkeypatch):
    from joblens.ops import proxy_sync

    env, secrets_file, calls = _ops_env(tmp_path, monkeypatch, restart_ok=False)
    secrets_file.write_text(f"JOOBLE_API_KEY={FAKE_SECRET}\n")
    assert proxy_sync.sync_env_check(env=env, secrets_file=secrets_file) == "restart_failed"
    # .env is already rewritten, so later runs retry only the restart, up to MAX_RESTART_ATTEMPTS in total.
    for _ in range(proxy_sync.MAX_RESTART_ATTEMPTS + 2):
        proxy_sync.sync_env_check(env=env, secrets_file=secrets_file)
    assert len(calls) == proxy_sync.MAX_RESTART_ATTEMPTS
    events = [ln["event"] for ln in _log_lines(tmp_path)]
    assert events[0] == "env_synced" and set(events[1:]) == {"env_restart_retry"}
    assert all(ln["keys"] == ["JOOBLE_API_KEY"] for ln in _log_lines(tmp_path))


def test_sync_env_script_uses_shared_merge(tmp_path):
    spec = importlib.util.spec_from_file_location("sync_env", ROOT / "scripts" / "sync_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    env, secrets_file = tmp_path / ".env", tmp_path / "secrets.env"
    secrets_file.write_text(f"OPENROUTER_API_KEY={FAKE_SECRET}\n")
    res = mod.sync(env, secrets_file)
    assert "OPENROUTER_API_KEY" in res["added"] and "JOBLENS_SECRET_KEY" in res["added"]
    assert mod.parse_env(env)["PUBLIC_BASE_URL"] == "https://getjoblens.vercel.app"
    assert len(mod.parse_env(env)["JOBLENS_SECRET_KEY"]) >= 32
