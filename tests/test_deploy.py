"""scripts/deploy.sh + deploy/aws/{remote-deploy,healthcheck}.sh (Plan B, B5), exercised without a network.

Each deploy test builds a throwaway Oracle checkout: a git repo with a bare `origin`, holding copies of the real deploy
scripts and unit files, a Makefile whose `check` passes unless a file RED is committed, a requirements.txt, tracked
data/seeds, and a stub `joblens` package (envexec reads the env file and execs its command; `cli migrate --dry-run`
reports the versions listed in $FAKE_DIR/pending). The EC2 host is a tmp dir (`.../srv/joblens`, `.../etc/systemd/
system`). PATH shims stand in for:

- ssh: logs its argv and environment, drops the options and the host, and runs the remote command here with bash, as
  sshd would (rsync then talks to a local `rsync --server`); a `bash -s` script on stdin is saved for inspection.
- sudo: needs -n; `-u USER` runs the command as USER, else as "root"; a root command naming a path under
  /srv/joblens is refused (exit 97), so a root step on the app user's tree fails the deploy.
- systemctl: logs, keeps enabled/active state, records where `current` points at each restart.
- curl: the app answers 200 while joblens-api is active, unless the release `current` points at holds BROKEN
  (/healthz 500) or $FAKE_DIR/fail_<path> says otherwise; the CloudFront URL comes from curl's config on stdin and
  answers 403 unless it carries the right domain and path secret.

JOBLENS_PYTHON makes real venvs without pip; a stub `pip` module logs what would be installed. The path secret lives
only in a tmp secrets file; every deploy test checks it never reaches stdout/stderr, an argv, the ssh environment,
the script sent to EC2 or any file on the fake host.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from joblens import cli
from joblens.db import available_migrations, connect, migrate

ROOT = Path(__file__).resolve().parents[1]
SECRET = "fictional-path-secret-0123456789abcdefXYZ"
CF_DOMAIN = "dtest0example.cloudfront.net"
COPIED = [
    "scripts/deploy.sh",
    "deploy/aws/remote-deploy.sh",
    "deploy/aws/healthcheck.sh",
    *sorted(str(p.relative_to(ROOT)) for p in (ROOT / "deploy" / "aws" / "systemd").iterdir()),
]

STUB_ENVEXEC = """\
import os
import sys

env_file, cmd = sys.argv[1], sys.argv[sys.argv.index("--") + 1 :]
open(env_file).read()  # the real one reads it; the deploy must be able to (as joblens)
os.execv(cmd[0], cmd)
"""
STUB_CLI = """\
import json
import os
import sys
from pathlib import Path

assert sys.argv[1:] == ["migrate", "--dry-run"], sys.argv
pending_file = Path(os.environ["FAKE_DIR"]) / "pending"
pending = json.loads(pending_file.read_text()) if pending_file.exists() else []
root = Path(__file__).resolve().parent.parent
print(json.dumps({"db": str(root / "data" / "joblens.db"), "version": 12, "pending": pending}))
"""
STUB_FILES = {
    "Makefile": 'check:\n\t@echo check >> "$$CHECK_LOG"\n\t@test ! -f RED\n',
    "requirements.txt": "fastapi>=0.115\n",
    "joblens/__init__.py": "",
    "joblens/ops/__init__.py": "",
    "joblens/ops/envexec.py": STUB_ENVEXEC,
    "joblens/cli.py": STUB_CLI,
    "data/seeds/greenhouse.txt": "acme\n",
    "data/seeds/dead/greenhouse.tsv": "# slug\tmarked_at\treason\n",
    "deploy/aws/resources.conf": f"AWS_REGION=ap-south-1\nCF_DISTRIBUTION_ID=EXAMPLE\nCF_DOMAIN={CF_DOMAIN}\n",
    ".gitignore": ".cache/\nlogs/\n",
}

FAKE_PIP = """\
import os
import sys

fake = os.environ["FAKE_DIR"]
with open(os.path.join(fake, "pip.log"), "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
sys.exit(1 if os.path.exists(os.path.join(fake, "fail-pip")) else 0)
"""

SHIMS = {
    "ssh": r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_DIR/ssh.log"
env >> "$FAKE_DIR/ssh-env.log"
while [ $# -gt 0 ]; do
  case $1 in -o|-i|-l|-p|-F) shift 2;; -*) shift;; *) break;; esac
done
host=$1; shift
[ "$host" = joblens-prod ] || { echo "fake ssh: unexpected host $host" >&2; exit 255; }
if [ -f "$FAKE_DIR/ssh-down" ]; then echo "ssh: connect to host joblens-prod port 22: Connection timed out" >&2; exit 255; fi
case "$*" in
  *"bash -s"*)
    n=$(find "$FAKE_DIR" -maxdepth 1 -name 'stdin-*' | wc -l)
    cat > "$FAKE_DIR/stdin-$n"
    bash -c "$*" < "$FAKE_DIR/stdin-$n"; rc=$?
    # the connection drops once the remote script has run (its output already arrived)
    if [ -f "$FAKE_DIR/ssh-drop" ]; then echo "Connection to joblens-prod closed by remote host." >&2; exit 255; fi
    exit $rc;;
esac
exec bash -c "$*"
""",
    "sudo": r"""#!/bin/bash
[ "$1" = -n ] || { echo "sudo: a terminal is required to read the password" >&2; exit 1; }
shift; who=root
if [ "$1" = -u ]; then who=$2; shift 2; fi
printf '%s %s\n' "$who" "$*" >> "$FAKE_DIR/sudo.log"
if [ "$who" = root ]; then
  case "$*" in */srv/joblens*) echo "fake sudo: root touched /srv/joblens: $*" >&2; exit 97;; esac
fi
exec "$@"
""",
    "systemctl": r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_DIR/systemctl.log"
verb=""; for a in "$@"; do case $a in -*) ;; *) verb=$a; break;; esac; done
unit=${!#}; unit=${unit%.service}
case $verb in
  is-enabled) [ -f "$FAKE_DIR/enabled-$unit" ]; exit;;
  enable) touch "$FAKE_DIR/enabled-$unit";;
  restart) readlink "$JOBLENS_ROOT/current" >> "$FAKE_DIR/restarts-$unit"; touch "$FAKE_DIR/active-$unit";;
  stop) rm -f "$FAKE_DIR/active-$unit";;
  try-restart) if [ -f "$FAKE_DIR/rc-try-restart-$unit" ]; then exit "$(cat "$FAKE_DIR/rc-try-restart-$unit")"; fi;;
