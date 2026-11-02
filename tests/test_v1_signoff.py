"""Pure judging functions of scripts/v1_signoff.py (no browser): overflow, touch-target and font thresholds, the
blank-PNG rule, the deep-check meter/order/status judges, the per-row sweep checks and the report rendering."""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
v1 = importlib.import_module("v1_signoff")

PNG = b"\x89PNG\r\n\x1a\n"


def test_overflow_passes_only_when_scroll_width_fits():
    assert v1.judge_overflow(390, 390)
    assert v1.judge_overflow(375, 390)
    assert not v1.judge_overflow(391, 390)
    assert not v1.judge_overflow(1200, 375)


@pytest.mark.parametrize(
    ("px", "touch", "ok"),
    [
        (44, True, True),
        (43.6, True, True),  # sub-pixel layout rounds to 44
        (43.4, True, False),
        (40, True, False),
        (24, False, True),
        (23, False, False),
        (40, False, True),  # 1440 desktop: the WCAG 2.5.8 24 px minimum, not 44
        (None, True, True),  # no interactive target on the page
    ],
)
def test_target_thresholds(px, touch, ok):
    assert v1.judge_target(px, touch) is ok


def test_target_minimum_per_viewport_kind():
    assert v1.target_min_px(True) == 44
    assert v1.target_min_px(False) == 24
    touch = {label: t for label, _w, _h, t in v1.VIEWPORTS}
    assert touch == {"1440x900": False, "768x1024": True, "390x844": True, "375x667": True}


@pytest.mark.parametrize(
    ("px", "ok"), [(12, True), (16, True), (11.98, True), (11.5, False), (10, False), (None, True)]
)
def test_font_threshold(px, ok):
    assert v1.judge_font(px) is ok


def test_blank_png_rule():
    assert not v1.is_blank_png(PNG + b"x" * (60 * 1024))
    assert not v1.is_blank_png(PNG + b"x" * (60 * 1024 - len(PNG)))  # exactly 60 KB is not blank
    assert v1.is_blank_png(PNG + b"x" * 10)  # tiny: blank
    assert v1.is_blank_png(b"GIF89a" + b"x" * 100_000)  # not a PNG at all
    assert v1.is_blank_png(None, size=None)
    assert v1.is_blank_png(size=59 * 1024)
    assert not v1.is_blank_png(size=61 * 1024)


def test_blank_png_size_boundary():
    assert v1.is_blank_png(size=v1.BLANK_PNG_BYTES - 1)
    assert not v1.is_blank_png(size=v1.BLANK_PNG_BYTES)


def test_meter_must_count_down_three_to_zero():
    assert v1.judge_meter([3, 2, 1, 0])
    assert not v1.judge_meter([3, 2, 1, 1])  # a check that wasn't counted
    assert not v1.judge_meter([3, 3, 2, 1])
    assert not v1.judge_meter([None, 2, 1, 0])
    assert not v1.judge_meter([3, 2, 1])


def test_feed_order():
    assert v1.judge_feed_order([91, 88, 88, 70])
    assert not v1.judge_feed_order([88, 91, 70])  # card order != shown score
    assert not v1.judge_feed_order([])


def test_deep_status_stubbed_vs_real():
    assert v1.judge_deep_status("done", no_llm=True)
    assert not v1.judge_deep_status("partial", no_llm=True)
    assert not v1.judge_deep_status("fallback", no_llm=True)
    assert v1.judge_deep_status("partial", no_llm=False)
    assert not v1.judge_deep_status("error", no_llm=False)


def row(**kw):
    base = {
        "page": "/",
        "viewport": "390x844",
        "touch": True,
        "http_status": 200,
        "expected_status": 200,
        "scroll_width": 390,
        "client_width": 390,
        "smallest_target": {"px": 44, "desc": "a.btn"},
        "smallest_font": {"px": 14, "desc": "p"},
        "shot_bytes": 200_000,
    }
    base.update(kw)
    return base


def statuses(r):
    return {c["id"].rsplit("/", 1)[1]: c["status"] for c in v1.sweep_checks(r)}


def test_sweep_row_all_pass():
    assert set(statuses(row()).values()) == {"PASS"}


def test_sweep_row_flags_each_failure():
    st = statuses(
        row(
            scroll_width=520,
            smallest_target={"px": 20, "desc": "a.tok"},
            smallest_font={"px": 10, "desc": "span"},
            shot_bytes=8000,
            http_status=500,
        )
    )
    assert st == {
        "status": "FAIL",
        "overflow": "FAIL",
        "targets": "FAIL",
        "font": "FAIL",
        "not_blank": "FAIL",
    }


