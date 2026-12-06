"""Load a serverless instance's first-feed costs early and side by side (DR-036 addendum, 2026-12-06).

A feed on a warm function instance ranks a new profile in about 2 s. A fresh instance paid for three lazy loads
inside its first feed, one after another: the embedding model (about 2 s), the Postgres connection (about 1.5 s)
and the in-memory title index from Turso (catalog/bits.py, 3 s and more). `start()` runs them at the same time in a
daemon thread; `get_backend()` already overlaps the index download with the Postgres connect. A request that
arrives while a load is running waits on that load's own lock, so nothing is loaded twice.

A serverless function only runs while it is answering a request, so the upload page calls GET /api/warm
(match/api.py), which waits for the loads: by the time a resume is uploaded and read, the instance is ready. The
upload itself calls `start()` too. Best effort: a failed load is logged and the next feed loads lazily, as before.
Off when the served catalog is off (tests, the EC2 box: match/warmup.py covers that host).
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


def _catalog() -> None:
    from joblens.catalog.backend import get_backend

    be = get_backend()
    be.n_jobs()
    be.bits_ready()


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
        log.info("warm", extra={"timing": stages | {"total_ms": round((time.perf_counter() - t0) * 1000, 1)}})
    finally:
        done.set()


def enabled() -> bool:
    from joblens.catalog.backend import catalog_enabled

    return catalog_enabled()


def start() -> threading.Event | None:
    """Start the loads once per process; the returned event is set when they finish. None when the catalog is off."""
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