esac
exit 0
""",
    "curl": r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_DIR/curl.log"
url=""; prev=""
for a in "$@"; do
  case $a in http://*|https://*) url=$a;; esac
  if [ "$prev" = -K ] && [ "$a" = - ]; then url=$(sed -n 's/^url = "\(.*\)"$/\1/p'); fi
  prev=$a
done
app() {  # the app behind both URLs: $1 = request path
  [ -f "$FAKE_DIR/active-joblens-api" ] || { printf 000; exit 7; }
  local cur code=200
  cur=$(readlink "$JOBLENS_ROOT/current")
  if [ "$1" = /healthz ] && [ -f "$cur/BROKEN" ]; then code=500; fi
  name=$(printf '%s' "$1" | tr / _)
  if [ -f "$FAKE_DIR/fail$name" ]; then code=$(cat "$FAKE_DIR/fail$name"); fi
  printf %s "$code"
}
case $url in
  http://127.0.0.1:8710/*) app "/${url#http://127.0.0.1:8710/}";;
  https://*/_o/*/healthz)
    host=${url#https://}; host=${host%%/*}; sec=${url#https://"$host"/_o/}; sec=${sec%/healthz}
    echo cf >> "$FAKE_DIR/cf.log"
    if [ "$host" != "$(cat "$FAKE_DIR/cf-domain")" ] || [ "$sec" != "$(cat "$FAKE_DIR/expected-secret")" ]; then
      printf 403
    elif [ -f "$FAKE_DIR/fail-cf" ]; then cat "$FAKE_DIR/fail-cf"
    else app /healthz
    fi;;
  *) printf 404;;
esac
""",
}


def _run(argv, cwd=None, env=None, check=True, input=None):
    return subprocess.run(argv, cwd=cwd, env=env, capture_output=True, text=True, check=check, input=input)


GIT_ENV = {
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.org",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.org",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_CONFIG_NOSYSTEM": "1",
}


class World:
    """The Oracle checkout (`self.repo`, with `origin`) and the fake EC2 host (`self.srv`, `self.units`)."""

    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.fake = tmp / "fake"
        self.bin = self.fake / "bin"
        self.bin.mkdir(parents=True)
        self.srv = tmp / "ec2" / "srv" / "joblens"
        for d in (
            "releases",
            "venvs",
            "shared/data",
            "shared/models",
            "shared/logs",
            "shared/.cache",
            "shared/backups",
        ):
            (self.srv / d).mkdir(parents=True)
        self.env_file = self.srv / "shared" / ".env"
        self.env_file.write_text("JOBLENS_SECRET_KEY='fictional-app-secret-0123456789abcdef'\n")
        self.env_file.chmod(0o600)
        self.units = tmp / "ec2" / "etc" / "systemd" / "system"
        self.units.mkdir(parents=True)
        for name, body in SHIMS.items():
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        (self.fake / "fakepip.py").write_text(FAKE_PIP)
        fakepy = self.bin / "fake-python3"
        fakepy.write_text(
            "#!/bin/bash\n"
            'if [ "$1" = -m ] && [ "$2" = venv ]; then\n'
            '  printf "venv %s\\n" "$3" >> "$FAKE_DIR/python.log"\n'
            f'  "{sys.executable}" -m venv --without-pip "$3" || exit 1\n'
            '  sp=$("$3/bin/python" -c "import sysconfig; print(sysconfig.get_paths()[\'purelib\'])")\n'
            '  mkdir -p "$sp/pip" && : > "$sp/pip/__init__.py" && cp "$FAKE_DIR/fakepip.py" "$sp/pip/__main__.py"\n'
            "  exit\n"
            "fi\n"
            f'exec "{sys.executable}" "$@"\n'
        )
        fakepy.chmod(0o755)
        (self.fake / "cf-domain").write_text(CF_DOMAIN)
        (self.fake / "expected-secret").write_text(SECRET)
        (self.fake / "rc-try-restart-joblens-supa").write_text("5\n")  # joblens-supa arrives with Plan A
        self.secrets = tmp / "hermes.env"
        self.secrets.write_text(f"OTHER=1\nJOBLENS_VERCEL_PATH_SECRET='{SECRET}'\n")
        self.check_log = tmp / "check.log"
        # origin + checkout
        self.origin = tmp / "origin.git"
        _run(["git", "init", "-q", "--bare", "-b", "main", str(self.origin)], env=self.genv)
        self.repo = tmp / "oracle" / "joblens"
        self.repo.mkdir(parents=True)
        self.git("init", "-q", "-b", "main")
        self.git("remote", "add", "origin", str(self.origin))
        for rel in COPIED:
            dst = self.repo / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / rel, dst)
        for rel, body in STUB_FILES.items():
            dst = self.repo / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(body)
        self.commit("initial", push=True)

    @property
    def genv(self) -> dict[str, str]:
        return {**os.environ, **GIT_ENV}

    def git(self, *args: str) -> str:
        return _run(["git", *args], cwd=self.repo, env=self.genv).stdout.strip()

    def commit(self, msg: str, push: bool = True, files: dict[str, str] | None = None) -> str:
        for rel, body in (files or {}).items():
            (self.repo / rel).parent.mkdir(parents=True, exist_ok=True)
            (self.repo / rel).write_text(body)
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", msg)
        if push:
            self.git("push", "-q", "origin", "HEAD:main")
        return self.git("rev-parse", "HEAD")

    @property
    def env(self) -> dict[str, str]:
        env = {k: v for k, v in os.environ.items() if not k.startswith(("JOBLENS_", "GIT_"))}
        env.update(GIT_ENV)
        env.update(
            {
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "FAKE_DIR": str(self.fake),
                "CHECK_LOG": str(self.check_log),
                "JOBLENS_ROOT": str(self.srv),
                "JOBLENS_UNIT_DIR": str(self.units),
                "JOBLENS_PYTHON": str(self.bin / "fake-python3"),
                "JOBLENS_SECRETS_FILE": str(self.secrets),
                "JOBLENS_HEALTH_TIMEOUT": "2",
                "JOBLENS_HEALTH_INTERVAL": "0.2",
                "JOBLENS_CF_TIMEOUT": "0",
                "JOBLENS_CF_INTERVAL": "0.2",
                "LC_ALL": "C",
            }
        )
        return env

    def deploy(self, ref: str = "HEAD", **extra_env: str) -> subprocess.CompletedProcess:
        result = _run(
            ["bash", str(self.repo / "scripts" / "deploy.sh"), ref],
            cwd=self.repo,
            env={**self.env, **extra_env},
            check=False,
        )
        self.assert_no_secret(result)
        return result

    def remote(self, *args: str) -> subprocess.CompletedProcess:
        """Run the remote script directly (healthcheck.sh as a library + remote-deploy.sh), as deploy.sh does."""
        script = "JOBLENS_HEALTH_LIB=1\n" + "".join(
            (ROOT / "deploy" / "aws" / n).read_text() for n in ("healthcheck.sh", "remote-deploy.sh")
        )
        return _run(["bash", "-s", "--", *args], env=self.env, check=False, input=script)

    def log(self, name: str) -> list[str]:
        path = self.fake / f"{name}.log"
        return path.read_text().splitlines() if path.exists() else []

    def current(self) -> str | None:
        link = self.srv / "current"
        return Path(os.readlink(link)).name if link.is_symlink() else None

    def releases(self) -> list[str]:
        return sorted(p.name for p in (self.srv / "releases").iterdir())

    def assert_no_secret(self, result: subprocess.CompletedProcess) -> None:
        assert SECRET not in result.stdout and SECRET not in result.stderr
        for p in self.fake.iterdir():
            if p.is_file() and p.name not in ("expected-secret",):
                assert SECRET not in p.read_text(errors="replace"), p.name
        for p in (self.tmp / "ec2").rglob("*"):
            if p.is_file() and not p.is_symlink():
                assert SECRET.encode() not in p.read_bytes(), p
        for p in (self.repo / "logs").rglob("*") if (self.repo / "logs").exists() else []:
            if p.is_file():
                assert SECRET not in p.read_text(errors="replace"), p


