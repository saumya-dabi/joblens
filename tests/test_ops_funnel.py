"""Funnel report over the API's journald lines (joblens/ops/funnel.py): synthetic lines only, nothing from prod."""

from __future__ import annotations

import io
import json
import subprocess
import sys
from pathlib import Path

from joblens.ops import funnel


def req(ts: str, ip: str, method: str, path: str, status: int) -> str:
    return json.dumps(
        {
            "ts": f"{ts}.123Z",
            "level": "info",
            "logger": "joblens.main",
            "msg": "request",
            "method": method,
            "path": path,
            "status": status,
            "ms": 3.2,
            "request_id": "abc",
            "client_ip": ip,
        }
    )


def app(ts: str, msg: str, **fields) -> str:
    return json.dumps({"ts": f"{ts}.456Z", "level": "info", "logger": "joblens.x", "msg": msg, **fields})


D1 = "2026-11-02T10:00:00"  # Monday, ISO week 2026-W45
D2 = "2026-11-03T23:59:59"  # Tuesday, same week
D3 = "2026-11-09T00:00:01"  # Monday, ISO week 2026-W46
D0 = "2026-11-01T08:00:00"  # only excluded traffic: no row

LINES = [
    # day 0: nothing that counts
    req(D0, "8.8.8.8", "GET", "/healthz", 200),
    req(D0, "127.0.0.1", "GET", "/", 200),
    req(D0, "8.8.8.8", "GET", "/static/app.css", 200),
    req(D0, "8.8.8.8", "GET", "/og/home.png", 200),
    # day 1
    req(D1, "1.1.1.1", "GET", "/", 200),
    req(D1, "1.1.1.1", "GET", "/", 200),  # duplicate IP
    req(D1, "2.2.2.2", "GET", "/", 200),
    req(D1, "127.0.0.1", "GET", "/", 200),  # local
    req(D1, "127.0.0.53", "GET", "/start", 200),  # local
    req(D1, "9.9.9.9", "GET", "/", 200),  # --exclude-ip
    req(D1, "9.9.9.9", "POST", "/start", 303),  # --exclude-ip
    req(D1, "1.1.1.1", "GET", "/static/app.css", 200),
    req(D1, "1.1.1.1", "GET", "/start", 200),
    req(D1, "1.1.1.1", "POST", "/start", 303),
    req(D1, "2.2.2.2", "POST", "/api/profile", 201),
    req(D1, "3.3.3.3", "POST", "/start", 400),  # failed upload
    req(D1, "1.1.1.1", "GET", "/p/abc/feed", 200),
    req(D1, "1.1.1.1", "GET", "/p/abc/feed", 200),
    req(D1, "2.2.2.2", "GET", "/p/def/feed", 404),
    req(D1, "2.2.2.2", "GET", "/p/def/feed/rows", 200),  # not the feed page
    app(D1, "deep check auto-started", profile_id="abc"),
    app(D1, "deep check auto-started", profile_id="abc"),
    app(D1, "rerank job finished", profile_id="abc", status="done", jobs=10, llm=10),
    app(D1, "rerank job finished", profile_id="def", status="fallback", jobs=10, llm=0),
    app(D1, "fit report finished", report="r1", score=71),
    # junk
    "not json at all",
    "{broken",
    "[1, 2, 3]",
    "null",
    json.dumps({"msg": "request", "path": "/"}),
    json.dumps(
        {
            "ts": "garbage",
            "msg": "request",
            "method": "GET",
            "path": "/",
            "status": 200,
            "client_ip": "7.7.7.7",
        }
    ),
    json.dumps({"ts": None, "msg": "fit report finished"}),
    app(D1, "rerank job finished", profile_id="zzz", llm="lots"),  # bad llm: not an AI deep check
    "",
    # day 2
    req(D2, "4.4.4.4", "GET", "/check", 200),
    req(D2, "4.4.4.4", "POST", "/check", 303),
    req(D2, "5.5.5.5", "POST", "/check", 200),  # form error: not submitted
    req(D2, "4.4.4.4", "GET", "/jobs/sample", 200),
    req(D2, "5.5.5.5", "GET", "/demo", 200),
    req(D2, "4.4.4.4", "GET", "/auth/login/google", 302),
    req(D2, "5.5.5.5", "GET", "/auth/login/github", 302),
    req(D2, "4.4.4.4", "GET", "/auth/callback/google", 303),
    req(D2, "5.5.5.5", "GET", "/auth/callback/github", 400),  # failed sign-in
    req(D2, "4.4.4.4", "POST", "/saved/42", 200),
    req(D2, "5.5.5.5", "POST", "/saved/43", 303),
    req(D2, "6.6.6.6", "POST", "/saved/44", 403),
    app(D2, "fit report finished", report="r2"),
    app(D2, "fit report finished", report="r3"),
    app(D2, "rerank job finished", profile_id="ghi", status="partial", jobs=10, llm=3),
    # day 3
    req(D3, "6.6.6.6", "GET", "/", 200),
    app(D3, "rerank job finished", profile_id="abc", status="done", jobs=10, llm=5),
    app(D3, "fit report finished", report="r4"),
]

ZERO = {k: 0 for k in funnel.COLUMNS}
DAY1 = {**ZERO, "landing": 2, "upload_page": 1, "resume_uploaded": 2, "feed_viewed": 1}
DAY1 |= {"deep_auto": 1, "deep_ai": 1, "fit_reports": 1}
DAY2 = {**ZERO, "check_page": 1, "sample_feed": 1, "demo": 1, "jd_check_submitted": 1}
DAY2 |= {"signin_started": 2, "signin_completed": 1, "save": 2, "deep_ai": 1, "fit_reports": 2}
DAY3 = {**ZERO, "landing": 1, "deep_ai": 1, "fit_reports": 1}


