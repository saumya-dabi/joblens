"""Job and resume embeddings with fastembed + bge-small-en-v1.5 (DR-005, spike S2), and the `joblens embed` job.

Two vectors per job:
- title: the normalized title (lowercase, gender markers like "(m/w/d)" removed). Titles repeat a lot, so each
  unique normalized title is embedded once and jobs map to it.
- body: "<title>. " + about 500 chars of the description with leading company boilerplate ("About us", "About
  <company>", "At <company>, we ...") skipped, cut at a word boundary.

`joblens embed` embeds visible jobs that have no vector yet and appends segments to the vector store
(joblens.match.vectors). It opens the database read-only. Bodies are embedded freshest first, in segments of a few
thousand, so retrieval benefits from partial coverage while a backfill runs.
"""

from __future__ import annotations

import json
import re
import sqlite3
import sys
import threading
import time
import zlib
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Protocol

import numpy as np

from joblens.config import PROJECT_ROOT
from joblens.match.vectors import DIM, MODEL_NAME, VectorStore

MODELS_DIR = PROJECT_ROOT / "models"
BODY_CHARS = 500

# ---------------------------------------------------------------------------------------------------------------
# Text preparation (pure)
# ---------------------------------------------------------------------------------------------------------------

_GENDER = re.compile(
    r"\(\s*(?:[mwfdxhai*](?:\s*[/|,]\s*[mwfdxhai*]){1,3}|all genders?|gn\*?|w/m/d|m/w/d|f/m/d|m/f/d|"
    r"m/f/x|h/f|f/h|d/f/m|mwd|fmd|x/f/m)\s*\)",
    re.I,
)
_WS = re.compile(r"\s+")


def norm_title(title: str | None) -> str:
    t = _GENDER.sub(" ", (title or "").lower())
    t = re.sub(r"[\u2013\u2014|]+", " - ", t)
    t = _WS.sub(" ", t).strip(" -,;:/|*")
    return t[:200]


def title_crc(key: str) -> int:
    return zlib.crc32(key.encode("utf-8"))


_BOILER_HEAD = re.compile(
    r"^\W{0,3}(about (us|the company|the organi[sz]ation|our company|our team|the team|who we are)\b|who we are\b|"
    r"our (story|mission|company|culture)\b|company (description|overview|profile)\b|the company\b|"
    r"welcome to\b|why join us\b|why work (here|with us)\b|über uns\b|wer wir sind\b|qui sommes-nous\b)",
    re.I,
)
_ROLE_MARKER = re.compile(
    r"(about (the|this) (role|job|position|opportunity)|the (role|opportunity|position)\s*(:|\n)|role overview|"
    r"job (summary|description|overview)|position (summary|overview|description)|(^|\n)\s*summary\s*(:|\n)|"
    r"what you('|\u2019)ll (do|be doing)|what you will do|responsibilities|your (role|mission|impact|tasks)|"
    r"(we are|we('|\u2019)re) (looking|seeking|hiring)|as an? .{3,60}?,? you will|ihre aufgaben|deine aufgaben|"
    r"(^|\n)\s*the job\b)",
    re.I,
)


def strip_boilerplate(description: str | None, company: str = "", title: str = "") -> str:
    """Drop leading company marketing so the body vector describes the role, not the employer."""
    text = (description or "").strip()
    if not text:
        return ""
    head = text[:2500]
    m = _ROLE_MARKER.search(head)
    if m and m.start() > 0:
        before = head[: m.start()].lower()
        tl = norm_title(title)
        # Keep the intro when it already talks about the role itself (it names the job title).
        if not (tl and len(tl) > 3 and tl in before):
            return text[m.start() :].strip()
    paras = [p.strip() for p in re.split(r"\n\s*\n|\n", text) if p.strip()]
    comp = (company or "").strip().lower()
    i = 0
    while i < len(paras) - 1 and i < 4:
        p = paras[i]
        pl = p.lower()
        heading = len(p) < 60 and (
            _BOILER_HEAD.match(p) or (comp and pl.startswith("about ") and comp[:12] in pl)
        )
        intro = _BOILER_HEAD.match(p) or (
            comp and len(comp) > 2 and pl.startswith(("at " + comp, comp + " is"))
        )
        if heading:
            i += 2 if i + 1 < len(paras) - 1 else 1  # the heading and the paragraph under it
            continue
        if intro:
            i += 1
            continue
        break
    return "\n".join(paras[i:])


def body_text(
    title: str | None, company: str | None, description: str | None, limit: int = BODY_CHARS
) -> str:
    """The text embedded as a job's body vector ('' when there is no usable description)."""
    body = strip_boilerplate(description, company or "", title or "")
    body = _WS.sub(" ", body).strip()
    if len(body) < 40:
        return ""
    if len(body) > limit:
        cut = body[:limit]
        sp = cut.rfind(" ")
        body = cut[:sp] if sp > limit * 0.6 else cut
    return f"{(title or '').strip()}. {body}"


