"""B11 cutover helpers kept in the repo (deploy/aws/ops/) and the runbook's ordering rules (fix round 1).

- backup.sh: consistent online SQLite backup; QUICK_CHECK=0 skips the quick_check (run on EC2 instead).
- copy_back_users.py: rollback helper. EC2 is authoritative for signed-in user data written after the cutover; the
  script copies those tables from an EC2 snapshot into the Oracle DB (dry run by default).
- docs/cutover-runbook.md: page-cache warm before the EC2 API starts (B11-R1), retried checks, the copy-back inside
  the rollback block before read-only goes off, timers disabled, no scratch-path dependency.
"""

from __future__ import annotations

import os
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

from joblens import db

ROOT = Path(__file__).resolve().parents[1]
OPS = ROOT / "deploy" / "aws" / "ops"
RUNBOOK = ROOT / "docs" / "cutover-runbook.md"


# --- backup.sh ----------------------------------------------------------------------------------------------------


def _make_db(path: Path) -> sqlite3.Connection:
    conn = db.connect(path)
    db.migrate(conn)
    return conn


def _job(conn, fp: str, jid: int | None = None, owner: int | None = None) -> int:
    cur = conn.execute(
        "INSERT INTO jobs(id, fingerprint, title, company_name, owner_user_id) VALUES (?, ?, 'T', 'C', ?)",
        (jid, fp, owner),
    )
    return cur.lastrowid


def _backup(tmp_path, quick_check: str) -> subprocess.CompletedProcess:
    jl = tmp_path / "jl"
    conn = _make_db(jl / "data" / "joblens.db")
    _job(conn, "fp-1")
    conn.close()
    env = {**os.environ, "JOBLENS_DIR": str(jl), "PY": sys.executable, "QUICK_CHECK": quick_check}
    return subprocess.run(
        ["bash", str(OPS / "backup.sh"), str(tmp_path / "out.db")], env=env, capture_output=True, text=True
    )


def test_backup_sh_makes_a_consistent_copy_with_quick_check(tmp_path):
    r = _backup(tmp_path, "1")
    assert r.returncode == 0, r.stderr
    assert "quick_check: ok" in r.stdout and "jobs: 1" in r.stdout
    c = sqlite3.connect(tmp_path / "out.db")
    assert c.execute("select count(*) from jobs").fetchone()[0] == 1
    assert c.execute("pragma journal_mode").fetchone()[0] == "delete"


def test_backup_sh_skips_quick_check_when_asked(tmp_path):
    r = _backup(tmp_path, "0")
    assert r.returncode == 0, r.stderr
    assert "quick_check" not in r.stdout.replace("quick_check skipped", "")
    assert "jobs: 1" in r.stdout and (tmp_path / "out.db").exists()


def test_copy_to_ec2_sh_has_a_no_start_mode_and_no_scratch_dependency():
    text = (OPS / "copy_to_ec2.sh").read_text()
    assert "--no-start" in text
    assert ".superpowers" not in text and ".superpowers" not in (OPS / "backup.sh").read_text()
    r = subprocess.run(["bash", "-n", str(OPS / "copy_to_ec2.sh")], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# --- copy_back_users.py -------------------------------------------------------------------------------------------


CUT = "2026-11-04T08:00:00Z"  # fictional cutover (Oracle read-only from here)
BEFORE, AFTER = "2026-11-03T12:00:00Z", "2026-11-05T09:30:00Z"


def _pin_times(conn, at: str) -> None:
    """Set every created/updated timestamp of the user tables (the fixture's rows were stamped 'now')."""
    for table, cols in (
        ("users", ("created_at",)),
        ("sessions", ("created_at",)),
        ("saved_jobs", ("updated_at",)),
    ):
        for col in cols:
            conn.execute(f"UPDATE {table} SET {col} = ?", (at,))
    conn.commit()


def _copy_back(src: Path, dst: Path, *extra: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(OPS / "copy_back_users.py"), "--from", str(src), "--to", str(dst), *extra],
        capture_output=True,
        text=True,
    )