@pytest.fixture
def world(tmp_path) -> World:
    return World(tmp_path)


def _out(r: subprocess.CompletedProcess) -> str:
    return r.stdout + r.stderr


# --- pre-flight (RB11): refuse with exit 2 and the reason, before anything reaches EC2 ---------------------------


def test_refuses_a_dirty_tracked_tree(world):
    (world.repo / "requirements.txt").write_text("changed\n")
    r = world.deploy()
    assert r.returncode == 2, _out(r)
    assert "tracked files" in r.stderr
    assert world.log("ssh") == [] and world.releases() == []


def test_untracked_files_do_not_block(world):
    (world.repo / "scratch.txt").write_text("notes\n")
    r = world.deploy()
    assert r.returncode == 0, _out(r)


def test_refuses_a_ref_not_on_origin(world):
    sha = world.commit("local only", push=False)
    r = world.deploy(sha)
    assert r.returncode == 2, _out(r)
    assert "not on any origin branch" in r.stderr and sha[:12] in r.stderr
    assert world.log("ssh") == [] and world.check_log.exists() is False


def test_refuses_a_ref_that_does_not_resolve(world):
    r = world.deploy("no-such-ref")
    assert r.returncode == 2, _out(r)
    assert "does not resolve" in r.stderr


def test_refuses_a_red_make_check_and_cleans_its_worktree(world):
    sha = world.commit("red", files={"RED": "x\n"})
    r = world.deploy(sha)
    assert r.returncode == 2, _out(r)
    assert "make check failed" in r.stderr
    assert world.log("ssh") == []
    assert not (world.repo / ".cache" / "deploy" / "checked" / sha).exists()
    assert len(world.git("worktree", "list").splitlines()) == 1
    assert not list((world.repo / ".cache" / "deploy").glob("check-*/"))


def test_refuses_without_the_path_secret(world):
    world.secrets.write_text("OTHER=1\n")
    r = world.deploy()
    assert r.returncode == 2, _out(r)
    assert "JOBLENS_VERCEL_PATH_SECRET" in r.stderr
    assert world.log("ssh") == []


def test_green_check_is_stamped_and_not_rerun_within_2h(world):
    sha = world.git("rev-parse", "HEAD")
    assert world.deploy().returncode == 0
    stamp = world.repo / ".cache" / "deploy" / "checked" / sha
    assert stamp.exists()
    assert world.deploy().returncode == 0
    assert world.check_log.read_text().count("check") == 1
    old = time.time() - 3 * 3600
    os.utime(stamp, (old, old))
    assert world.deploy().returncode == 0
    assert world.check_log.read_text().count("check") == 2


def test_make_check_runs_at_the_ref_not_the_checkout(world):
    red = world.commit("red", files={"RED": "x\n"})
    (world.repo / "RED").unlink()
    green = world.commit("green again")
    assert world.deploy(green).returncode == 0
    assert world.deploy(red).returncode == 2


# --- release build (RB12), migrations (RB13), units (RB14), flip + restart (RB15) -------------------------------


