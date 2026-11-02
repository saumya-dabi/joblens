"""`joblens ops point-vercel` (Plan B, B11): one command to point https://getjoblens.vercel.app at CloudFront and one to
roll it back to the Oracle quick tunnel. A thin wrapper around joblens.ops.vercel.deploy_rewrite (mocked here: no
network). The CloudFront origin carries the gate's path secret (/_o/<secret>), which must never reach stdout, stderr
or the ops log."""

from __future__ import annotations

import json

import pytest

from joblens import cli
from joblens.ops import point_vercel, proxy_sync, vercel

SECRET = "fictionalPathSecret0123456789abcdef"
CF = "https://d1fictional.cloudfront.net"
CF_ORIGIN = f"{CF}/_o/{SECRET}"
TUNNEL = "https://fictional-quick-tunnel.trycloudflare.com"
DEP = {"id": "dpl_fictional", "url": "https://joblens-fictional.vercel.app", "state": "READY", "ready_s": 9.0}


@pytest.fixture
def ops_env(tmp_path, monkeypatch):
    """Ops log/state in tmp, a fake deploy_rewrite that records its origin, no real tunnel log or secrets file."""
    import joblens.ops as ops

    monkeypatch.setattr(ops, "STATE_DIR", tmp_path / "state")
    monkeypatch.setattr(ops, "LOG_DIR", tmp_path / "logs")
    calls: list[str] = []

    def fake_deploy(origin, **_kw):
        calls.append(origin)
        return dict(DEP)

    monkeypatch.setattr(vercel, "deploy_rewrite", fake_deploy)
    monkeypatch.setattr(proxy_sync, "TUNNEL_LOG", tmp_path / "no-tunnel.log")
    monkeypatch.setattr(point_vercel, "RESOURCES", tmp_path / "resources.conf")
    monkeypatch.setenv("JOBLENS_SECRETS_FILE", str(tmp_path / "secrets.env"))
    return tmp_path, calls


def _all_output(tmp_path, capsys) -> str:
    out = capsys.readouterr()
    logs = (
        "".join(p.read_text() for p in (tmp_path / "logs").glob("*.jsonl"))
        if (tmp_path / "logs").exists()
        else ""
    )
    return out.out + out.err + logs


def _last_event(text: str) -> dict:
    lines = [ln for ln in text.splitlines() if ln.startswith("{")]
    return json.loads(lines[-1])


# --- explicit origin ------------------------------------------------------------------------------------------------


def test_point_vercel_calls_deploy_rewrite_with_the_given_origin(ops_env, capsys):
    tmp_path, calls = ops_env
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 0
    assert calls == [CF_ORIGIN]
    ev = _last_event(capsys.readouterr().out)
    assert ev["event"] == "deployed" and ev["deployment"]["id"] == DEP["id"]


def test_the_path_secret_is_never_printed_or_logged(ops_env, capsys):
    tmp_path, calls = ops_env
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 0
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text
    assert f"{CF}/_o/***" in text


@pytest.mark.parametrize(
    "bad",
    [
        "http://d1fictional.cloudfront.net/_o/" + SECRET,  # not https
        "d1fictional.cloudfront.net/_o/" + SECRET,  # no scheme
        "ftp://d1fictional.cloudfront.net",
        "https://",  # no host
        "https://d1fictional.cloudfront.net/_o/x?y=1",  # query would break the $1 rewrite
        "https://d1fictional.cloudfront.net/_o/a b",  # whitespace
        "https://user@d1fictional.cloudfront.net",  # credentials in the URL
    ],
)
def test_refuses_an_origin_that_is_not_a_plain_https_url(ops_env, capsys, bad):
    tmp_path, calls = ops_env
    assert cli.main(["ops", "point-vercel", bad]) == 2
    assert calls == []
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text
    assert _last_event(text)["event"] == "refused"


def test_a_failed_deploy_is_exit_1_and_its_message_is_masked_too(ops_env, monkeypatch, capsys):
    tmp_path, _calls = ops_env

    def failing(origin, **_kw):
        raise vercel.VercelError(f"create deployment: HTTP 400 bad destination {origin}/$1")

    monkeypatch.setattr(vercel, "deploy_rewrite", failing)
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 1
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text and "/_o/***" in text
    assert _last_event(text)["event"] == "deploy_failed"