@pytest.fixture
def cutover(tmp_path):
    """Oracle DB at cutover (one signed-in user, a guest) and the EC2 DB after a week of use."""
    oracle = tmp_path / "oracle.db"
    o = _make_db(oracle)
    j1 = _job(o, "fp-1")
    o.execute("INSERT INTO users(id, email) VALUES (1, 'old@example.test')")
    o.execute("INSERT INTO users(id, email) VALUES (2, 'gone@example.test')")
    o.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('s-old', 1, '2099-01-01')")
    o.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('s-guest', NULL, '2099-01-01')")
    o.execute("INSERT INTO saved_jobs(user_id, job_id, status) VALUES (1, ?, 'saved')", (j1,))
    o.execute("INSERT INTO saved_jobs(session_id, job_id, status) VALUES ('s-guest', ?, 'saved')", (j1,))
    _pin_times(o, BEFORE)
    o.close()
    ec2 = tmp_path / "ec2.db"
    sqlite3.connect(oracle).backup(e := sqlite3.connect(ec2))
    e.close()
    e = db.connect(ec2)
    e.execute("DELETE FROM users WHERE id = 2")  # delete-my-data on EC2
    e.execute("UPDATE saved_jobs SET status = 'applied' WHERE user_id = 1")
    j2 = _job(e, "fp-new-ingested")  # ingested on EC2 after the cutover
    e.execute("INSERT INTO users(id, email) VALUES (3, 'new@example.test')")
    j3 = _job(e, "fp-private", owner=3)
    e.execute("INSERT INTO identities(provider, subject, user_id) VALUES ('google', 'sub-3', 3)")
    e.execute("INSERT INTO sessions(id, user_id, expires_at) VALUES ('s-new', 3, '2099-01-01')")
    e.execute("INSERT INTO saved_jobs(user_id, job_id, status) VALUES (3, ?, 'interview')", (j2,))
    e.execute("INSERT INTO user_jobs(user_id, job_id, via) VALUES (3, ?, 'paste')", (j3,))
    e.execute(
        "INSERT INTO profiles(user_id, session_id, resume_sha256, profile_json, parser) VALUES (3, 's-new', 'h', '{}', 'rules')"
    )
    e.close()
    return oracle, ec2


def test_copy_back_dry_run_changes_nothing(cutover):
    oracle, ec2 = cutover
    before = oracle.read_bytes()
    r = _copy_back(ec2, oracle)
    assert r.returncode == 0, r.stderr
    assert "dry run" in r.stdout.lower()
    assert oracle.read_bytes() == before


def test_copy_back_apply_makes_oracle_match_ec2_for_signed_in_users(cutover):
    oracle, ec2 = cutover
    r = _copy_back(ec2, oracle, "--apply", "--cutover-at", CUT)
    assert r.returncode == 0, r.stdout + r.stderr
    o = sqlite3.connect(oracle)
    assert sorted(x[0] for x in o.execute("select id from users where id > 0")) == [1, 3]
    assert o.execute("select status from saved_jobs where user_id = 1").fetchone()[0] == "applied"
    assert o.execute("select count(*) from saved_jobs where user_id = 3").fetchone()[0] == 1
    assert o.execute("select count(*) from user_jobs where user_id = 3").fetchone()[0] == 1
    assert o.execute("select count(*) from identities where user_id = 3").fetchone()[0] == 1
    assert o.execute("select count(*) from profiles where user_id = 3").fetchone()[0] == 1
    assert o.execute("select count(*) from sessions where id = 's-new'").fetchone()[0] == 1
    # the jobs those rows point at came along; the guest row was left alone
    assert (
        o.execute(
            "select count(*) from jobs where fingerprint in ('fp-new-ingested', 'fp-private')"
        ).fetchone()[0]
        == 2
    )
    assert o.execute("select owner_user_id from jobs where fingerprint = 'fp-private'").fetchone()[0] == 3
    assert o.execute("select count(*) from saved_jobs where session_id = 's-guest'").fetchone()[0] == 1
    assert o.execute("pragma foreign_key_check").fetchall() == []
    assert o.execute("pragma integrity_check").fetchone()[0] == "ok"


def test_copy_back_is_idempotent(cutover):
    oracle, ec2 = cutover
    assert _copy_back(ec2, oracle, "--apply", "--cutover-at", CUT).returncode == 0
    r = _copy_back(ec2, oracle, "--apply", "--cutover-at", CUT)
    assert r.returncode == 0, r.stdout + r.stderr
    o = sqlite3.connect(oracle)
    assert o.execute("select count(*) from saved_jobs where user_id is not null").fetchone()[0] == 2