def test_first_deploy_builds_the_release_layout(world):
    env_before = (
        world.env_file.read_bytes(),
        world.env_file.stat().st_mtime_ns,
        world.env_file.stat().st_ino,
    )
    sha = world.git("rev-parse", "HEAD")
    r = world.deploy()
    assert r.returncode == 0, _out(r)
    rel = world.srv / "releases" / sha
    assert (rel / "requirements.txt").read_text() == STUB_FILES["requirements.txt"]
    assert (rel / "scripts" / "deploy.sh").exists()
    # shared links
    for name in ("data", "models", "logs", ".cache", ".env"):
        assert (rel / name).is_symlink(), name
        assert os.readlink(rel / name) == str(world.srv / "shared" / name), name
    # venv keyed by sha256(requirements.txt)[:12]
    import hashlib

    key = hashlib.sha256(STUB_FILES["requirements.txt"].encode()).hexdigest()[:12]
    assert os.readlink(rel / ".venv") == str(world.srv / "venvs" / key)
    venv = world.srv / "venvs" / key
    assert (venv / ".complete").exists()
    pth = list(venv.rglob("joblens-current.pth"))
    assert len(pth) == 1 and pth[0].read_text().strip() == str(world.srv / "current")
    assert (venv / "bin" / "joblens").stat().st_mode & stat.S_IXUSR
    assert any("-r " in line and "requirements.txt" in line for line in world.log("pip"))
    # tracked data went to shared/data (the release has a link, not a directory)
    assert (world.srv / "shared" / "data" / "seeds" / "greenhouse.txt").read_text() == "acme\n"
    # current flipped, API restarted on the new release, supa skipped (not installed)
    assert world.current() == sha
    assert not (world.srv / "current.tmp").exists()
    assert (world.fake / "restarts-joblens-api").read_text().split() == [str(rel)]
    assert "try-restart joblens-supa" in world.log("systemctl")
    assert "skipped" in r.stdout
    # units installed 0644 into the unit dir, daemon-reload, joblens-api enabled; nothing else enabled or started
    for src in (ROOT / "deploy" / "aws" / "systemd").iterdir():
        dst = world.units / src.name
        assert dst.read_text() == src.read_text(), src.name
        assert stat.S_IMODE(dst.stat().st_mode) == 0o644, src.name
    calls = world.log("systemctl")
    assert "daemon-reload" in calls
    assert [c for c in calls if c.startswith(("enable", "start", "--now"))] == ["enable joblens-api"]
    assert not [c for c in calls if "timer" in c]
    # group-readable, nothing for others, under the release and the venv
    for p in [rel, *rel.rglob("*"), venv]:
        if p.is_symlink():
            continue
        mode = stat.S_IMODE(p.stat().st_mode)
        assert mode & stat.S_IRGRP and not mode & stat.S_IRWXO, (p, oct(mode))
    # the env file is never touched; root never acted on /srv/joblens (the sudo shim refuses, exit 97)
    assert (
        world.env_file.read_bytes(),
        world.env_file.stat().st_mtime_ns,
        world.env_file.stat().st_ino,
    ) == env_before
    root_cmds = [line for line in world.log("sudo") if line.startswith("root ")]
    assert root_cmds and all("/srv/joblens" not in c for c in root_cmds)
    assert all(re.match(r"root (install -m 644 |systemctl )", c) for c in root_cmds), root_cmds
    # steps, durations and the sha are logged
    assert sha[:12] in r.stdout and re.search(r"rsync ok \(\d+s\)", r.stdout)
    summary = json.loads((world.repo / "logs" / "deploy.jsonl").read_text().splitlines()[-1])
    assert summary["sha"] == sha and summary["result"] == "ok"


def test_units_are_reinstalled_only_when_they_change(world):
    assert world.deploy().returncode == 0
    before = len([c for c in world.log("sudo") if c.startswith("root install")])
    world.commit("code only", files={"joblens/extra.py": "X = 1\n"})
    assert world.deploy().returncode == 0
    assert len([c for c in world.log("sudo") if c.startswith("root install")]) == before
    assert world.log("systemctl").count("daemon-reload") == 1
    assert world.log("systemctl").count("enable joblens-api") == 1
    unit = "deploy/aws/systemd/joblens-api.service"
    world.commit("unit change", files={unit: (world.repo / unit).read_text() + "# tweak\n"})
    assert world.deploy().returncode == 0
    installs = [c for c in world.log("sudo") if c.startswith("root install")]
    assert len(installs) == before + 1 and installs[-1].endswith("/joblens-api.service")
    assert world.log("systemctl").count("daemon-reload") == 2


def test_venv_is_reused_while_requirements_are_unchanged(world):
    a = world.git("rev-parse", "HEAD")
    assert world.deploy().returncode == 0
    b = world.commit("code only", files={"joblens/extra.py": "X = 1\n"})
    assert world.deploy().returncode == 0
    rel = world.srv / "releases"
    assert os.readlink(rel / a / ".venv") == os.readlink(rel / b / ".venv")
    assert len(world.log("python")) == 1
    c = world.commit("deps", files={"requirements.txt": "fastapi>=0.115\nhttpx>=0.27\n"})
    assert world.deploy().returncode == 0
    assert os.readlink(rel / c / ".venv") != os.readlink(rel / b / ".venv")
    assert len(world.log("python")) == 2


def test_a_half_built_venv_is_rebuilt(world):
    (world.fake / "fail-pip").write_text("")
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert world.current() is None
    assert "nothing changed" in r.stderr
    (world.fake / "fail-pip").unlink()
    r = world.deploy()
    assert r.returncode == 0, _out(r)
    assert len(world.log("python")) == 2


def _make_db(world: World, rows: int = 3) -> Path:
    db = world.srv / "shared" / "data" / "joblens.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE t (x)")
    conn.executemany("INSERT INTO t VALUES (?)", [(i,) for i in range(rows)])
    conn.commit()
    conn.close()
    return db