# ---------------------------------------------------------------------------------------------------------------
# Embedders
# ---------------------------------------------------------------------------------------------------------------


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> np.ndarray:  # (n, DIM) float32, unit norm
        ...


class FastEmbedder:
    """fastembed TextEmbedding, loaded lazily from models/ (never ~/.cache), length-sorted batches."""

    def __init__(self, threads: int = 2, batch_size: int = 16):
        self.threads = threads
        self.batch_size = batch_size
        self._model = None
        self._lock = threading.Lock()

    def _get(self):
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from fastembed import TextEmbedding

                    kw = {"cache_dir": str(MODELS_DIR), "threads": self.threads}
                    try:
                        self._model = TextEmbedding(MODEL_NAME, local_files_only=True, **kw)
                    except Exception:  # first run on a fresh box: allow the download into models/
                        self._model = TextEmbedding(MODEL_NAME, **kw)
        return self._model

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, DIM), dtype=np.float32)
        model = self._get()
        order = sorted(range(len(texts)), key=lambda i: len(texts[i]))
        vecs = np.array(
            list(model.embed([texts[i] for i in order], batch_size=self.batch_size)), dtype=np.float32
        )
        out = np.empty_like(vecs)
        out[np.asarray(order)] = vecs
        return out


_QUERY_EMBEDDER: Embedder | None = None
_QUERY_LOCK = threading.Lock()


def get_query_embedder() -> Embedder:
    """Process-wide embedder for resumes/queries (online, ~30 ms per text)."""
    global _QUERY_EMBEDDER
    if _QUERY_EMBEDDER is None:
        with _QUERY_LOCK:  # the warm-up and a first feed may ask at the same moment: one model, not two
            if _QUERY_EMBEDDER is None:
                _QUERY_EMBEDDER = FastEmbedder(threads=2, batch_size=8)
    return _QUERY_EMBEDDER


def set_query_embedder(embedder: Embedder | None) -> None:
    """Tests inject a fake embedder here to avoid loading ONNX."""
    global _QUERY_EMBEDDER
    _QUERY_EMBEDDER = embedder


# ---------------------------------------------------------------------------------------------------------------
# The embed job
# ---------------------------------------------------------------------------------------------------------------