def test_copy_back_refuses_a_schema_mismatch(cutover):
    oracle, ec2 = cutover
    e = sqlite3.connect(ec2)
    e.execute("INSERT INTO schema_migrations(version, name) VALUES (9999, 'future')")
    e.commit()
    e.close()
    before = oracle.read_bytes()
    r = _copy_back(ec2, oracle, "--apply", "--cutover-at", CUT)
    assert r.returncode == 2
    assert oracle.read_bytes() == before


def test_copy_back_apply_requires_the_cutover_timestamp(cutover):
    oracle, ec2 = cutover
    before = oracle.read_bytes()
    r = _copy_back(ec2, oracle, "--apply")
    assert r.returncode == 2
    assert "--cutover-at" in r.stdout + r.stderr
    assert oracle.read_bytes() == before


def test_copy_back_refuses_a_bad_cutover_timestamp(cutover):
    oracle, ec2 = cutover
    r = _copy_back(ec2, oracle, "--apply", "--cutover-at", "next tuesday")
    assert r.returncode == 2


def _oracle_written_after_cutover(oracle: Path) -> None:
    """Fictional writes on a writable Oracle after the cutover: a new user (its id collides with EC2's user 3) and an
    edited save of the old user."""
    o = sqlite3.connect(oracle)
    o.execute("INSERT INTO users(id, email, created_at) VALUES (3, 'oracle-gap@example.test', ?)", (AFTER,))
    o.execute("UPDATE saved_jobs SET status = 'interview', updated_at = ? WHERE user_id = 1", (AFTER,))
    o.commit()
    o.close()


def test_copy_back_refuses_apply_when_oracle_has_user_rows_after_the_cutover(cutover):
    oracle, ec2 = cutover
    _oracle_written_after_cutover(oracle)
    before = oracle.read_bytes()
    r = _copy_back(ec2, oracle, "--apply", "--cutover-at", CUT)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "refused" in r.stdout.lower()
    assert "users=1" in r.stdout and "saved_jobs=1" in r.stdout
    assert "oracle-gap@example.test" not in r.stdout + r.stderr  # counts only, never row contents
    assert oracle.read_bytes() == before


def test_copy_back_dry_run_reports_oracle_rows_after_the_cutover(cutover):
    oracle, ec2 = cutover
    _oracle_written_after_cutover(oracle)
    before = oracle.read_bytes()
    r = _copy_back(ec2, oracle, "--cutover-at", "2026-11-04T13:30:00+05:30")  # same instant as CUT, IST
    assert r.returncode == 0, r.stdout + r.stderr
    assert "after the cutover" in r.stdout and "users=1" in r.stdout and "saved_jobs=1" in r.stdout
    assert "dry run" in r.stdout.lower()
    assert oracle.read_bytes() == before


def test_copy_back_ignores_visit_bookkeeping_after_the_cutover(cutover):
    """Read-only Oracle still notes visits (users.last_seen_at, session renewals): that is no user data."""
    oracle, ec2 = cutover
    o = sqlite3.connect(oracle)
    o.execute("UPDATE users SET last_seen_at = ?, prev_seen_at = ? WHERE id = 1", (AFTER, AFTER))
    o.execute("UPDATE sessions SET expires_at = '2099-02-01T00:00:00Z' WHERE id = 's-old'")
    o.commit()
    o.close()
    r = _copy_back(ec2, oracle, "--apply", "--cutover-at", CUT)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "applied: committed" in r.stdout


# --- runbook ordering -----------------------------------------------------------------------------------------------


def _section(text: str, heading: str) -> str:
    start = text.index(heading)
    nxt = text.find("\n## ", start + len(heading))
    return text[start : nxt if nxt != -1 else len(text)]


def test_runbook_warms_the_page_cache_before_the_ec2_api_starts_and_retries_checks():
    text = RUNBOOK.read_text()
    start = _section(text, "## Start EC2 units")
    warm = start.index("cat $SH/data/joblens.db > /dev/null")
    assert warm < start.index("enable --now joblens-api")
    assert "B11-R1" in start
    assert re.search(r"for i in \$\(seq 1 10\)", start) and "sleep 15" in start
    verify = _section(text, "## Verify")
    assert "seq 1 10" in verify  # public checks retried too
    assert "retry" in text.lower()