def test_sweep_row_404_page_expects_404():
    assert statuses(row(page="404", http_status=404, expected_status=404))["status"] == "PASS"
    assert statuses(row(page="404", http_status=200, expected_status=404))["status"] == "FAIL"


def test_sweep_row_desktop_uses_desktop_target_minimum():
    r = row(viewport="1440x900", touch=False, smallest_target={"px": 32, "desc": "a"})
    assert statuses(r)["targets"] == "PASS"
    assert statuses({**r, "touch": True})["targets"] == "FAIL"


def test_sweep_row_load_error_is_one_fail():
    checks = v1.sweep_checks(row(error="TimeoutError: waited 45 s"))
    assert [c["status"] for c in checks] == ["FAIL"]
    assert checks[0]["id"].endswith("/load")


def test_summarize_and_render_md():
    checks = v1.sweep_checks(row()) + v1.sweep_checks(
        row(viewport="375x667", scroll_width=400, client_width=375)
    )
    s = v1.summarize(checks)
    assert s == {"total": 10, "passed": 9, "failed": 1, "verdict": "FAIL"}
    assert v1.summarize([])["verdict"] == "FAIL"  # nothing measured is not a pass
    report = {
        "base_url": "http://127.0.0.1:1",
        "started": "t0",
        "finished": "t1",
        "mode": "sweep",
        "sweep": {
            "pages": ["/"],
            "rows": [row(), row(viewport="375x667", scroll_width=400, client_width=375)],
        },
        "checks": checks,
        "summary": s,
    }
    md = v1.render_md(report)
    assert "**FAIL**, 9/10 checks pass" in md
    assert "| / | - | - | PASS | FAIL: overflow |" in md
    assert "`sweep///375x667/overflow`" in md


def test_e2e_checks_mark_unreached_steps_and_console_errors():
    e2e = {
        "steps": [
            {"step": "landing", "status": "PASS", "detail": "", "seconds": 1, "console_errors": []},
            {
                "step": "upload",
                "status": "FAIL",
                "detail": "boom",
                "seconds": 1,
                "console_errors": [{"text": "x"}],
            },
        ]
    }
    st = {c["id"]: c["status"] for c in v1.e2e_checks(e2e, no_llm=True)}
    assert st["e2e/landing"] == "PASS" and st["e2e/upload"] == "FAIL"
    assert st["e2e/limit_banner"] == "FAIL" and st["e2e/deep_check_3"] == "FAIL"
    assert st["e2e/console_errors"] == "FAIL"


def test_e2e_refuses_remote_base_without_flag():
    assert v1._is_loopback("http://127.0.0.1:8799")
    assert v1._is_loopback("http://localhost:8799/")
    assert not v1._is_loopback("https://getjoblens.vercel.app")
    with pytest.raises(SystemExit):
        v1.main(["https://getjoblens.vercel.app", "/nonexistent-v1-out", "--parts", "e2e"])


# ------------------------------------------------------------------------------------------------ fix round 1

srv = importlib.import_module("v1_signoff_server")


@pytest.fixture(autouse=True)
def _no_hermes_scratch(monkeypatch, tmp_path):
    """tmp_path may itself sit under the Hermes scratch dir (TMPDIR): point that allowed root elsewhere."""
    monkeypatch.setattr(srv, "HERMES_SCRATCH", tmp_path / "hermes-scratch")


def test_importing_the_scratch_server_leaves_the_environment_alone(monkeypatch):
    """The env scrub runs in main(), not at import: a test importing the module must not drop JOBLENS_* vars."""
    monkeypatch.setenv("JOBLENS_V1_PROBE", "kept")
    importlib.reload(srv)
    import os

    assert os.environ.get("JOBLENS_V1_PROBE") == "kept"


def test_scratch_db_guard_accepts_worktree_cache_and_hermes_scratch(tmp_path):
    root = tmp_path / "wt"
    ok = root / ".cache" / "v1_signoff" / "scratch.db"
    assert srv.check_scratch_db(ok, None, root=root) == ok.resolve()
    scratch = Path("/home/opc/.hermes/cache/scratch/v1/scratch.db")
    hs = Path("/home/opc/.hermes/cache/scratch")
    assert srv.check_scratch_db(scratch, None, root=root, scratch_root=hs) == scratch.resolve()
    assert (SCRIPTS / "v1_signoff_server.py").read_text().count(
        f'HERMES_SCRATCH = Path("{hs}")'
    ) == 1  # the real default


