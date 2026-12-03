"""joblens.ops.envpush (Plan B, B6): render the EC2 .env from the Oracle secrets file and push it over ssh.

ssh never leaves this machine. FakeEC2 is the injected runner: it runs each remote command with bash (the ssh user's
login shell) in a sandbox where /srv/joblens/shared is a tmp dir (envpush.REMOTE_ENV points into it), so the real
remote shell scripts (mktemp, byte count and sha256 checks, chmod, mv, sha256sum, try-restart) run here, under each
installed POSIX shell (`sh`, `bash`, and `dash`, Ubuntu's sh, where present). Stubs: `sudo` runs its command as root,
or as USER with `-u USER`; `systemctl` and the file tools (mktemp, mv, ...) log who ran them with which arguments; a
root command or file tool naming a path under /srv/joblens is refused (RB5b). Secrets files are tmp files;
JOBLENS_SECRETS_FILE never points at the real ~/.hermes/.env.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

from joblens.ops import envpush, envsync
from joblens.ops.envexec import parse_env, parse_env_text

ROOT = Path(__file__).resolve().parents[1]
HOST = "ubuntu@203.0.113.7"  # TEST-NET-3

# Fictional values. The secret key carries the characters the .env quoting has to survive byte for byte.
SECRET_KEY = 'Ab-_~.x$y#z"q/=+&;|*' + "K" * 30
ALLOWED = {
    "JOBLENS_SECRET_KEY": SECRET_KEY,
    "JOBLENS_ORIGIN_KEY": "fictional-origin-key-0123456789abcdefghijklmnopqrstuv",
    "SUPABASE_DB_URL": (
        "postgresql://postgres.fictionalref:[YOUR-PASSWORD]@aws-0-eu-west-1.pooler.supabase.com:5432/postgres"
    ),
    "SUPABASE_SYNC_PASSWORD": "fictional-sync-password-0123456789",
    "GEMINI_API_KEY": "fictional-gemini-key-0123",
    "JOBLENS_GOOGLE_CLIENT_SECRET": "fictional-google-secret-0123",
}
NEVER = {  # the ruling's never-list: stays on the Oracle VM whatever envsync copies
    "SUPABASE_DB_PASSWORD": "fictional-admin-password-MUST-NOT-LEAVE",
    "VERCEL_TOKEN": "fictional-vercel-token-MUST-NOT-LEAVE",
    "JOBLENS_VERCEL_PATH_SECRET": "fictional-path-secret-MUST-NOT-LEAVE",
    "GITHUB_TOKEN": "fictional-github-token-MUST-NOT-LEAVE",
    "TELEGRAM_BOT_TOKEN": "fictional-telegram-token-MUST-NOT-LEAVE",
    "TELEGRAM_CHAT_ID": "fictional-telegram-chat-MUST-NOT-LEAVE",
    "AWS_SECRET_ACCESS_KEY": "fictional-aws-secret-MUST-NOT-LEAVE",
    "AWS_ACCESS_KEY_ID": "fictional-aws-id-MUST-NOT-LEAVE",
}
UNMANAGED = {  # in ~/.hermes/.env for Hermes itself, not in envsync.COPY
    "ANTHROPIC_API_KEY": "fictional-anthropic-key-MUST-NOT-LEAVE",
    "UNRELATED_SETTING": "fictional-unrelated-MUST-NOT-LEAVE",
}
FORBIDDEN = {**NEVER, **UNMANAGED}
EC2_ONLY = {  # RB6b: read from the environment on EC2, where the joblens user has no ~/.hermes/.env to fall back on
    "USAJOBS_API_KEY": "fictional-usajobs-key-0123",
    "USAJOBS_EMAIL": "fictional-jobs@example.org",
    "OMNIROUTE_BASE_URL": "http://127.0.0.1:20128/v1",
}
VALUES = [*ALLOWED.values(), *FORBIDDEN.values()]
PUSHED = {**envsync.DEFAULTS, **ALLOWED}  # what the EC2 env must hold for {**ALLOWED, **FORBIDDEN}


@pytest.fixture(autouse=True)
def _hermetic(tmp_path, monkeypatch):
    """Logs go to tmp; the default secrets file and Oracle project .env are tmp paths that do not exist."""
    import joblens.ops as ops

    monkeypatch.setattr(ops, "LOG_DIR", tmp_path / "logs")
    monkeypatch.setenv("JOBLENS_SECRETS_FILE", str(tmp_path / "no-such-secrets.env"))
    monkeypatch.setattr(envsync, "ENV_PATH", tmp_path / "no-such-project.env")


def _env_file(path: Path, values: dict[str, str]) -> Path:
    path.write_text("".join(f"{key}='{value}'\n" for key, value in values.items()))
    return path


def _files(tmp_path, secrets: dict[str, str] | None = None, project: dict[str, str] | None = None):
    s = _env_file(tmp_path / "secrets.env", {**ALLOWED, **FORBIDDEN} if secrets is None else secrets)
    p = _env_file(tmp_path / "project.env", {} if project is None else project)
    return s, p


def _without_secret_key(values: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in values.items() if k != "JOBLENS_SECRET_KEY"}


def _log_line(name: str, prefix: str = "") -> str:
    # One line per call; line breaks inside an argument (the remote scripts) become spaces.
    return rf'printf "%s\n" "{prefix}$(printf "%s" "$*" | tr "\n" " ")" >> "$FAKE_DIR/{name}.log"' + "\n"


# RB5b: /srv/joblens is joblens's own tree (shared/ is 2770). Root following a path in there is review finding I1 (the
# app swaps the temp file for a symlink and root's chown hands it /etc/shadow): no root command may name such a path.
ROOT_TRIPWIRE = (
    'if [ "$who" = root ]; then case "$*" in */srv/joblens*)\n'
    '  echo "fake: root touched /srv/joblens" >&2; exit 97;;\nesac; fi\n'
)


def _spy(tool: str, real: bool = True) -> str:
    """A remote file tool: logs who runs it (set by the stub sudo; else the ssh user) and its arguments, then runs the
    real tool, or exits with the rc in $FAKE_DIR/fail-<tool>."""
    return (
        "who=${FAKE_USER:-ubuntu}\n"
        + _log_line("files", f"$who {tool} ")
        + ROOT_TRIPWIRE
        + f'if [ -f "$FAKE_DIR/fail-{tool}" ]; then read -r rc < "$FAKE_DIR/fail-{tool}"; exit "$rc"; fi\n'
        + (f'exec /usr/bin/{tool} "$@"\n' if real else "")
    )


STUBS = {
    # A batch job must never wait for a password: like the real one without a tty, this sudo fails without -n.
    # `-u USER` runs the command as USER, else as root; FAKE_USER tells the file tools who they run as.
    "sudo": '[ "$1" = "-n" ] || { echo "sudo: a terminal is required to read the password" >&2; exit 1; }\n'
    + 'shift\nwho=root\nif [ "$1" = "-u" ]; then who=$2; shift 2; fi\n'
    + _log_line("sudo", "$who ")
    + ROOT_TRIPWIRE
    + 'FAKE_USER=$who\nexport FAKE_USER\nexec "$@"\n',
    "systemctl": _log_line("systemctl")
    + 'if [ -f "$FAKE_DIR/rc-$2" ]; then exit "$(cat "$FAKE_DIR/rc-$2")"; fi\n',
    **{tool: _spy(tool) for tool in ("mktemp", "stat", "sha256sum", "chmod", "mv", "rm")},
    # Never needed (joblens writes the file itself, so it owns it); logged if it ever runs.
    "chown": _spy("chown", real=False),
    # The `sh` of `sudo ... sh -c SCRIPT`: the shell under test (dash on Ubuntu).
    "sh": 'exec "${FAKE_SH:-/bin/sh}" "$@"\n',
    # Only for the default-runner test: drop the options and the host, then run the command as sshd would.
    "ssh": _log_line("ssh")
    + 'while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do shift; done\nshift 2\nexec bash -c "$*"\n',
}
# The remote scripts must run under dash (Ubuntu's sh) as well as bash: every FakeEC2 test runs under each one here.
SHELLS = {name: path for name in ("sh", "bash", "dash") if (path := shutil.which(name))}


class FakeEC2:
    """The injected ssh runner: runs each remote command with bash here, against a sandboxed /srv/joblens/shared."""

    def __init__(
        self,
        tmp_path,
        monkeypatch,
        *,
        shell="/bin/sh",
        down=False,
        truncate=None,
        corrupt=False,
        fail=None,
        unit_rc=None,
        after_write=None,
    ):
        self.dir = tmp_path / "ec2"
        self.shared = self.dir / "srv" / "joblens" / "shared"
        self.shared.mkdir(parents=True)
        self.env_file = self.shared / ".env"
        monkeypatch.setattr(envpush, "REMOTE_ENV", str(self.env_file))
        self.bin = self.dir / "bin"
        self.bin.mkdir()
        for name, body in STUBS.items():
            (self.bin / name).write_text("#!/bin/sh\n" + body)
            (self.bin / name).chmod(0o755)
        for unit, rc in (unit_rc or {}).items():
            (self.dir / f"rc-{unit}").write_text(f"{rc}\n")
        for tool, rc in (fail or {}).items():
            (self.dir / f"fail-{tool}").write_text(f"{rc}\n")
        self.env = {
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "FAKE_DIR": str(self.dir),
            "FAKE_SH": shell,
            "LC_ALL": "C",
        }
        self.down, self.truncate, self.corrupt, self.after_write = down, truncate, corrupt, after_write
        self.calls: list[tuple[list[str], bytes | None]] = []

    def __call__(self, argv: list[str], stdin: bytes | None = None) -> subprocess.CompletedProcess:
        self.calls.append((list(argv), stdin))
        assert argv[0] == "ssh" and "--" in argv, argv
        if self.down:
            return subprocess.CompletedProcess(
                argv, 255, b"", b"ssh: connect to host 203.0.113.7 port 22: Connection timed out\r\n"
            )
        # truncate: the connection dropped mid-transfer; corrupt: the last byte changed on the way (same length)
        data = b"" if stdin is None else stdin[: self.truncate]
        if self.corrupt and data:
            data = data[:-1] + bytes([data[-1] ^ 0x20])
        command = " ".join(argv[argv.index("--") + 2 :])  # what ssh hands to the remote login shell
        proc = subprocess.run(
            ["bash", "-c", command], input=data, capture_output=True, env=self.env, timeout=30, check=False
        )
        if stdin is not None and self.after_write:
            self.after_write(self.env_file)
        return proc

    def log(self, name: str) -> list[str]:
        path = self.dir / f"{name}.log"
        return path.read_text().splitlines() if path.exists() else []

    def files(self) -> list[str]:
        return sorted(p.name for p in self.shared.iterdir())


@pytest.fixture(params=sorted(SHELLS))
def ec2(request, tmp_path, monkeypatch):
    return lambda **kw: FakeEC2(tmp_path, monkeypatch, shell=SHELLS[request.param], **kw)


def _sudo_calls(remote: FakeEC2) -> list[tuple[str, str]]:
    """(who, command) for every sudo on the remote, in order."""
    return [(who, cmd) for who, cmd in (line.split(" ", 1) for line in remote.log("sudo"))]


def _file_ops(remote: FakeEC2) -> list[tuple[str, str, str]]:
    """(who, tool, arguments) for every file tool run on the remote, in order."""
    return [(who, tool, args) for who, tool, args in (line.split(" ", 2) for line in remote.log("files"))]


def _push(tmp_path, runner, dry_run=False, **files):
    s, p = _files(tmp_path, **files)
    return envpush.push(
        HOST, tmp_path / "id_fake", dry_run=dry_run, secrets_file=s, project_env=p, runner=runner
    )


def _logged(tmp_path) -> str:
    path = tmp_path / "logs" / "envpush.jsonl"
    return path.read_text() if path.exists() else ""


def _assert_no_values(blob: str) -> None:
    for value in VALUES:
        for form in {value, json.dumps(value)[1:-1]}:  # raw and as escaped inside a JSON string
            assert form not in blob, f"a value leaked ({value[:9]}...)"
    assert not re.search(r"[0-9a-f]{64}", blob), "a full sha256 leaked (prefixes only)"


def _ssh_options(argv: list[str]) -> list[str]:
    return argv[1 : argv.index("--")]


# --- render_remote_env -----------------------------------------------------------------------------------------


def test_allow_list_excludes_admin_vercel_telegram_aws_keys():
    out = envpush.render_remote_env({**ALLOWED, **FORBIDDEN}, envsync.DEFAULTS)
    for key, value in FORBIDDEN.items():
        assert key not in out and value not in out, key


def test_allow_list_is_defaults_plus_envsync_copy_plus_ec2_keys_minus_vercel_token():
    assert "VERCEL_TOKEN" in envsync.COPY  # Oracle's proxy-sync needs it; EC2 never does
    ec2_keys = {
        "JOBLENS_SECRET_KEY",
        "JOBLENS_ORIGIN_KEY",
        "SUPABASE_DB_URL",
        "SUPABASE_SYNC_PASSWORD",
        "JOBLENS_HOSTING_REGION",
        "JOBLENS_SUPA_RESTORE",
        "JOBLENS_ALERTS_INBOX",
        *EC2_ONLY,
    }
    expected = set(envsync.DEFAULTS) | (set(envsync.COPY) - {"VERCEL_TOKEN"}) | ec2_keys
    assert set(envpush.allowed_keys()) == expected


def test_allow_list_is_pinned_as_one_explicit_set():
    # Every key EC2 can get, by name: a key reaching EC2 (say via a new envsync.COPY entry) is a deliberate change here.
    assert set(envpush.allowed_keys()) == {
        # envsync.DEFAULTS
        "PUBLIC_BASE_URL",
        "JOBLENS_PORT",
        "JOBLENS_LOG_LEVEL",
        "JOBLENS_LLM_ENABLED",
        # envsync.COPY without VERCEL_TOKEN
        "JOBLENS_GOOGLE_CLIENT_ID",
        "JOBLENS_GOOGLE_CLIENT_SECRET",
        "JOBLENS_GITHUB_CLIENT_ID",
        "JOBLENS_GITHUB_CLIENT_SECRET",
        "JOBLENS_LINKEDIN_CLIENT_ID",
        "JOBLENS_LINKEDIN_CLIENT_SECRET",
        "ADZUNA_APP_ID",
        "ADZUNA_APP_KEY",
        "JOOBLE_API_KEY",
        "GEMINI_API_KEY",
        "GOOGLE_API_KEY",
        "OPENROUTER_API_KEY",
        "NVIDIA_API_KEY",
        "GROQ_API_KEY",
        "OMNIROUTE_API_KEY",
        "JOBLENS_POSTHOG_TOKEN",
        "JOBLENS_POSTHOG_DELETE_KEY",
        "JOBLENS_INTERNAL_EMAILS",
        # EC2 only (RB6, RB6b)
        "JOBLENS_SECRET_KEY",
        "JOBLENS_ORIGIN_KEY",
        "SUPABASE_DB_URL",
        "SUPABASE_SYNC_PASSWORD",
        "USAJOBS_API_KEY",
        "USAJOBS_EMAIL",
        "OMNIROUTE_BASE_URL",
        # B11: the privacy copy's hosting statement on EC2 (aws-mumbai)
        "JOBLENS_HOSTING_REGION",
        # Supabase runbook step 7: restore-on-sign-in switch for joblens-api
        "JOBLENS_SUPA_RESTORE",
        # Alerts inbox going live: the switch for joblens-api and joblens-alertsinbox
        "JOBLENS_ALERTS_INBOX",
    }


def test_usajobs_and_omniroute_base_url_are_pushed_only_when_in_the_secrets_file(monkeypatch):
    # EC2's feeds ingest (usajobs connector) and the LLM client read these from the environment only.
    out = envpush.render_remote_env({**ALLOWED, **EC2_ONLY}, envsync.DEFAULTS)
    assert parse_env_text(out) == {**PUSHED, **EC2_ONLY}
    assert not set(EC2_ONLY) & set(envsync.COPY)  # EC2 only: the Oracle project .env does not change
    # Absent from the secrets file (all three are today): the env renders byte for byte as before RB6b, so the
    # first push after this change neither rewrites EC2's file nor restarts anything.
    now = envpush.render_remote_env(ALLOWED, envsync.DEFAULTS)
    monkeypatch.setattr(envpush, "EC2_KEYS", tuple(k for k in envpush.EC2_KEYS if k not in EC2_ONLY))
    assert envpush.render_remote_env(ALLOWED, envsync.DEFAULTS) == now


def test_hosting_region_is_pushed_only_when_the_secrets_file_sets_it():
    # B11: `JOBLENS_HOSTING_REGION=aws-mumbai` in the secrets file reaches EC2 only; Oracle keeps the default.
    assert "JOBLENS_HOSTING_REGION" in envpush.allowed_keys()
    assert "JOBLENS_HOSTING_REGION" not in envsync.COPY
    out = envpush.render_remote_env({**ALLOWED, "JOBLENS_HOSTING_REGION": "aws-mumbai"}, envsync.DEFAULTS)
    assert parse_env_text(out)["JOBLENS_HOSTING_REGION"] == "aws-mumbai"
    # Absent: byte for byte what EC2 holds today (no rewrite, no restart on the first push after the change).
    assert "JOBLENS_HOSTING_REGION" not in envpush.render_remote_env(ALLOWED, envsync.DEFAULTS)


def test_never_list_wins_even_if_envsync_starts_copying_a_forbidden_key(monkeypatch):
    # e.g. a later task adding SUPABASE_DB_PASSWORD to the Oracle copy list must not ship the admin password to EC2.
    monkeypatch.setattr(envsync, "COPY", [*envsync.COPY, *NEVER])
    assert not set(NEVER) & set(envpush.allowed_keys())
    out = envpush.render_remote_env({**ALLOWED, **FORBIDDEN}, envsync.DEFAULTS)
    for key, value in NEVER.items():
        assert key not in out and value not in out, key


def test_rendered_env_holds_the_defaults_and_allowed_values_only(tmp_path):
    f = tmp_path / "out.env"
    f.write_text(envpush.render_remote_env({**ALLOWED, **FORBIDDEN}, envsync.DEFAULTS))
    assert parse_env(f) == PUSHED


def test_secret_key_value_carried_byte_for_byte(tmp_path):
    f = tmp_path / "out.env"
    f.write_bytes(envpush.render_remote_env(ALLOWED, envsync.DEFAULTS).encode())
    assert parse_env(f)["JOBLENS_SECRET_KEY"].encode() == SECRET_KEY.encode()


def test_defaults_are_never_overridden_by_the_secrets_file(tmp_path):
    # ~/.hermes/.env is Hermes' general env: a PUBLIC_BASE_URL set there for something else must not move EC2's URL.
    f = tmp_path / "out.env"
    f.write_text(
        envpush.render_remote_env(
            {**ALLOWED, "PUBLIC_BASE_URL": "https://elsewhere.example"}, envsync.DEFAULTS
        )
    )
    assert parse_env(f)["PUBLIC_BASE_URL"] == "https://joblens.club"


def test_render_does_not_depend_on_the_secrets_file_order():
    # Reordering ~/.hermes/.env must not look like a change (a write and two restarts on EC2 for nothing).
    forward = envpush.render_remote_env(dict(ALLOWED), envsync.DEFAULTS)
    backward = envpush.render_remote_env(dict(reversed(list(ALLOWED.items()))), envsync.DEFAULTS)
    assert forward == backward


@pytest.mark.parametrize("bad", [None, "", "x" * 31])
def test_render_refuses_without_a_32_char_secret_key(bad):
    secrets = _without_secret_key(ALLOWED)
    if bad is not None:
        secrets["JOBLENS_SECRET_KEY"] = bad
    with pytest.raises(envsync.MissingSecret, match="JOBLENS_SECRET_KEY") as exc:
        envpush.render_remote_env(secrets, envsync.DEFAULTS)
    assert not bad or bad not in str(exc.value)


def test_render_refuses_a_value_the_env_file_cannot_carry():
    # envsync.render drops single quotes; EC2 would silently get a different password.
    tricky = "fictional'quoted-password-0123"
    with pytest.raises(ValueError, match="SUPABASE_SYNC_PASSWORD") as exc:
        envpush.render_remote_env({**ALLOWED, "SUPABASE_SYNC_PASSWORD": tricky}, envsync.DEFAULTS)
    assert tricky not in str(exc.value)


def test_render_refuses_a_line_break_that_would_inject_a_key():
    injected = "fictional-gemini\nJOBLENS_READ_ONLY=1"
    with pytest.raises(ValueError, match="GEMINI_API_KEY") as exc:
        envpush.render_remote_env({**ALLOWED, "GEMINI_API_KEY": injected}, envsync.DEFAULTS)
    assert "fictional-gemini" not in str(exc.value) and "JOBLENS_READ_ONLY" not in str(exc.value)


# --- where JOBLENS_SECRET_KEY comes from ------------------------------------------------------------------------


def test_secret_key_comes_from_the_secrets_file(tmp_path):
    s, p = _files(tmp_path)
    assert envpush.load_secrets(s, p)["JOBLENS_SECRET_KEY"] == SECRET_KEY


def test_same_secret_key_in_both_files_is_fine(tmp_path):
    s, p = _files(tmp_path, project={"JOBLENS_SECRET_KEY": SECRET_KEY})
    assert envpush.load_secrets(s, p)["JOBLENS_SECRET_KEY"] == SECRET_KEY


def test_secret_key_falls_back_to_the_oracle_project_env(tmp_path):
    project = {"JOBLENS_SECRET_KEY": SECRET_KEY, "CUSTOM": "x", "GEMINI_API_KEY": "fictional-project-copy"}
    s, p = _files(tmp_path, secrets=_without_secret_key(ALLOWED), project=project)
    values = envpush.load_secrets(s, p)
    assert values["JOBLENS_SECRET_KEY"] == SECRET_KEY
    # Only the key comes from the project .env; everything else comes from the secrets file.
    assert "CUSTOM" not in values and values["GEMINI_API_KEY"] == ALLOWED["GEMINI_API_KEY"]


def test_different_secret_keys_refuse_naming_the_key_only(tmp_path):
    other = "Z" * 48
    s, p = _files(tmp_path, project={"JOBLENS_SECRET_KEY": other})
    with pytest.raises(envpush.SecretMismatch, match="JOBLENS_SECRET_KEY") as exc:
        envpush.load_secrets(s, p)
    assert SECRET_KEY not in str(exc.value) and other not in str(exc.value)


def test_missing_secrets_file_refuses(tmp_path):
    # An absent ~/.hermes/.env would otherwise push an env without the OAuth keys (and the project .env's key).
    _, p = _files(tmp_path, project={"JOBLENS_SECRET_KEY": SECRET_KEY})
    with pytest.raises(FileNotFoundError):
        envpush.load_secrets(tmp_path / "gone.env", p)


def test_push_refuses_without_a_secret_key_anywhere(tmp_path, ec2):
    remote = ec2()
    res = _push(tmp_path, remote, secrets=_without_secret_key(ALLOWED), project={})
    assert res["event"] == "error" and "JOBLENS_SECRET_KEY" in res["error"]
    assert remote.calls == []


def test_push_refuses_on_a_secret_key_mismatch(tmp_path, ec2):
    remote = ec2()
    res = _push(tmp_path, remote, project={"JOBLENS_SECRET_KEY": "Z" * 48})
    assert res["event"] == "error" and "JOBLENS_SECRET_KEY" in res["error"]
    assert remote.calls == [] and "Z" * 48 not in json.dumps(res)


def test_push_with_the_default_secrets_file_missing_is_an_error(tmp_path, ec2):
    remote = ec2()
    _, p = _files(tmp_path, project={"JOBLENS_SECRET_KEY": SECRET_KEY})
    # No secrets_file: the default, JOBLENS_SECRETS_FILE, points at a file that does not exist.
    res = envpush.push(HOST, tmp_path / "id_fake", project_env=p, runner=remote)
    assert res["event"] == "error" and remote.calls == []


# --- push -------------------------------------------------------------------------------------------------------


def test_first_push_writes_a_0600_joblens_file_and_try_restarts_each_unit(tmp_path, ec2):
    remote = ec2()
    res = _push(tmp_path, remote)
    assert res["event"] == "pushed" and res["changed"] is True and res["previous"] == "missing"
    assert parse_env(remote.env_file) == PUSHED
    assert parse_env(remote.env_file)["JOBLENS_SECRET_KEY"].encode() == SECRET_KEY.encode()
    assert stat.S_IMODE(remote.env_file.stat().st_mode) == 0o600
    # joblens itself makes the temp file and renames it, so it owns the result (the setgid dir gives the group): no
    # chown. The temp file sits next to the target, so the mv is a rename on one filesystem (atomic).
    ops = _file_ops(remote)
    ((who, template),) = [(who, args) for who, tool, args in ops if tool == "mktemp"]
    assert who == "joblens"
    assert Path(template).parent == remote.shared and Path(template).name.startswith(".env.tmp.")
    assert [who for who, tool, _ in ops if tool == "mv"] == ["joblens"]
    assert "chown" not in {tool for _, tool, _ in ops}
    assert remote.log("systemctl") == ["try-restart joblens-api", "try-restart joblens-supa"]  # one at a time
    assert res["restart"] == {
        "joblens-api": {"status": "ok", "rc": 0},
        "joblens-supa": {"status": "ok", "rc": 0},
    }
    assert res["keys"] == sorted(PUSHED) and len(res["sha256"]) == 12
    assert remote.files() == [".env"]


def test_second_push_is_a_noop(tmp_path, ec2):
    remote = ec2()
    _push(tmp_path, remote)
    inode, calls = remote.env_file.stat().st_ino, len(remote.calls)
    res = _push(tmp_path, remote)
    assert res["event"] == "in_sync" and res["changed"] is False
    assert len(remote.calls) == calls + 1  # the hash only
    assert remote.env_file.stat().st_ino == inode  # not rewritten
    assert len(remote.log("systemctl")) == 2  # no new restart


def test_changed_env_replaces_the_file_by_rename_and_restarts(tmp_path, ec2):
    remote = ec2()
    remote.env_file.write_text("OLD=1\n")
    inode = remote.env_file.stat().st_ino
    res = _push(tmp_path, remote)
    assert res["event"] == "pushed" and res["previous"] == hashlib.sha256(b"OLD=1\n").hexdigest()[:12]
    assert parse_env(remote.env_file) == PUSHED
    assert remote.env_file.stat().st_ino != inode  # a rename over the target, not an in-place rewrite
    assert remote.files() == [".env"]  # no temp file left behind
    assert len(remote.log("systemctl")) == 2


def test_failed_write_keeps_the_old_file_and_restarts_nothing(tmp_path, ec2):
    remote = ec2(fail={"mv": 1})
    remote.env_file.write_text("OLD=1\n")
    inode = remote.env_file.stat().st_ino
    res = _push(tmp_path, remote)
    assert res["event"] == "error" and res["step"] == "write"
    assert remote.env_file.read_text() == "OLD=1\n" and remote.env_file.stat().st_ino == inode
    assert remote.files() == [".env"]
    assert remote.log("systemctl") == []


def test_truncated_transfer_never_replaces_the_file(tmp_path, ec2):
    remote = ec2(truncate=-10)  # the connection dropped 10 bytes before the end
    remote.env_file.write_text("OLD=1\n")
    res = _push(tmp_path, remote)
    assert res["event"] == "error" and res["step"] == "write" and "short write" in res["error"]
    assert remote.env_file.read_text() == "OLD=1\n"
    assert remote.files() == [".env"]
    assert remote.log("systemctl") == []


def test_corrupted_transfer_never_replaces_the_file(tmp_path, ec2):
    # Same length, one byte changed: the byte count passes, the sha256 checked before the mv does not.
    remote = ec2(corrupt=True)
    remote.env_file.write_text("OLD=1\n")
    inode = remote.env_file.stat().st_ino
    res = _push(tmp_path, remote)
    assert res["event"] == "error" and res["step"] == "write" and "sha256" in res["error"]
    assert remote.env_file.read_text() == "OLD=1\n" and remote.env_file.stat().st_ino == inode
    assert remote.files() == [".env"]
    assert remote.log("systemctl") == []


def test_written_file_is_verified_before_any_restart(tmp_path, ec2):
    remote = ec2(after_write=lambda f: f.write_text(f.read_text() + "TAMPERED=1\n"))
    res = _push(tmp_path, remote)
    assert res["event"] == "error" and res["step"] == "verify"
    assert remote.log("systemctl") == []


def test_root_only_try_restarts_and_every_file_step_runs_as_joblens(tmp_path, ec2):
    # RB5b. Root acting on a path under /srv/joblens (joblens's own, 2770) is the I1 escalation; the fake also refuses
    # any root command naming one, so every push test here guards it too.
    remote = ec2()
    remote.env_file.write_text("OLD=1\n")
    assert _push(tmp_path, remote)["event"] == "pushed"
    sudo = _sudo_calls(remote)
    assert [cmd for who, cmd in sudo if who == "root"] == [
        "systemctl try-restart joblens-api",
        "systemctl try-restart joblens-supa",
    ]
    hash_write_verify = [cmd for who, cmd in sudo if who == "joblens"]
    assert len(hash_write_verify) == 3 and len(sudo) == 5
    assert all(cmd.startswith("sh -c ") and str(remote.shared) in cmd for cmd in hash_write_verify)
    touched = [(who, tool) for who, tool, args in _file_ops(remote) if str(remote.shared) in args]
    assert {tool for _, tool in touched} >= {"sha256sum", "mktemp", "stat", "chmod", "mv"}
    assert {who for who, _ in touched} == {"joblens"}
    (write,) = [argv[-1] for argv, stdin in remote.calls if stdin]  # the one call that carries the content
    assert write.startswith("sudo -n -u joblens sh -c ")


def test_unit_not_installed_yet_is_skipped_not_an_error(tmp_path, ec2):
    remote = ec2(unit_rc={"joblens-api": 5, "joblens-supa": 5})
    res = _push(tmp_path, remote)
    assert res["event"] == "pushed"
    assert res["restart"] == {
        "joblens-api": {"status": "skipped", "rc": 5},
        "joblens-supa": {"status": "skipped", "rc": 5},
    }


def test_other_restart_failure_is_reported_and_the_next_unit_still_restarts(tmp_path, ec2):
    remote = ec2(unit_rc={"joblens-api": 1})
    res = _push(tmp_path, remote)
    assert res["event"] == "pushed"
    assert res["restart"]["joblens-api"]["status"] == "failed" and res["restart"]["joblens-api"]["rc"] == 1
    assert res["restart"]["joblens-supa"] == {"status": "ok", "rc": 0}
    assert remote.log("systemctl") == ["try-restart joblens-api", "try-restart joblens-supa"]


def test_content_travels_on_stdin_and_no_value_reaches_argv_logs_or_result(tmp_path, ec2, capsys):
    remote = ec2()
    remote.env_file.write_text("OLD=1\n")
    res = _push(tmp_path, remote)
    assert res["event"] == "pushed"
    (content,) = [stdin for _, stdin in remote.calls if stdin]
    assert SECRET_KEY.encode() in content  # the content goes over ssh stdin ...
    argv = "\n".join(" ".join(a) for a, _ in remote.calls)
    # ... and never through argv: neither ssh's here nor sudo/chown/systemctl's on the remote side.
    remote_argv = "".join(p.read_text() for p in remote.dir.glob("*.log"))
    _assert_no_values(argv + remote_argv + json.dumps(res) + _logged(tmp_path) + capsys.readouterr().out)


def test_ssh_runs_in_batch_mode_with_the_key_and_a_connect_timeout(tmp_path, ec2):
    remote = ec2()
    _push(tmp_path, remote)
    assert len(remote.calls) == 5  # hash, write, verify, two restarts
    for argv, _ in remote.calls:
        opts = _ssh_options(argv)
        assert opts[opts.index("-i") + 1] == str(tmp_path / "id_fake")
        assert {"BatchMode=yes", "ConnectTimeout=10"} <= {
            opts[i + 1] for i, o in enumerate(opts) if o == "-o"
        }
        assert argv[argv.index("--") + 1] == HOST


def test_dry_run_renders_but_never_connects(tmp_path, ec2, capsys):
    remote = ec2()
    res = _push(tmp_path, remote, dry_run=True)
    assert res["event"] == "would_push" and remote.calls == []
    assert res["keys"] == sorted(PUSHED) and "VERCEL_TOKEN" not in res["keys"]
    _assert_no_values(capsys.readouterr().out + _logged(tmp_path) + json.dumps(res))


def test_unreachable_host_is_an_error_without_a_write(tmp_path, ec2):
    remote = ec2(down=True)
    res = _push(tmp_path, remote)
    assert res["event"] == "error" and res["step"] == "hash" and "255" in res["error"]
    assert len(remote.calls) == 1


def test_runner_exception_is_an_error(tmp_path):
    def hangs(argv, stdin=None):
        raise subprocess.TimeoutExpired(argv, 120)

    s, p = _files(tmp_path)
    res = envpush.push(HOST, tmp_path / "id_fake", secrets_file=s, project_env=p, runner=hangs)
    assert res["event"] == "error" and res["step"] == "hash" and res["error"] == "TimeoutExpired"


def test_push_rotates_its_own_log(tmp_path, ec2, monkeypatch):
    # The timer runs every 2 minutes for good (it outlives proxy-sync, which rotates the other ops logs).
    monkeypatch.setattr(envpush, "LOG_MAX_BYTES", 100)
    log = tmp_path / "logs" / "envpush.jsonl"
    log.parent.mkdir()
    log.write_text("x" * 200 + "\n")
    _push(tmp_path, ec2(), dry_run=True)
    assert (tmp_path / "logs" / "envpush.jsonl.1").read_text() == "x" * 200 + "\n"
    (line,) = log.read_text().splitlines()
    assert json.loads(line)["event"] == "would_push"


def test_default_runner_sends_the_content_through_ssh_stdin(tmp_path, ec2, monkeypatch):
    remote = ec2()  # the sandbox and stubs only: an `ssh` stub on PATH replaces the real ssh
    monkeypatch.setenv("PATH", f"{remote.bin}:{os.environ['PATH']}")
    for name in ("FAKE_DIR", "FAKE_SH"):
        monkeypatch.setenv(name, remote.env[name])
    s, p = _files(tmp_path)
    res = envpush.push(HOST, tmp_path / "id_fake", secrets_file=s, project_env=p)
    assert res["event"] == "pushed"
    assert parse_env(remote.env_file) == PUSHED
    assert len(remote.log("ssh")) == 5


# --- CLI and units ----------------------------------------------------------------------------------------------


def test_main_dry_run_prints_one_json_line_with_names_only(tmp_path, capsys, monkeypatch):
    s, p = _files(tmp_path)
    monkeypatch.setenv("JOBLENS_SECRETS_FILE", str(s))
    assert envpush.main(["--dry-run", "--project-env", str(p)]) == 0
    out = capsys.readouterr().out
    (line,) = out.strip().splitlines()
    rec = json.loads(line)
    assert rec["event"] == "would_push" and "JOBLENS_ORIGIN_KEY" in rec["keys"]
    _assert_no_values(out)


def test_main_defaults_to_ubuntu_at_the_eip_with_the_joblens_ec2_key(tmp_path, monkeypatch, ec2):
    remote = ec2()
    monkeypatch.setattr(envpush, "_run_ssh", remote)
    s, p = _files(tmp_path)
    assert envpush.main(["--secrets", str(s), "--project-env", str(p)]) == 0
    conf = (ROOT / "deploy" / "aws" / "resources.conf").read_text().splitlines()
    eip = next(line.split("=", 1)[1].strip() for line in conf if line.startswith("EIP="))
    argv = remote.calls[0][0]
    assert argv[argv.index("--") + 1] == f"ubuntu@{eip}"
    opts = _ssh_options(argv)
    assert opts[opts.index("-i") + 1] == str(Path.home() / ".ssh" / "joblens_ec2")


def test_main_exits_1_when_the_push_fails(tmp_path):
    s, p = _files(tmp_path, secrets={}, project={})
    assert envpush.main(["--dry-run", "--secrets", str(s), "--project-env", str(p)]) == 1


def test_main_exits_0_when_only_a_restart_fails(tmp_path, monkeypatch, ec2):
    remote = ec2(unit_rc={"joblens-api": 1})
    monkeypatch.setattr(envpush, "_run_ssh", remote)
    s, p = _files(tmp_path)
    assert envpush.main(["--host", HOST, "--secrets", str(s), "--project-env", str(p)]) == 0
    assert parse_env(remote.env_file) == PUSHED


def _directives(path: Path) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for line in path.read_text().splitlines():
        if "=" in line and not line.lstrip().startswith(("#", ";", "[")):
            key, _, value = line.partition("=")
            out.setdefault(key.strip(), []).append(value.strip())
    return out


def test_oracle_envpush_service_is_a_oneshot_real_push_as_opc():
    d = _directives(ROOT / "deploy" / "systemd" / "joblens-envpush.service")
    assert d["Type"] == ["oneshot"] and d["User"] == ["opc"]
    (cmd,) = d["ExecStart"]
    assert "/home/opc/projects/joblens/.venv/bin/python -m joblens.ops.envpush" in cmd
    assert "--dry-run" not in cmd


def test_oracle_envpush_timer_fires_every_two_minutes():
    d = _directives(ROOT / "deploy" / "systemd" / "joblens-envpush.timer")
    assert d["OnUnitActiveSec"] == ["2min"] and d["Unit"] == ["joblens-envpush.service"]
    assert d["WantedBy"] == ["timers.target"]


def test_ec2_units_require_the_secret():
    for name in ("joblens-api.service", "joblens-supa.service"):
        d = _directives(ROOT / "deploy" / "aws" / "systemd" / name)
        assert "JOBLENS_REQUIRE_SECRET=1" in d["Environment"], name


def test_supa_restore_switch_reaches_ec2_only_when_the_secrets_file_sets_it():
    # Runbook step 7: JOBLENS_SUPA_RESTORE=1 for joblens-api on EC2. The EC2 env file is fully managed by envpush, so
    # the switch must travel through the allow-list (a hand edit would be wiped by the next push).
    assert "JOBLENS_SUPA_RESTORE" in envpush.allowed_keys()
    assert "JOBLENS_SUPA_RESTORE" not in envsync.COPY
    for value in ("0", "1"):
        out = envpush.render_remote_env({**ALLOWED, "JOBLENS_SUPA_RESTORE": value}, envsync.DEFAULTS)
        assert parse_env_text(out)["JOBLENS_SUPA_RESTORE"] == value
    assert "JOBLENS_SUPA_RESTORE" not in envpush.render_remote_env(ALLOWED, envsync.DEFAULTS)


def test_alerts_inbox_switch_reaches_ec2_only_when_the_secrets_file_sets_it():
    # Alerts inbox going live: JOBLENS_ALERTS_INBOX=1 in ~/.hermes/.env + `joblens.ops.envpush`. The EC2 env file is
    # fully managed by envpush, so the switch must travel through the allow-list (a hand edit is wiped next push).
    # JOBLENS_ALERTS_DOMAIN / JOBLENS_INBOUND_BUCKET stay out: their code defaults are the production values.
    assert "JOBLENS_ALERTS_INBOX" in envpush.allowed_keys()
    assert "JOBLENS_ALERTS_INBOX" not in envsync.COPY
    for value in ("0", "1"):
        out = envpush.render_remote_env({**ALLOWED, "JOBLENS_ALERTS_INBOX": value}, envsync.DEFAULTS)
        assert parse_env_text(out)["JOBLENS_ALERTS_INBOX"] == value
    # Absent: byte for byte what EC2 holds today (no rewrite, no restart on the first push after the change).
    assert "JOBLENS_ALERTS_INBOX" not in envpush.render_remote_env(ALLOWED, envsync.DEFAULTS)
    for key in ("JOBLENS_ALERTS_DOMAIN", "JOBLENS_INBOUND_BUCKET"):
        assert key not in envpush.allowed_keys(), key