def test_backup_only_when_migrations_are_pending_and_2_kept(world):
    _make_db(world)
    backups = world.srv / "shared" / "backups"
    assert world.deploy().returncode == 0
    assert list(backups.iterdir()) == []
    (world.fake / "pending").write_text("[13]")
    shas = []
    for i in range(3):
        shas.append(world.commit(f"migration {i}", files={"joblens/extra.py": f"X = {i}\n"}))
        r = world.deploy()
        assert r.returncode == 0, _out(r)
        assert "pending migrations [13]" in r.stdout
        time.sleep(0.02)
    assert sorted(p.name for p in backups.iterdir()) == sorted(f"pre-{s}.db" for s in shas[1:])
    conn = sqlite3.connect(backups / f"pre-{shas[-1]}.db")
    assert conn.execute("SELECT count(*) FROM t").fetchone()[0] == 3
    conn.close()
    assert any(line.startswith("joblens ") and "migrate --dry-run" in line for line in world.log("sudo"))


def test_no_backup_without_a_database(world):
    (world.fake / "pending").write_text("[1, 2]")
    r = world.deploy()
    assert r.returncode == 0, _out(r)
    assert list((world.srv / "shared" / "backups").iterdir()) == []
    assert "no database yet" in r.stdout


def test_flip_is_atomic_and_points_at_the_new_release(world):
    a = world.git("rev-parse", "HEAD")
    assert world.deploy().returncode == 0
    b = world.commit("next", files={"joblens/extra.py": "X = 2\n"})
    assert world.deploy().returncode == 0
    link = world.srv / "current"
    assert link.is_symlink() and os.readlink(link) == str(world.srv / "releases" / b)
    assert not (world.srv / "current.tmp").exists()
    assert (world.fake / "restarts-joblens-api").read_text().split() == [
        str(world.srv / "releases" / a),
        str(world.srv / "releases" / b),
    ]
    flip = (ROOT / "deploy" / "aws" / "remote-deploy.sh").read_text()
    assert re.search(
        r'ln -sfn "[^"]+" "\$ROOT/current\.tmp"\s*&&\s*mv -T "\$ROOT/current\.tmp" "\$ROOT/current"', flip
    )


def test_redeploying_tracked_data_keeps_runtime_dead_lists(world):
    assert world.deploy().returncode == 0
    dead = world.srv / "shared" / "data" / "seeds" / "dead" / "greenhouse.tsv"
    dead.write_text(dead.read_text() + "gone\t2026-10-31\t404\n")  # ingest appends at runtime
    world.commit("seeds", files={"data/seeds/greenhouse.txt": "acme\nbeta\n"})
    assert world.deploy().returncode == 0
    assert "gone\t" in dead.read_text()
    assert (world.srv / "shared" / "data" / "seeds" / "greenhouse.txt").read_text() == "acme\nbeta\n"


# --- health gate and rollback (RB10, RB15) ------------------------------------------------------------------------


def test_failed_local_health_restores_the_previous_release(world):
    a = world.git("rev-parse", "HEAD")
    assert world.deploy().returncode == 0
    b = world.commit("healthz raises", files={"BROKEN": "x\n"})
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert "local health gate" in r.stderr and "/healthz" in r.stderr and a[:12] in r.stderr
    assert world.current() == a
    restarts = (world.fake / "restarts-joblens-api").read_text().split()
    assert [Path(p).name for p in restarts] == [a, b, a]
    assert "ROLLBACK=ok" in r.stdout
    assert world.log("cf") == [
        "cf"
    ]  # only the first deploy's: CloudFront is checked after the local gate passes
    summary = json.loads((world.repo / "logs" / "deploy.jsonl").read_text().splitlines()[-1])
    assert summary["result"] == "rolled_back" and summary["sha"] == b


@pytest.mark.parametrize("path", ["/", "/jobs/sample", "/check"])
def test_each_page_check_fails_the_gate(world, path):
    a = world.git("rev-parse", "HEAD")
    assert world.deploy().returncode == 0
    world.commit("next", files={"joblens/extra.py": "X = 3\n"})
    (world.fake / ("fail" + path.replace("/", "_"))).write_text("500")
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert f"{path}: 500" in r.stderr
    assert world.current() == a


def test_failed_cloudfront_check_rolls_back(world):
    a = world.git("rev-parse", "HEAD")
    assert world.deploy().returncode == 0
    assert world.log("cf") == ["cf"]
    world.commit("next", files={"joblens/extra.py": "X = 4\n"})
    (world.fake / "fail-cf").write_text("502")
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert "CloudFront" in r.stderr and "502" in r.stderr
    assert world.current() == a
    assert Path((world.fake / "restarts-joblens-api").read_text().split()[-1]).name == a


def test_cloudfront_check_uses_the_secret_from_the_secrets_file(world):
    (world.fake / "expected-secret").write_text("another-secret")
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert "CloudFront" in r.stderr and "403" in r.stderr


def test_first_deploy_failure_stops_the_api(world):
    world.commit("healthz raises", files={"BROKEN": "x\n"})
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert "stop joblens-api" in world.log("systemctl")
    assert not (world.fake / "active-joblens-api").exists()
    assert "stopped" in r.stderr


def test_ssh_down_fails_before_anything_changes(world):
    (world.fake / "ssh-down").write_text("")
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert world.current() is None


def test_connection_lost_after_the_flip_is_reported_as_such(world):
    (world.fake / "ssh-drop").write_text("")
    r = world.deploy()
    assert r.returncode == 1, _out(r)
    assert "after the flip" in r.stderr and "nothing changed" not in r.stderr


def test_tampered_unit_is_never_installed(world):
    assert world.deploy().returncode == 0
    sha = world.git("rev-parse", "HEAD")
    unit = world.srv / "releases" / sha / "deploy" / "aws" / "systemd" / "joblens-api.service"
    good = unit.read_text()
    unit.chmod(0o640 | stat.S_IWUSR)
    unit.write_text(good.replace("User=joblens", "User=root"))
    import hashlib

    manifest = ",".join(
        f"{p.name}={hashlib.sha256(p.read_bytes()).hexdigest()}"
        for p in sorted((ROOT / "deploy" / "aws" / "systemd").iterdir())
    )
    r = world.remote("install", sha, manifest)
    assert r.returncode == 1, _out(r)
    assert "sha256 mismatch" in _out(r)
    assert (world.units / "joblens-api.service").read_text() == good


