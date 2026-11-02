"""Background warm-up of the ranking caches after API startup (scorecard S5: first feed after a restart).

A fresh API process pays for four lazy loads on its first feed: the job-metadata snapshot (retrieve.get_meta,
~700k visible jobs, 5-10 s), the vector index (mmap), the ONNX query embedder (~0.6 s) and the first touch of the
vector pages and FTS pages (a first ranking runs 2-3x slower than the next). Measured on the live DB the first
feed after `systemctl restart joblens-api` took 9.8 s, close to the 10 s limit.

`start()` runs those loads in a daemon thread right after startup, so the lifespan returns at once: /healthz and
every request are served while it runs. A request that needs a cache the warm-up is still loading waits on the
same lock instead of loading it a second time (get_meta, get_index and the embedder are guarded), so a request
during the warm-up is never slower than a cold one and memory never holds two snapshots. The final ranking (the
demo sample's feed, which pages in the vectors and FTS data) is skipped when a real feed already started. After it,
an optional pre-check step (the API passes the demo's budget-bounded real pre-check) runs in the same thread, so the
warm-up never runs two rankings at once.

Safety:
- read-only: its only database connection is opened with `mode=ro` (no writes, no migrations);
- memory: it loads exactly what the first feed would load (no extra copies), one step at a time, and stops
  early when the cgroup is already above WARMUP_MEM_FRACTION of its MemoryHigh (systemd MemoryHigh 2560M,
  MemoryMax 3G for joblens-api);
- best effort: any failure is logged and the next feed just loads lazily, as before;
- off under pytest (the real ONNX model and index would load), for `:memory:` databases, and with
  JOBLENS_WARMUP=0.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("joblens.match.warmup")

ENV = "JOBLENS_WARMUP"
WARMUP_MEM_FRACTION = 0.85
WARM_TEXT = "Software engineer. Python, SQL."  # embeds one throwaway text to load the ONNX session

# (profile, preferences) of a ranking to run once at the end (the API passes the fictional demo sample).
SampleFn = Callable[[], tuple[Any, Any] | None]
# Work to run after that ranking, on the warm-up's read-only connection (the API passes the demo's real pre-check).
PrecheckFn = Callable[[sqlite3.Connection], None]


@dataclass
class Warmup:
    """State of one warm-up run (exposed as app.state.warmup)."""

    db_path: str
    done: threading.Event = field(default_factory=threading.Event)
    stages_ms: dict[str, float] = field(default_factory=dict)
    error: str | None = None
    stopped: str | None = None  # why it stopped early (memory guard)
    skipped: list[str] = field(default_factory=list)  # steps left out (SkipStep), e.g. a real feed came first
    thread: threading.Thread | None = None
    total_ms: float | None = None

    def wait(self, timeout: float | None = None) -> bool:
        return self.done.wait(timeout)

    def as_dict(self) -> dict[str, Any]:
        return {
            "done": self.done.is_set(),
            "stages_ms": dict(self.stages_ms),
            "total_ms": self.total_ms,
            "error": self.error,
            "stopped": self.stopped,
            "skipped": list(self.skipped),
        }


def enabled(db_path: str | Path | None) -> bool:
    """Warm up in this process? No for `:memory:`, under pytest, or with JOBLENS_WARMUP=0/false/off/no."""
    if not db_path or str(db_path) == ":memory:":
        return False
    if os.environ.get(ENV, "1").strip().lower() in {"0", "false", "off", "no"}:
        return False
    return not os.environ.get("PYTEST_CURRENT_TEST")


def cgroup_memory(proc_cgroup: Path = Path("/proc/self/cgroup")) -> tuple[int, int | None] | None:
    """(memory.current, memory.high or None when unlimited) of this process's cgroup v2, None when unknown."""
    try:
        rel = next(
            ln.split("::", 1)[1] for ln in proc_cgroup.read_text().splitlines() if ln.startswith("0::")
        )
        base = Path("/sys/fs/cgroup") / rel.strip().lstrip("/")
        cur = int((base / "memory.current").read_text())
        high = (base / "memory.high").read_text().strip()
        return cur, None if high == "max" else int(high)
    except (OSError, StopIteration, ValueError):
        return None


def _memory_ok(fraction: float = WARMUP_MEM_FRACTION) -> bool:
    mem = cgroup_memory()
    return mem is None or mem[1] is None or mem[0] < fraction * mem[1]


