"""Load a serverless instance's first-feed costs side by side (DR-036 addendum, 2026-12-06).

A feed on a warm function instance ranks a new profile in about 2 s. A fresh instance paid for three lazy loads
inside its first feed, one after another: the embedding model (about 2 s), the Postgres connection (about 1.5 s)
and the in-memory title index from Turso (catalog/bits.py, 3 s and more). `wait()` runs them at the same time and
returns when they are done; the feed calls it first (match/feed.py), so a cold feed waits for the longest load
instead of the sum. The upload page also calls GET /api/warm (match/api.py) on load, so the function that will
rank the feed is usually ready before the resume is read.

Every caller waits for the loads. A serverless function is frozen once its response is sent (DR-034): a load left
running would hold its lock, and its half-read connections, into the next request. Best effort: a failed load is
logged and the feed loads lazily, as before. Off when the served catalog is off (tests, the EC2 box:
match/warmup.py covers that host).
"""

from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor

log = logging.getLogger("joblens.catalog")

WARM_TEXT = "Software engineer. Python, SQL."  # one throwaway text loads the ONNX session
_LOCK = threading.Lock()
_DONE: threading.Event | None = None
STAGES: dict[str, float] = {}  # the last run's timings (GET /api/warm reports them)


def _catalog() -> None:
    from joblens.catalog.backend import get_backend

    get_backend(preload_bits=True).n_jobs()


def _embedder() -> None:
    from joblens.match.embed import get_query_embedder

    get_query_embedder().embed([WARM_TEXT])


def _run(done: threading.Event) -> None:
    t0 = time.perf_counter()
    stages: dict[str, float] = {}

    def timed(name: str, fn) -> None:
        t = time.perf_counter()
        try:
            fn()
            stages[name] = round((time.perf_counter() - t) * 1000, 1)
        except Exception:
            log.exception("warm step failed", extra={"step": name})

    try:
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="joblens-warm") as ex:
            for f in [ex.submit(timed, "catalog_ms", _catalog), ex.submit(timed, "embedder_ms", _embedder)]:
                f.result()
        stages["total_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        STAGES.clear()
        STAGES.update(stages)
        log.info("warm", extra={"timing": stages})
    finally:
        done.set()


def enabled() -> bool:
    from joblens.catalog.backend import catalog_enabled

    return catalog_enabled()


def start() -> threading.Event | None:
    """Start the loads once per process; the returned event is set when they finish. None when the catalog is off.
    Callers wait on the event (see `wait`): nothing here should outlive the request."""
    global _DONE
    if not enabled():
        return None
    with _LOCK:
        if _DONE is None:
            _DONE = threading.Event()
            threading.Thread(target=_run, args=(_DONE,), name="joblens-warm", daemon=True).start()
        return _DONE


def wait(timeout_s: float) -> bool:
    """Start if needed and wait up to `timeout_s`. True when this process is warm (or has nothing to warm)."""
    done = start()
    return True if done is None else done.wait(timeout_s)


def reset() -> None:
    """Tests only."""
    global _DONE
    with _LOCK:
        _DONE = None