def test_secret_never_leaks_even_when_exported(world):
    r = world.deploy(JOBLENS_VERCEL_PATH_SECRET=SECRET)
    assert r.returncode == 0, _out(r)
    for line in world.log("curl"):
        assert SECRET not in line
    assert world.log("ssh") and all(SECRET not in line for line in world.log("ssh"))
    assert SECRET not in (world.fake / "ssh-env.log").read_text()
    assert all(SECRET not in p.read_text() for p in world.fake.glob("stdin-*"))


# --- retention (RB16) ---------------------------------------------------------------------------------------------


def test_keeps_the_newest_5_releases_and_their_venvs(world):
    shas = [world.git("rev-parse", "HEAD")]
    assert world.deploy().returncode == 0
    old_venv = os.readlink(world.srv / "releases" / shas[0] / ".venv")
    for i in range(6):
        shas.append(
            world.commit(f"r{i}", files={"requirements.txt": "fastapi>=0.115\nhttpx\n", "v": f"{i}\n"})
        )
        r = world.deploy()
        assert r.returncode == 0, _out(r)
        time.sleep(0.02)
    assert world.releases() == sorted(shas[-5:])
    assert not Path(old_venv).exists()
    assert sorted(p.name for p in (world.srv / "venvs").iterdir()) == [
        Path(os.readlink(world.srv / "releases" / shas[-1] / ".venv")).name
    ]


def test_prune_never_deletes_current_or_previous(world):
    rel = world.srv / "releases"
    names = [f"{i:040x}" for i in range(1, 9)]
    now = time.time()
    for i, n in enumerate(names):
        (rel / n).mkdir()
        os.utime(rel / n, (now - 1000 + i, now - 1000 + i))
    # current is the newest; the previous target is the oldest (e.g. after a manual rollback)
    (world.srv / "current").symlink_to(rel / names[-1])
    r = world.remote("prune", names[-1], names[0])
    assert r.returncode == 0, _out(r)
    assert world.releases() == sorted([names[0], *names[-5:]])


# --- healthcheck.sh on its own -----------------------------------------------------------------------------------


def test_healthcheck_names_the_failing_check(world):
    (world.fake / "active-joblens-api").write_text("")
    rel = world.srv / "releases" / ("a" * 40)
    rel.mkdir()
    (world.srv / "current").symlink_to(rel)
    hc = ROOT / "deploy" / "aws" / "healthcheck.sh"
    r = _run(["bash", str(hc)], env=world.env, check=False)
    assert r.returncode == 0, _out(r)
    assert "/healthz 200" in r.stdout and "/jobs/sample 200" in r.stdout
    (world.fake / "fail_jobs_sample").write_text("503")
    r = _run(["bash", str(hc)], env=world.env, check=False)
    assert r.returncode == 1
    assert "FAILED_CHECK=/jobs/sample: 503" in r.stdout


def test_healthcheck_waits_for_healthz_then_gives_up(world):
    hc = ROOT / "deploy" / "aws" / "healthcheck.sh"
    t0 = time.monotonic()
    r = _run(["bash", str(hc)], env={**world.env, "JOBLENS_HEALTH_TIMEOUT": "1"}, check=False)
    assert r.returncode == 1
    assert "FAILED_CHECK=/healthz: 000" in r.stdout
    assert time.monotonic() - t0 >= 0.2
    assert len([line for line in world.log("curl") if line.endswith("/healthz")]) >= 2  # polled, then gave up


# --- make deploy ----------------------------------------------------------------------------------------------------


def test_make_deploy_calls_the_script():
    out = _run(["make", "-n", "deploy", "REF=abc123"], cwd=ROOT).stdout
    assert "scripts/deploy.sh abc123" in out
    env_clean = {k: v for k, v in os.environ.items() if k not in ("REF", "MAKEFLAGS", "MFLAGS")}
    assert _run(["make", "-n", "deploy"], cwd=ROOT, env=env_clean, check=False).returncode != 0


# --- `joblens migrate --dry-run` (RB13) --------------------------------------------------------------------------


def _dry_run(monkeypatch, capsys, db: Path) -> dict:
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    from joblens.config import get_settings

    get_settings.cache_clear()
    try:
        assert cli.main(["migrate", "--dry-run"]) == 0
    finally:
        get_settings.cache_clear()
    return json.loads(capsys.readouterr().out.strip().splitlines()[-1])


def test_migrate_dry_run_on_a_missing_db_lists_all_and_creates_nothing(tmp_path, monkeypatch, capsys):
    db = tmp_path / "data" / "j.db"
    out = _dry_run(monkeypatch, capsys, db)
    assert out["pending"] == [n for n, _, _ in available_migrations()]
    assert out["version"] == 0 and out["db"] == str(db)
    assert not db.exists() and not db.parent.exists()


def test_migrate_dry_run_on_a_current_db_lists_none(tmp_path, monkeypatch, capsys):
    db = tmp_path / "j.db"
    migrate(connect(db))
    out = _dry_run(monkeypatch, capsys, db)
    assert out["pending"] == [] and out["version"] == available_migrations()[-1][0]


def test_migrate_dry_run_applies_nothing(tmp_path, monkeypatch, capsys):
    db = tmp_path / "j.db"
    conn = connect(db)
    migrate(conn)
    last = available_migrations()[-1][0]
    conn.execute("DELETE FROM schema_migrations WHERE version = ?", (last,))
    out = _dry_run(monkeypatch, capsys, db)
    assert out["pending"] == [last]
    assert (
        conn.execute("SELECT count(*) FROM schema_migrations WHERE version = ?", (last,)).fetchone()[0] == 0
    )