def test_runbook_rollback_copies_user_tables_back_before_read_only_off_and_timers():
    rb = _section(RUNBOOK.read_text(), "## Rollback")
    copy = rb.index(".venv/bin/python deploy/aws/ops/copy_back_users.py")
    assert (
        rb.index("ssh joblens-prod 'sudo systemctl disable --now joblens-api") < copy
    )  # EC2 API stopped first
    assert rb.index(".backup") < copy  # consistent EC2 snapshot
    assert copy < rb.index("sed -i '/^JOBLENS_READ_ONLY=/d'")
    assert copy < rb.index("enable --now joblens-proxy-sync.timer")


def test_runbook_is_self_contained_and_disables_oracle_timers():
    text = RUNBOOK.read_text()
    assert ".superpowers" not in text
    assert "deploy/aws/ops/backup.sh" in text and "deploy/aws/ops/copy_to_ec2.sh" in text
    green = _section(text, "## Verify").replace("\\\n", " ")  # join continued shell lines
    disable = [ln for ln in green.splitlines() if "disable --now" in ln]
    assert len(disable) == 1
    for unit in (
        "joblens-tunnel",
        "joblens-api",
        "joblens-ingest@*.timer",
        "joblens-embed.timer",
        "joblens-purge.timer",
    ):
        assert unit in disable[0]
    assert "JOBLENS_READ_ONLY=/d" not in green  # Oracle stays read-only for the whole rollback window
    assert "privacy" in _section(text, "## After the cutover").lower()


def _commands(block: str) -> list[str]:
    """The shell commands of a section's ```bash block: continued lines joined, blanks and comments dropped."""
    body = block.split("```bash", 1)[1].split("```", 1)[0].replace("\\\n", " ")
    return [ln.strip() for ln in body.splitlines() if ln.strip() and not ln.strip().startswith("#")]


def test_runbook_rollback_puts_oracle_read_only_first_and_clears_it_only_after_the_copy_back():
    rb = _section(RUNBOOK.read_text(), "## Rollback")
    cmds = _commands(rb)
    first = cmds[0]
    assert "JOBLENS_READ_ONLY=1" in first and ".env" in first  # step 1 re-asserts read-only on Oracle
    joined = "\n".join(cmds)

    def at(needle: str) -> int:
        assert needle in joined, needle
        return joined.index(needle)

    restart = at("sudo systemctl restart joblens-api")
    oracle = at("point-vercel --oracle")
    assert restart < at("joblens-tunnel") < oracle  # read-only API is up before any public traffic
    post_503 = [i for i, c in enumerate(cmds) if "-X POST" in c and "503" in c]
    assert post_503 and joined.index(cmds[post_503[0]]) < oracle  # read-only proven before Vercel points back
    assert any("-X POST" in c and "getjoblens.vercel.app" in c and "503" in c for c in cmds)
    applies = [c for c in cmds if "copy_back_users.py" in c and "--apply" in c]
    assert len(applies) == 1 and "--cutover-at" in applies[0]
    apply = joined.index(applies[0])
    assert at("copy_back_users.py") < apply  # dry run first
    off = [i for i, c in enumerate(cmds) if "JOBLENS_READ_ONLY=/d" in c]
    assert len(off) == 1 and joined.index(cmds[off[0]]) > apply  # read-only OFF only after the copy-back
    assert joined.index("enable --now joblens-proxy-sync.timer") > apply


def test_runbook_keeps_oracle_read_only_for_the_rollback_window_and_records_the_cutover_time():
    text = RUNBOOK.read_text()
    assert "JOBLENS_READ_ONLY=/d" not in text.split("## Rollback", 1)[0]  # never cleared before a rollback
    green = _section(text, "## Verify").lower()
    assert "stays read-only" in green and "7 days" in green and "timers" in green
    t0 = _commands(_section(text, "## T-0"))
    rec = [i for i, c in enumerate(t0) if "cutover-at" in c and "date -u" in c]
    assert rec and rec[0] > [i for i, c in enumerate(t0) if "restart joblens-api" in c][0]