def run(*args: str, lines=LINES) -> tuple[int, str]:
    out = io.StringIO()
    code = funnel.main(list(args), stdin=io.StringIO("\n".join(lines) + "\n"), stdout=out)
    return code, out.getvalue()


def test_columns_follow_the_brief_order():
    assert funnel.COLUMNS == [
        "landing",
        "check_page",
        "sample_feed",
        "demo",
        "upload_page",
        "resume_uploaded",
        "feed_viewed",
        "jd_check_submitted",
        "signin_started",
        "signin_completed",
        "save",
        "deep_auto",
        "deep_ai",
        "fit_reports",
    ]


def test_per_day_distinct_ips_and_app_counts():
    data = funnel.build(LINES, exclude_ips={"9.9.9.9"})
    assert [d["day"] for d in data["days"]] == ["2026-11-02", "2026-11-03", "2026-11-09"]
    by_day = {d["day"]: {k: d[k] for k in funnel.COLUMNS} for d in data["days"]}
    assert by_day["2026-11-02"] == DAY1
    assert by_day["2026-11-03"] == DAY2
    assert by_day["2026-11-09"] == DAY3


def test_exclude_ip_is_honoured_only_when_given():
    data = funnel.build(LINES)
    day1 = next(d for d in data["days"] if d["day"] == "2026-11-02")
    assert day1["landing"] == 3
    assert day1["resume_uploaded"] == 3


def test_weekly_activated_line():
    data = funnel.build(LINES, exclude_ips={"9.9.9.9"})
    assert data["weeks"] == [
        {"week": "2026-W45", "ai_deep_check_profiles": 2, "fit_reports": 3, "activated_approx": 5},
        {"week": "2026-W46", "ai_deep_check_profiles": 1, "fit_reports": 1, "activated_approx": 2},
    ]


def test_text_output_is_a_table_plus_week_lines():
    code, out = run("--exclude-ip", "9.9.9.9")
    assert code == 0
    lines = out.splitlines()
    header = lines[0].split()
    assert header == ["day", *funnel.COLUMNS]
    rows = [ln.split() for ln in lines if ln.startswith("2026-11-")]
    assert rows[0] == ["2026-11-02", *(str(DAY1[k]) for k in funnel.COLUMNS)]
    assert rows[1] == ["2026-11-03", *(str(DAY2[k]) for k in funnel.COLUMNS)]
    assert rows[2] == ["2026-11-09", *(str(DAY3[k]) for k in funnel.COLUMNS)]
    assert (
        "2026-W45 Activated (approx.): 5 (2 profiles with an AI deep check + 3 fit reports finished)" in lines
    )
    assert (
        "2026-W46 Activated (approx.): 2 (1 profiles with an AI deep check + 1 fit reports finished)" in lines
    )
    assert "2026-11-01" not in out


def test_since_drops_earlier_days():
    data = funnel.build(LINES, exclude_ips={"9.9.9.9"}, since="2026-11-03")
    assert [d["day"] for d in data["days"]] == ["2026-11-03", "2026-11-09"]
    assert data["weeks"][0] == {
        "week": "2026-W45",
        "ai_deep_check_profiles": 1,
        "fit_reports": 2,
        "activated_approx": 3,
    }
    code, out = run("--since", "2026-11-09")
    assert code == 0
    assert "2026-11-02" not in out and "2026-11-03" not in out and "2026-11-09" in out


def test_exclude_ip_accepts_several_values_and_repeats():
    _, out = run("--json", "--exclude-ip", "9.9.9.9", "1.1.1.1", "--exclude-ip", "2.2.2.2")
    day1 = json.loads(out)["days"][0]
    assert day1["day"] == "2026-11-02"
    assert day1["landing"] == 0 and day1["resume_uploaded"] == 0 and day1["feed_viewed"] == 0
    assert day1["deep_auto"] == 1  # app lines carry no IP


def test_json_round_trips():
    code, out = run("--json", "--exclude-ip", "9.9.9.9")
    assert code == 0
    parsed = json.loads(out)
    assert parsed == json.loads(json.dumps(funnel.build(LINES, exclude_ips={"9.9.9.9"})))
    assert parsed["columns"] == funnel.COLUMNS


def test_empty_and_garbage_input_never_raises():
    code, out = run(lines=["", "garbage", "{", "\x00\x01"])
    assert code == 0
    assert out.splitlines()[0].split()[0] == "day"
    code, out = run("--json", lines=[])
    assert json.loads(out) == {"columns": funnel.COLUMNS, "days": [], "weeks": []}


def test_reads_bytes_that_are_not_utf8(tmp_path: Path):
    p = tmp_path / "log.txt"
    p.write_bytes(b"\xff\xfe broken\n" + req(D3, "6.6.6.6", "GET", "/", 200).encode() + b"\n")
    with p.open("rb") as fh:
        proc = subprocess.run(
            [sys.executable, "-m", "joblens.ops.funnel", "--json"],
            stdin=fh,
            capture_output=True,
            timeout=60,
        )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["days"][0]["landing"] == 1


def test_module_runs_with_stdin_from_a_file(tmp_path: Path):
    p = tmp_path / "journal.txt"
    p.write_text("\n".join(LINES) + "\n")
    with p.open("rb") as fh:
        proc = subprocess.run(
            [sys.executable, "-m", "joblens.ops.funnel", "--exclude-ip", "9.9.9.9", "--since", "2026-11-02"],
            stdin=fh,
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert proc.returncode == 0, proc.stderr
    assert "2026-W45 Activated (approx.): 5" in proc.stdout
    assert proc.stdout.splitlines()[1].split()[0] == "2026-11-02"