def test_migrate_dry_run_on_a_db_without_schema_table(tmp_path, monkeypatch, capsys):
    db = tmp_path / "j.db"
    sqlite3.connect(db).execute("CREATE TABLE other (x)").connection.close()
    out = _dry_run(monkeypatch, capsys, db)
    assert len(out["pending"]) == len(available_migrations())
    names = {r[0] for r in sqlite3.connect(db).execute("SELECT name FROM sqlite_master")}
    assert names == {"other"}


# --- RB20: no unit runs as root; joblens may only restart the API ------------------------------------------------


def test_no_aws_service_unit_runs_as_root():
    for unit in sorted((ROOT / "deploy" / "aws" / "systemd").glob("*.service")):
        users = re.findall(r"^User=(.*)$", unit.read_text(), re.M)
        assert users == ["joblens"], (unit.name, users)


def test_uptime_unit_keeps_sudo_usable():
    text = (ROOT / "deploy" / "aws" / "systemd" / "joblens-uptime.service").read_text()
    assert not re.search(r"^NoNewPrivileges=", text, re.M)


def _sudoers_lines() -> list[str]:
    text = (ROOT / "deploy" / "aws" / "bootstrap.sh").read_text()
    blocks = re.findall(r"cat > (/etc/sudoers\.d/\S+) <<'EOF'\n(.*?)\nEOF\n", text, re.S)
    assert [b[0] for b in blocks] == ["/etc/sudoers.d/90-joblens.new"]
    assert {path.removesuffix(".new") for path in re.findall(r"/etc/sudoers[\w./-]*", text)} == {
        "/etc/sudoers.d/90-joblens"
    }  # no other sudoers file is written
    return [line for line in blocks[0][1].splitlines() if line.strip() and not line.startswith("#")]


def test_bootstrap_sudoers_grants_joblens_only_the_api_restart():
    lines = _sudoers_lines()
    joblens = [line for line in lines if re.match(r"^\s*%?joblens\b", line)]
    assert len(joblens) == 1, joblens
    who, rest = joblens[0].split(None, 1)
    assert who == "joblens"
    m = re.fullmatch(r"ALL=\(root\) NOPASSWD: (.*)", rest.strip())
    assert m, rest
    assert sorted(c.strip() for c in m.group(1).split(",")) == [
        "/usr/bin/systemctl restart joblens-api",
        "/usr/bin/systemctl restart joblens-api.service",
    ]
    assert all(
        "joblens ALL" not in line
        for line in lines
        if line is not joblens[0] and not line.startswith("ubuntu")
    )
    bootstrap = (ROOT / "deploy" / "aws" / "bootstrap.sh").read_text()
    assert "visudo -cqf /etc/sudoers.d/90-joblens.new" in bootstrap


# --- B5 fix (RB23): bootstrap.sh is safe to re-run on the live host ------------------------------------------------

BOOTSTRAP = ROOT / "deploy" / "aws" / "bootstrap.sh"
LAYOUT_DIRS = [
    "",
    "releases",
    "venvs",
    "shared",
    *(f"shared/{n}" for n in ("data", "models", "logs", ".cache", "backups")),
]
# commands the layout / sudoers sections must never run (they belong to other sections, or are recursive tools)
OTHER_SECTION_CMDS = [
    "apt-get", "dpkg", "fallocate", "mkswap", "swapon", "sysctl", "systemctl", "timedatectl", "find", "xargs",
]  # fmt: skip
BOOTSTRAP_SHIMS = {
    "chown": r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_DIR/chown.log"
for a in "$@"; do case $a in -R|--recursive|-*R*) echo "fake chown: recursive" >&2; exit 96;; esac; done
""",
    "id": r"""#!/bin/bash
case "$*" in
  joblens) exit 0;;
  "-nG ubuntu") echo "ubuntu adm sudo joblens";;
  *) exec /usr/bin/id "$@";;
esac
""",
    "visudo": r"""#!/bin/bash