def test_a_vercel_json_error_quoting_the_secret_is_masked_without_a_traceback(ops_env, monkeypatch, capsys):
    """Vercel's JSON error body quotes the destination: `.../_o/<secret>\"` once json-escaped (review C1)."""
    tmp_path, _calls = ops_env

    def failing(origin, **_kw):
        raise vercel.VercelError(
            'create deployment: HTTP 400 {"error":{"message":"bad \\"' + origin + '\\""}}'
        )

    monkeypatch.setattr(vercel, "deploy_rewrite", failing)
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 1
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text and "/_o/***" in text
    assert "Traceback" not in text
    assert _last_event(text)["event"] == "deploy_failed"


@pytest.mark.parametrize("tail", ["\\", '\\"', "\\\\", "\\n", "'", "%22"])
def test_a_secret_followed_by_a_backslash_or_escape_is_still_masked(ops_env, monkeypatch, capsys, tail):
    tmp_path, _calls = ops_env

    def failing(origin, **_kw):
        raise vercel.VercelError(f"x {origin}{tail} y")

    monkeypatch.setattr(vercel, "deploy_rewrite", failing)
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 1
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text and "Traceback" not in text


def test_an_unexpected_error_anywhere_prints_only_a_masked_line(ops_env, monkeypatch, capsys):
    """Any exception (here from the success path) -> rc 1 and one masked line; never a raw traceback."""
    tmp_path, _calls = ops_env

    def boom(*_a, **_kw):
        raise RuntimeError(f"state write failed for {CF_ORIGIN}")

    monkeypatch.setattr(vercel, "deploy_rewrite", lambda origin, **_kw: {"id": object(), "note": origin})
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) in (0, 1)
    monkeypatch.setattr(point_vercel, "validate_origin", boom)
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 1
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text and "Traceback" not in text
    assert _last_event(text)["event"] == "error"


def test_emit_never_raises_and_masks_nested_values(ops_env, capsys):
    tmp_path, _calls = ops_env
    rec = point_vercel._emit(
        "probe", a=f"{CF_ORIGIN}\\", b={"c": [f'{CF_ORIGIN}\\"', 3, None]}, d=object(), e=float("nan")
    )
    assert rec["event"] == "probe"
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text and "Traceback" not in text


def test_dry_run_decides_but_never_deploys(ops_env, capsys):
    tmp_path, calls = ops_env
    assert cli.main(["ops", "point-vercel", "--dry-run", CF_ORIGIN]) == 0
    assert calls == []
    text = _all_output(tmp_path, capsys)
    assert SECRET not in text and _last_event(text)["event"] == "would_deploy"


def test_exactly_one_target_is_required(ops_env, capsys):
    _tmp, calls = ops_env
    for argv in (["ops", "point-vercel"], ["ops", "point-vercel", "--oracle", CF_ORIGIN]):
        with pytest.raises(SystemExit) as exc:
            cli.main(argv)
        assert exc.value.code == 2
    assert calls == []
    assert SECRET not in capsys.readouterr().err


@pytest.mark.parametrize(
    "text",
    [
        f"{CF}/_o/{SECRET}",
        f"{CF}/_o/{SECRET}/",
        f"{CF}/_o/{SECRET}/healthz",
        f'"destination": "{CF}/_o/{SECRET}/$1"',
        f'"bad \\"{CF}/_o/{SECRET}\\""',  # json-escaped quote right after the secret (review C1)
        f"{CF}/_o/{SECRET}\\",
        f"{CF}/_o/{SECRET}\\n",
        f"{CF}/_o/{SECRET}%2F",
    ],
)
def test_mask_hides_the_path_segment_after_o(text):
    masked = point_vercel.mask(text)
    assert SECRET not in masked and "/_o/***" in masked


# --- --oracle: rollback to the quick tunnel -------------------------------------------------------------------------


def _tunnel_log(tmp_path, monkeypatch, url=TUNNEL, registered=True):
    log = tmp_path / "tunnel.log"
    lines = [f"INF |  {url}   |"]
    if registered:
        lines.append("INF Registered tunnel connection connIndex=0")
    log.write_text("\n".join(lines) + "\n")
    monkeypatch.setattr(proxy_sync, "TUNNEL_LOG", log)


def test_oracle_rolls_back_to_the_current_tunnel(ops_env, monkeypatch, capsys):
    tmp_path, calls = ops_env
    _tunnel_log(tmp_path, monkeypatch)
    checked = []
    monkeypatch.setattr(
        point_vercel, "check", lambda url, **kw: checked.append(url) or {"ok": True, "status": 200}
    )
    assert cli.main(["ops", "point-vercel", "--oracle"]) == 0
    assert calls == [TUNNEL] and checked[0] == TUNNEL
    assert _last_event(capsys.readouterr().out)["event"] == "deployed"