def _connect_ro(db_path: str) -> sqlite3.Connection:
    # The same URI as the feed's read connections (match.api._read_conn), so retrieve.get_meta keys the snapshot
    # by the same database file and the first feed reuses it.
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


class SkipStep(Exception):
    """Raised by a step that has nothing left to do; run() records it in Warmup.skipped and goes on."""


def _steps(
    sample: SampleFn | None, precheck: PrecheckFn | None = None
) -> list[tuple[str, Callable[[sqlite3.Connection], None]]]:
    seen: dict[str, int] = {}

    def index(_conn: sqlite3.Connection) -> None:
        from joblens.match.retrieve import retrieval_count
        from joblens.match.vectors import get_index

        seen["retrievals"] = retrieval_count()
        get_index()

    def meta(conn: sqlite3.Connection) -> None:
        from joblens.match.retrieve import get_meta

        get_meta(conn)

    def embedder(_conn: sqlite3.Connection) -> None:
        from joblens.match.embed import get_query_embedder

        get_query_embedder().embed([WARM_TEXT])

    def ranking(conn: sqlite3.Connection) -> None:
        from joblens.match.feed import pool_seniority, rank_feed
        from joblens.match.retrieve import FeedOptions, retrieval_count

        # A real feed that started during the warm-up already pages everything in; a second cold ranking next to
        # it would only slow it down.
        if retrieval_count() > seen.get("retrievals", 0):
            raise SkipStep("a feed ran first")
        pair = sample() if sample is not None else None
        if pair is None:
            raise SkipStep("no sample")

        profile, prefs = pair
        # Touches the vector pages, the FTS pages and the sample's query vectors (the feed of the one-click demo).
        rank_feed(conn, profile, prefs, links=[], options=FeedOptions(seniority=pool_seniority(prefs, None)))

    def precheck_step(conn: sqlite3.Connection) -> None:
        # Last, after the ranking has finished and behind the memory guard (run() checks it before every step):
        # the pre-check ranks again on warm caches, so it never runs a second ranking next to another one here.
        if precheck is None:
            raise SkipStep("no pre-check")
        precheck(conn)

    return [
        ("index", index),
        ("meta", meta),
        ("embedder", embedder),
        ("ranking", ranking),
        ("precheck", precheck_step),
    ]


def run(state: Warmup, steps: list[tuple[str, Callable[[sqlite3.Connection], None]]]) -> Warmup:
    """Run the steps in order on one read-only connection, recording each step's time (synchronous)."""
    t0 = time.perf_counter()
    try:
        conn = _connect_ro(state.db_path)
        try:
            for name, fn in steps:
                if not _memory_ok():
                    state.stopped = f"memory above {WARMUP_MEM_FRACTION:.0%} of MemoryHigh before {name}"
                    log.warning("warmup stopped", extra={"reason": state.stopped})
                    break
                t = time.perf_counter()
                try:
                    fn(conn)
                except SkipStep as why:
                    state.skipped.append(f"{name}: {why}")
                    continue
                state.stages_ms[name] = round((time.perf_counter() - t) * 1000, 1)
        finally:
            conn.close()
    except Exception as exc:  # best effort: the first feed loads lazily instead
        state.error = f"{type(exc).__name__}: {exc}"[:300]
        log.warning("warmup failed", exc_info=True)
    finally:
        state.total_ms = round((time.perf_counter() - t0) * 1000, 1)
        log.info(
            "warmup",
            extra={"warmup_ms": state.total_ms, **{f"{k}_ms": v for k, v in state.stages_ms.items()}},
        )
        state.done.set()
    return state


def start(
    db_path: str | Path,
    sample: SampleFn | None = None,
    *,
    precheck: PrecheckFn | None = None,
    steps: list[tuple[str, Callable[[sqlite3.Connection], None]]] | None = None,
) -> Warmup:
    """Start the warm-up in a daemon thread and return at once (call from the API lifespan)."""
    state = Warmup(str(db_path))
    state.thread = threading.Thread(
        target=run,
        args=(state, steps if steps is not None else _steps(sample, precheck)),
        name="joblens-warmup",
        daemon=True,
    )
    state.thread.start()
    return state


def start_if_enabled(
    db_path: str | Path | None, sample: SampleFn | None = None, precheck: PrecheckFn | None = None
) -> Warmup | None:
    """start() unless enabled() says no (tests, `:memory:`, JOBLENS_WARMUP=0)."""
    if not enabled(db_path):
        return None
    return start(str(db_path), sample, precheck=precheck)