@pytest.mark.parametrize(
    "bad",
    [
        "/home/opc/projects/joblens/data/joblens.db",  # the live DB
        "/home/opc/projects/joblens-wt/supa/data/joblens.db",  # another worktree's data
        "/tmp/scratch.db",  # outside the allowed scratch roots
        "{root}/data/joblens.db",  # the worktree's own data dir
        "{root}/.cache/../data/joblens.db",  # escapes .cache once resolved
        "{root}/.cache",  # the cache dir itself, not a file under it
    ],
)
def test_scratch_db_guard_refuses_non_scratch_paths(tmp_path, bad):
    root = tmp_path / "wt"
    with pytest.raises(SystemExit, match="refusing"):
        srv.check_scratch_db(Path(bad.format(root=root)), None, root=root)


def test_scratch_db_guard_refuses_the_slice_source_and_joblens_data(tmp_path):
    root = tmp_path / "wt"
    db = root / ".cache" / "live.db"
    with pytest.raises(SystemExit, match="refusing"):
        srv.check_scratch_db(db, db, root=root)  # --db == --slice-from
    with pytest.raises(SystemExit, match="refusing"):
        srv.check_scratch_db(db, root / ".cache" / "." / "live.db", root=root)
    data_root = tmp_path / "projects" / "joblens-x"  # a worktree whose .cache sits under a joblens*/data dir
    with pytest.raises(SystemExit, match="refusing"):
        srv.check_scratch_db(data_root / "data" / ".cache" / "s.db", None, root=data_root / "data")


def test_scratch_server_main_refuses_before_deleting(tmp_path, monkeypatch):
    live = tmp_path / "live.db"
    live.write_bytes(b"precious")
    monkeypatch.setattr(sys, "argv", ["v1_signoff_server.py", "8799", "--db", str(live)])
    with pytest.raises(SystemExit, match="refusing"):
        srv.main()
    assert live.read_bytes() == b"precious"


def test_slice_copies_sources_without_notes_or_last_error(tmp_path):
    import sqlite3

    from joblens.db import connect, migrate

    live = tmp_path / "live.db"
    c = connect(live)
    migrate(c)
    c.execute(
        "INSERT INTO sources(id, kind, enabled, notes, last_error) VALUES ('v1probe', 'ats', 1, ?, ?)",
        ("internal note", "HTTP 500 at https://example.com/secret?token=x"),
    )
    c.commit()
    c.close()
    dst = tmp_path / "scratch.db"
    c = connect(dst)
    migrate(c)
    c.close()
    srv.slice_jobs(live, dst, per_query=5)
    got = (
        sqlite3.connect(dst)
        .execute("SELECT kind, enabled, notes, last_error FROM sources WHERE id = 'v1probe'")
        .fetchone()
    )
    assert got == ("ats", 1, None, None)


@pytest.mark.parametrize(
    ("base", "allow_demo", "no_demo", "want"),
    [
        ("http://127.0.0.1:8799", False, False, True),  # scratch: demo feed swept
        ("http://localhost:8799", False, True, False),  # --no-demo wins
        ("https://getjoblens.vercel.app", False, False, False),  # remote: no guest profile left behind
        ("https://getjoblens.vercel.app", True, False, True),  # remote with --allow-demo
        ("https://getjoblens.vercel.app", True, True, False),
    ],
)
def test_sweep_demo_choice(base, allow_demo, no_demo, want):
    assert v1.sweep_with_demo(base, allow_demo=allow_demo, no_demo=no_demo) is want


def test_demo_cleanup_check():
    assert v1.demo_cleanup_check(None) == []  # demo not visited: nothing to clean up
    assert v1.demo_cleanup_check("deleted")[0]["status"] == "PASS"
    bad = v1.demo_cleanup_check("HTTP 403")
    assert bad[0]["status"] == "FAIL" and bad[0]["id"] == "sweep/demo_cleanup"


@pytest.mark.parametrize(
    ("display", "block_len", "link_len", "exempt"),
    [
        ("inline", 80, 20, True),  # a link inside a sentence
        ("inline-block", 31, 20, True),  # 11 prose chars: just over the bar
        ("inline", 30, 20, False),  # exactly 10 prose chars: not a sentence
        ("inline", 40, 40, False),  # a nav row / list of links: no prose
        ("inline-flex", 200, 10, False),  # pills are controls
        ("block", 200, 10, False),
        ("inline", None, 10, False),  # no block ancestor found
    ],
)
def test_inline_text_link_exemption(display, block_len, link_len, exempt):
    assert v1.is_inline_text_link(display, block_len, link_len) is exempt


def test_metrics_js_mirrors_the_inline_link_rule():
    assert v1.INLINE_LINK_MIN_PROSE == 10
    assert f"all - links > {v1.INLINE_LINK_MIN_PROSE}" in v1.METRICS_JS
    assert "cs.display === 'inline' || cs.display === 'inline-block'" in v1.METRICS_JS