printf '%s\n' "$*" >> "$FAKE_DIR/visudo.log"
[ ! -f "$FAKE_DIR/visudo-bad" ]
""",
    **{c: '#!/bin/bash\nprintf "%s\\n" "$(basename "$0") $*" >> "$FAKE_DIR/calls.log"\n' for c in [
        "useradd", "usermod", *OTHER_SECTION_CMDS]},
}  # fmt: skip


class BootstrapHost:
    """A copy of bootstrap.sh whose /srv/joblens and /etc/sudoers.d point into tmp, with shims for root-only tools."""

    def __init__(self, tmp: Path):
        self.fake = tmp / "fake"
        self.bin = self.fake / "bin"
        self.bin.mkdir(parents=True)
        self.root = tmp / "srv" / "joblens"
        self.root.parent.mkdir(parents=True)
        self.sudoers = tmp / "etc" / "sudoers.d"
        self.sudoers.mkdir(parents=True)
        for name, body in BOOTSTRAP_SHIMS.items():
            (self.bin / name).write_text(body)
            (self.bin / name).chmod(0o755)
        text = BOOTSTRAP.read_text()
        assert "/srv/joblens" in text and "/etc/sudoers.d" in text
        self.script = tmp / "bootstrap.sh"
        self.script.write_text(
            text.replace("/srv/joblens", str(self.root)).replace("/etc/sudoers.d", str(self.sudoers))
        )

    def run(self, *args: str) -> subprocess.CompletedProcess:
        env = {**os.environ, "PATH": f"{self.bin}:{os.environ['PATH']}", "FAKE_DIR": str(self.fake)}
        return _run(["bash", str(self.script), *args], env=env, check=False)

    def log(self, name: str) -> list[str]:
        p = self.fake / name
        return p.read_text().splitlines() if p.exists() else []

    def make_live_tree(self) -> dict[str, Path]:
        """What a deployed host holds: env file, releases, venvs, DB, backups, `current`."""
        for d in LAYOUT_DIRS:
            (self.root / d).mkdir(parents=True, exist_ok=True)
            (self.root / d).chmod(0o2770)
        files = {
            "env": (self.root / "shared" / ".env", 0o600),
            "release_file": (self.root / "releases" / ("a" * 40) / "joblens" / "main.py", 0o640),
            "venv_python": (self.root / "venvs" / "0123456789ab" / "bin" / "python", 0o755),
            "db": (self.root / "shared" / "data" / "joblens.db", 0o640),
            "backup": (self.root / "shared" / "backups" / f"pre-{'b' * 40}.db", 0o640),
            "log": (self.root / "shared" / "logs" / "app.log", 0o640),
        }
        for path, mode in files.values():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(f"contents of {path.name}\n")
            path.chmod(mode)
        (self.root / "releases" / ("a" * 40)).chmod(0o2750)
        (self.root / "releases" / ("a" * 40) / "joblens").chmod(0o2750)
        (self.root / "venvs" / "0123456789ab").chmod(0o2750)
        (self.root / "current").symlink_to(self.root / "releases" / ("a" * 40))
        return {k: v[0] for k, v in files.items()}

    def snapshot(self, skip: set[Path]) -> dict[str, tuple]:
        out = {}
        for p in sorted(self.root.rglob("*")):
            if p in skip:
                continue
            st = p.lstat()
            out[str(p.relative_to(self.root))] = (st.st_mode, st.st_uid, st.st_gid, st.st_ino, st.st_mtime_ns)
        return out


def test_bootstrap_never_recurses_over_the_tree():
    code = "\n".join(line for line in BOOTSTRAP.read_text().splitlines() if not line.lstrip().startswith("#"))
    assert not re.search(r"\bch(own|mod|grp)\b[^\n;|&]*\s(-R|--recursive|-\w*R)\b", code), (
        "recursive chown/chmod"
    )
    assert not re.search(r"\b(find|xargs)\b", code), "find/xargs could walk the live tree"
    assert not re.search(r"\bsetfacl\b", code)


def test_bootstrap_rerun_on_a_live_tree_touches_only_the_layout_dirs(tmp_path):
    host = BootstrapHost(tmp_path)
    files = host.make_live_tree()
    dirs = {host.root / d if d else host.root for d in LAYOUT_DIRS}
    before = host.snapshot(skip=dirs)
    for _ in range(2):  # idempotent: a second run behaves the same
        r = host.run("layout")
        assert r.returncode == 0, r.stderr
        assert "no changes" in r.stdout, r.stdout
    assert host.snapshot(skip=dirs) == before  # .env (0600), releases/*, venvs/*, DB, backups, logs untouched
    assert stat.S_IMODE(files["env"].stat().st_mode) == 0o600
    for d in dirs:
        assert stat.S_IMODE(d.stat().st_mode) == 0o2770, d
    chowned = host.log("chown.log")
    assert len(chowned) == 2  # one non-recursive call per run, naming exactly the layout dirs
    for line in chowned:
        flag, owner, *paths = line.split()
        assert (flag, owner) == ("-h", "joblens:joblens")
        assert sorted(paths) == sorted(str(d) for d in dirs)
    assert host.log("calls.log") == []  # no useradd/usermod (already done), nothing from other sections


def test_bootstrap_layout_on_a_fresh_host_creates_the_dirs(tmp_path):
    host = BootstrapHost(tmp_path)
    r = host.run("layout")
    assert r.returncode == 0, r.stderr
    for d in LAYOUT_DIRS:
        p = host.root / d if d else host.root
        assert p.is_dir() and stat.S_IMODE(p.stat().st_mode) == 0o2770, p
        assert f"changed: mkdir {p}" in r.stdout
    assert not (host.root / "shared" / ".env").exists()  # the env push creates it, never the bootstrap
    assert host.run("layout").stdout.strip() == "no changes"


def test_bootstrap_refuses_a_symlinked_layout_dir(tmp_path):
    host = BootstrapHost(tmp_path)
    host.make_live_tree()
    target = tmp_path / "elsewhere"
    target.mkdir()
    target.chmod(0o700)
    logs = host.root / "shared" / "logs"
    shutil.rmtree(logs)
    logs.symlink_to(target)  # e.g. the app user swapped its own dir for a link to a root-owned one
    r = host.run("layout")
    assert r.returncode != 0
    assert "symlink" in r.stderr and str(logs) in r.stderr
    assert host.log("chown.log") == []
    assert stat.S_IMODE(target.stat().st_mode) == 0o700


def test_bootstrap_sudoers_section_installs_only_the_sudoers_file(tmp_path):
    host = BootstrapHost(tmp_path)
    r = host.run("sudoers")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "changed: sudoers"
    installed = host.sudoers / "90-joblens"
    assert stat.S_IMODE(installed.stat().st_mode) == 0o440
    assert [line for line in installed.read_text().splitlines() if line] == _sudoers_lines()
    assert host.log("visudo.log") == [f"-cqf {host.sudoers}/90-joblens.new"]
    assert sorted(p.name for p in host.sudoers.iterdir()) == ["90-joblens"]
    assert not host.root.exists()  # nothing else ran: no layout, no packages, swap, sysctl, journald, time
    assert host.log("calls.log") == [] and host.log("chown.log") == []
    assert host.run("sudoers").stdout.strip() == "no changes"


def test_bootstrap_sudoers_section_keeps_the_old_file_when_visudo_rejects(tmp_path):
    host = BootstrapHost(tmp_path)
    (host.sudoers / "90-joblens").write_text("previous\n")
    (host.fake / "visudo-bad").touch()
    r = host.run("sudoers")
    assert r.returncode == 1
    assert "sudoers file invalid" in r.stderr
    assert sorted(p.name for p in host.sudoers.iterdir()) == ["90-joblens"]
    assert (host.sudoers / "90-joblens").read_text() == "previous\n"


def test_bootstrap_rejects_an_unknown_section(tmp_path):
    host = BootstrapHost(tmp_path)
    r = host.run("everything")
    assert r.returncode == 2
    assert "usage" in r.stderr.lower()
    assert not host.root.exists() and host.log("calls.log") == [] and host.log("visudo.log") == []