def connect_ro(db_path: Path | str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def visible_jobs(conn: sqlite3.Connection) -> list[tuple[int, str]]:
    """(id, title) of every visible job, freshest first."""
    from joblens.ingest.freshness import visible_where

    w, p = visible_where("j")
    sql = f"SELECT j.id, j.title FROM jobs j WHERE {w} ORDER BY COALESCE(j.posted_at, j.first_seen_at) DESC"
    return [(int(r[0]), r[1] or "") for r in conn.execute(sql, p)]


def _chunks(seq: Sequence, n: int) -> Iterable[Sequence]:
    for i in range(0, len(seq), n):
        yield seq[i : i + n]


def _log(**kw) -> None:
    print(json.dumps(kw), flush=True)


def embed_titles(
    conn: sqlite3.Connection,
    store: VectorStore,
    embedder: Embedder,
    *,
    limit: int | None = None,
    segment: int = 20000,
    log: Callable[..., None] = _log,
) -> dict[str, float]:
    t0 = time.perf_counter()
    jobs = visible_jobs(conn)
    known_jobs = store.title_job_map()
    todo = []
    for jid, title in jobs:
        key = norm_title(title)
        crc = title_crc(key)
        prev = known_jobs.get(jid)
        if prev is None or prev[1] != crc:
            todo.append((jid, key, crc))
    if limit:
        todo = todo[:limit]
    key_rows = store.title_key_rows()
    new_keys = list(dict.fromkeys(k for _, k, _ in todo if k not in key_rows))
    log(stage="titles", visible=len(jobs), jobs_todo=len(todo), unique_new_titles=len(new_keys))
    pending = todo
    embedded = 0
    for chunk in _chunks(new_keys, segment) if new_keys else [[]]:
        chunk = list(chunk)
        ts = time.perf_counter()
        vecs = embedder.embed(chunk) if chunk else None
        base = store.n_titles
        for i, k in enumerate(chunk):
            key_rows[k] = base + i
        ready = [(j, key_rows[k], c) for j, k, c in pending if k in key_rows]
        pending = [(j, k, c) for j, k, c in pending if k not in key_rows]
        store.append_titles(chunk, vecs.astype(np.float16) if vecs is not None else None, ready)
        embedded += len(chunk)
        dt = time.perf_counter() - ts
        log(
            stage="titles",
            segment_titles=len(chunk),
            jobs_mapped=len(ready),
            secs=round(dt, 1),
            titles_per_s=round(len(chunk) / dt, 1) if chunk and dt else None,
            done=embedded,
            of=len(new_keys),
        )
    secs = time.perf_counter() - t0
    return {"jobs": len(todo), "unique_titles": len(new_keys), "secs": round(secs, 1)}


def embed_bodies(
    conn: sqlite3.Connection,
    store: VectorStore,
    embedder: Embedder,
    *,
    limit: int | None = None,
    segment: int = 2000,
    log: Callable[..., None] = _log,
) -> dict[str, float]:
    t0 = time.perf_counter()
    jobs = visible_jobs(conn)
    done = store.body_done_ids()
    todo = [jid for jid, _ in jobs if jid not in done]
    if limit:
        todo = todo[:limit]
    log(stage="bodies", visible=len(jobs), jobs_todo=len(todo))
    total = empty_total = 0
    for chunk in _chunks(todo, segment):
        ts = time.perf_counter()
        texts: dict[int, str] = {}
        for sub in _chunks(list(chunk), 500):
            q = (
                "SELECT id, title, company_name, substr(description_text, 1, 6000) AS d FROM jobs"
                " WHERE id IN (SELECT value FROM json_each(?))"
            )
            for r in conn.execute(q, (json.dumps(list(sub)),)):
                texts[int(r[0])] = body_text(r[1], r[2], r[3])
        ids = [j for j in chunk if texts.get(j)]
        empty = [j for j in chunk if not texts.get(j)]
        vecs = embedder.embed([texts[j] for j in ids]) if ids else None
        store.append_bodies(ids, vecs.astype(np.float16) if vecs is not None else None, empty)
        total += len(ids)
        empty_total += len(empty)
        dt = time.perf_counter() - ts
        log(
            stage="bodies",
            segment_bodies=len(ids),
            empty=len(empty),
            secs=round(dt, 1),
            bodies_per_s=round(len(ids) / dt, 1) if dt else None,
            done=total + empty_total,
            of=len(todo),
        )
    secs = time.perf_counter() - t0
    return {"jobs": len(todo), "bodies": total, "empty": empty_total, "secs": round(secs, 1)}


def run_embed(
    db_path: Path | str,
    *,
    limit: int | None = None,
    titles: bool = True,
    bodies: bool = True,
    rebuild: bool = False,
    threads: int = 3,
    batch_size: int = 16,
    root: Path | None = None,
    embedder: Embedder | None = None,
    log: Callable[..., None] = _log,
) -> dict[str, object]:
    conn = connect_ro(db_path)
    store = VectorStore(root)
    out: dict[str, object] = {}
    with store.lock():
        if rebuild:
            keep = {j for j, _ in visible_jobs(conn)}
            out["compact"] = store.compact(keep)
            log(stage="compact", **out["compact"])
        emb = embedder or FastEmbedder(threads=threads, batch_size=batch_size)
        if titles:
            out["titles"] = embed_titles(conn, store, emb, limit=limit, log=log)
        if bodies:
            out["bodies"] = embed_bodies(conn, store, emb, limit=limit, log=log)
    conn.close()
    return out


def add_embed_parser(sub) -> None:
    """Register `joblens embed` on the CLI's subparsers (kept here so cli.py needs one small insertion)."""
    p = sub.add_parser("embed", help="embed visible jobs without vectors (titles, then bodies)")
    p.add_argument("--limit", type=int, help="at most N jobs per kind")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--titles-only", action="store_true", help="title vectors only")
    g.add_argument("--bodies", action="store_true", help="body vectors only (the long backfill)")
    p.add_argument("--rebuild", action="store_true", help="compact: drop vectors of jobs no longer visible")
    p.add_argument("--threads", type=int, default=3)
    p.add_argument("--batch-size", type=int, default=16)
    p.set_defaults(func=cmd_embed)


def cmd_embed(args) -> int:
    from joblens.config import get_settings

    out = run_embed(
        get_settings().db_path,
        limit=args.limit,
        titles=not args.bodies,
        bodies=not args.titles_only,
        rebuild=args.rebuild,
        threads=args.threads,
        batch_size=args.batch_size,
    )
    print(json.dumps({"embed": out}), flush=True)
    return 0


if __name__ == "__main__":  # pragma: no cover
    import argparse

    ap = argparse.ArgumentParser(prog="joblens-embed")
    add_embed_parser(ap.add_subparsers(dest="cmd", required=True))
    a = ap.parse_args(["embed", *sys.argv[1:]])
    sys.exit(a.func(a))