def test_oracle_records_the_deploy_in_proxy_sync_state_so_a_reenabled_timer_is_a_noop(ops_env, monkeypatch):
    from joblens.ops import load_state

    tmp_path, _calls = ops_env
    _tunnel_log(tmp_path, monkeypatch)
    monkeypatch.setattr(point_vercel, "check", lambda url, **kw: {"ok": True, "status": 200})
    assert cli.main(["ops", "point-vercel", "--oracle"]) == 0
    state = load_state(proxy_sync.LOG)
    assert state["deployed_url"] == TUNNEL
    assert state["config_sha"] == vercel.config_sha(TUNNEL)
    assert state["deployment_id"] == DEP["id"]


def test_a_cloudfront_deploy_never_touches_proxy_sync_state(ops_env):
    from joblens.ops import load_state, save_state

    _tmp, _calls = ops_env
    save_state(proxy_sync.LOG, {"deployed_url": TUNNEL})
    assert cli.main(["ops", "point-vercel", CF_ORIGIN]) == 0
    assert load_state(proxy_sync.LOG) == {"deployed_url": TUNNEL}


def test_oracle_falls_back_to_the_last_deployed_tunnel_when_the_log_is_gone(ops_env, monkeypatch):
    from joblens.ops import save_state

    _tmp, calls = ops_env
    save_state(proxy_sync.LOG, {"deployed_url": TUNNEL})
    monkeypatch.setattr(point_vercel, "check", lambda url, **kw: {"ok": True, "status": 200})
    assert cli.main(["ops", "point-vercel", "--oracle"]) == 0
    assert calls == [TUNNEL]


def test_oracle_refuses_without_a_tunnel(ops_env, capsys):
    tmp_path, calls = ops_env
    assert cli.main(["ops", "point-vercel", "--oracle"]) == 1
    assert calls == []
    assert _last_event(_all_output(tmp_path, capsys))["event"] == "no_tunnel"


def test_oracle_refuses_an_unregistered_or_unhealthy_tunnel(ops_env, monkeypatch, capsys):
    tmp_path, calls = ops_env
    _tunnel_log(tmp_path, monkeypatch, registered=False)
    assert cli.main(["ops", "point-vercel", "--oracle"]) == 1
    _tunnel_log(tmp_path, monkeypatch)
    monkeypatch.setattr(point_vercel, "check", lambda url, **kw: {"ok": False, "status": 530})
    assert cli.main(["ops", "point-vercel", "--oracle"]) == 1
    assert calls == []
    assert _last_event(_all_output(tmp_path, capsys))["event"] == "tunnel_unhealthy"


# --- --cloudfront: origin from resources.conf + the secrets file (no secret on argv or in shell history) -------------


def _cloudfront_files(tmp_path, secret=SECRET, domain="d1fictional.cloudfront.net"):
    (tmp_path / "resources.conf").write_text(f"AWS_REGION=ap-south-1\nCF_DOMAIN={domain}\n")
    (tmp_path / "secrets.env").write_text(f"OTHER=1\nJOBLENS_VERCEL_PATH_SECRET={secret}\n")


def test_cloudfront_builds_the_origin_from_resources_and_the_secrets_file(ops_env, capsys):
    tmp_path, calls = ops_env
    _cloudfront_files(tmp_path)
    assert cli.main(["ops", "point-vercel", "--cloudfront"]) == 0
    assert calls == [CF_ORIGIN]
    assert SECRET not in _all_output(tmp_path, capsys)


@pytest.mark.parametrize("secret", ["", "tiny9Q", "has/slash" + "x" * 30, "has space" + "x" * 30])
def test_cloudfront_refuses_a_missing_or_unsafe_path_secret_without_showing_it(ops_env, capsys, secret):
    tmp_path, calls = ops_env
    _cloudfront_files(tmp_path, secret=secret)
    assert cli.main(["ops", "point-vercel", "--cloudfront"]) == 2
    assert calls == []
    text = _all_output(tmp_path, capsys)
    if secret:
        assert secret not in text
    assert _last_event(text)["event"] == "refused"


def test_cloudfront_refuses_without_cf_domain(ops_env, capsys):
    tmp_path, calls = ops_env
    _cloudfront_files(tmp_path, domain="")
    assert cli.main(["ops", "point-vercel", "--cloudfront"]) == 2
    assert calls == []
