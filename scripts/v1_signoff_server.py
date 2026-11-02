"""Scratch server for the V1 sign-off harness (scripts/v1_signoff.py --no-llm): this branch's app on a scratch DB with
the AI step stubbed, so the guest flow can spend its 3 free deep checks and hit the limit without any real LLM call.

Usage (from the worktree, in the background; kill it by PID when done):
    .venv/bin/python scripts/v1_signoff_server.py PORT [--db PATH] [--slice-from LIVE_DB] [--jobs-per-query N]

--slice-from copies a slice of open public jobs (title search over the live FTS index, a few hundred per query) out of
LIVE_DB, opened read-only (`file:...?mode=ro`); without it the DB holds the ~30 fictional jobs of the test suite. The
vectors come from the tests' deterministic bag-of-words embedder (no ONNX model). Every JOBLENS_*/SUPABASE_* variable
and every LLM key is dropped from the environment first, so no origin lock, DB path or real key leaks in. --db is
deleted and rebuilt, so it must sit under the worktree's .cache/ (default) or the Hermes scratch dir, differ from
--slice-from and not be under any projects/joblens*/data (check_scratch_db).
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERMES_SCRATCH = Path("/home/opc/.hermes/cache/scratch")
sys.path.insert(0, str(ROOT))


def scrub_env() -> None:
    """Drop every JOBLENS_*/SUPABASE_* variable and LLM key (run from main(), so importing this module for its unit
    tests leaves the test process's environment alone)."""
    for name in [k for k in os.environ if k.startswith(("JOBLENS_", "SUPABASE_"))]:
        os.environ.pop(name)
    for name in ("GEMINI_API_KEY", "OPENROUTER_API_KEY", "OMNIROUTE_API_KEY"):
        os.environ.pop(name, None)
    os.environ["JOBLENS_SECRETS_FILE"] = (
        os.devnull
    )  # LLMClient.from_settings elsewhere finds no key -> no real call
    os.environ["JOBLENS_WARMUP"] = "0"


def _under(path: Path, parent: Path) -> bool:
    return path != parent and parent in path.parents


def check_scratch_db(
    db: Path, slice_from: Path | None, root: Path = ROOT, scratch_root: Path | None = None
) -> Path:
    """The server deletes --db (and its -wal/-shm) before rebuilding it, so --db must be a scratch path: under the
    worktree's .cache/ or the Hermes scratch dir, not the --slice-from source, and not under any projects/joblens*/data.
    Returns the resolved path; exits with "refusing: ..." otherwise."""
    scratch_root = HERMES_SCRATCH if scratch_root is None else scratch_root
    p = db.expanduser().resolve()
    if not (_under(p, (root / ".cache").resolve()) or _under(p, scratch_root.resolve())):
        sys.exit(f"refusing: --db {p} is not under {root / '.cache'} or {scratch_root} (it gets deleted)")
    if slice_from is not None and p == slice_from.expanduser().resolve():
        sys.exit("refusing: --db is the --slice-from source DB (it gets deleted)")
    parts = p.parts
    for i, part in enumerate(parts[:-1]):
        if part == "data" and "projects" in parts[:i] and any(x.startswith("joblens") for x in parts[:i]):
            sys.exit(f"refusing: --db {p} is under a projects/joblens*/data dir (a real DB lives there)")
    return p


# Answers in Gemini's response shape (as tests/test_rerank_flow.FakeGemini): requirement extraction, then matching.
STUB_REQS = {
    "requirements": [
        {"id": "R1", "text": "Ships product work end to end", "priority": "must", "category": "technical"},
        {"id": "R2", "text": "Writes SQL for analytics", "priority": "nice", "category": "product_craft"},
        {
            "id": "R3",
            "text": "10+ years leading a hardware team",
            "priority": "must",
            "category": "technical",
        },
    ]
}
STUB_MATCHES = {
    "matches": [
        {"req_id": "R1", "strength": "strong", "evidence_ids": ["L3"], "reason": "stub"},
        {"req_id": "R2", "strength": "partial", "evidence_ids": ["L4"], "reason": "stub"},
        {"req_id": "R3", "strength": "none", "evidence_ids": [], "reason": "stub"},
    ]
}
SLICE_QUERIES = (
    '"product manager"',
    '"software engineer"',
    "backend",
    "designer",
    '"data scientist"',
    "analyst",
    "marketing",
    "nurse",
)


def stub_handler(request):
    import httpx

    time.sleep(0.15)  # a little latency, so the deep-check bar shows its running state
    prompt = json.loads(request.content)["contents"][0]["parts"][0]["text"]
    data = STUB_REQS if "Extract the hiring requirements" in prompt else STUB_MATCHES
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(data)}]}}]})


def slice_jobs(live: Path, db: Path, per_query: int) -> int:
    """Copy open public jobs matching SLICE_QUERIES (plus their job_sources rows without raw_json and the
    sources table without notes/last_error) from the
    live DB, opened read-only, into the migrated scratch DB. Returns the number of jobs copied."""
    src = sqlite3.connect(f"file:{live}?mode=ro", uri=True, timeout=30)
    dst = sqlite3.connect(db)
    try:
        ids: list[int] = []
        for q in SLICE_QUERIES:
            cand = [r[0] for r in src.execute(
                "SELECT rowid FROM jobs_fts WHERE jobs_fts MATCH ? ORDER BY rowid DESC LIMIT ?",
                (f"title:{q}", per_query * 4),
            )]  # fmt: skip
            keep = [r[0] for r in src.execute(
                "SELECT id FROM jobs WHERE id IN (SELECT value FROM json_each(?)) AND closed_at IS NULL"
                " AND owner_user_id IS NULL AND owner_session_id IS NULL"
                " AND COALESCE(posted_at, first_seen_at) >= strftime('%Y-%m-%dT%H:%M:%SZ', 'now', '-40 days')"
                " ORDER BY id DESC LIMIT ?",
                (json.dumps(cand), per_query),
            )]  # fmt: skip
            ids += [i for i in keep if i not in ids]
        dst_cols = [r[1] for r in dst.execute("PRAGMA table_info(jobs)")]
        live_cols = {r[1] for r in src.execute("PRAGMA table_info(jobs)")}
        cols = [c for c in dst_cols if c in live_cols]
        sel = ", ".join(
            "NULL" if c in ("company_id", "owner_user_id", "owner_session_id") else c for c in cols
        )
        rows = src.execute(
            f"SELECT {sel} FROM jobs WHERE id IN (SELECT value FROM json_each(?))", (json.dumps(ids),)
        ).fetchall()
        dst.executemany(f"INSERT INTO jobs({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", rows)
        s_cols = [r[1] for r in dst.execute("PRAGMA table_info(sources)")]
        s_sel = ", ".join(
            "NULL" if c in ("notes", "last_error") else c for c in s_cols
        )  # may hold URLs/errors
        s_rows = src.execute(f"SELECT {s_sel} FROM sources").fetchall()
        dst.executemany(
            f"INSERT OR IGNORE INTO sources({', '.join(s_cols)}) VALUES ({', '.join('?' * len(s_cols))})",
            s_rows,
        )
        js_cols = [r[1] for r in dst.execute("PRAGMA table_info(job_sources)")]
        js_sel = ", ".join("NULL" if c == "raw_json" else c for c in js_cols)
        js_rows = src.execute(
            f"SELECT {js_sel} FROM job_sources WHERE job_id IN (SELECT value FROM json_each(?))",
            (json.dumps(ids),),
        ).fetchall()
        dst.executemany(
            f"INSERT OR IGNORE INTO job_sources({', '.join(js_cols)}) VALUES ({', '.join('?' * len(js_cols))})",
            js_rows,
        )
        dst.commit()
        return len(rows)
    finally:
        src.close()
        dst.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("port", type=int)
    ap.add_argument("--db", type=Path, default=ROOT / ".cache" / "v1_signoff" / "scratch.db")
    ap.add_argument(
        "--slice-from", type=Path, default=None, help="live DB to copy a job slice from (read-only)"
    )
    ap.add_argument("--jobs-per-query", type=int, default=300)
    args = ap.parse_args()
    db: Path = check_scratch_db(args.db, args.slice_from)  # before anything is deleted
    scrub_env()

    import httpx
    import uvicorn

    from joblens import llm as llm_mod
    from joblens.config import Settings
    from joblens.db import connect, migrate
    from joblens.llm import LLMClient
    from joblens.main import create_app
    from joblens.match import embed as E
    from joblens.match import feed as F
    from joblens.match.vectors import load_index
    from joblens.profile import api as profile_api
    from tests.test_match_retrieve import FakeEmbedder, make_db

    Settings.model_config["env_file"] = None
    llm_mod.load_keys = lambda: {}  # belt and braces: no code path in this process finds a real key
    db.parent.mkdir(parents=True, exist_ok=True)
    for p in (db, Path(f"{db}-wal"), Path(f"{db}-shm")):
        p.unlink(missing_ok=True)
    if args.slice_from:
        conn = connect(db)
        migrate(conn)
        conn.close()
        n = slice_jobs(args.slice_from, db, args.jobs_per_query)
    else:
        make_db(db).close()
        n = 30
    vroot = db.parent / "vectors"
    if vroot.exists():
        import shutil

        shutil.rmtree(vroot)
    fake = FakeEmbedder()
    E.run_embed(db, root=vroot, embedder=fake, log=lambda **k: None)
    index = load_index(vroot)
    F.get_index = lambda: index
    E.set_query_embedder(fake)

    settings = Settings(
        PUBLIC_BASE_URL=f"http://127.0.0.1:{args.port}", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=True
    )

    def stub_client(request=None) -> LLMClient:
        return LLMClient(
            "gemini:v1-signoff-stub",
            enabled=True,
            keys={"gemini": "stub"},
            transport=httpx.MockTransport(stub_handler),
        )

    app = create_app(settings)
    app.dependency_overrides[profile_api.get_llm_client] = stub_client  # /api/* routes (Depends)
    profile_api.get_llm_client = stub_client  # web routes call profile_api.get_llm_client(request) directly
    print(
        f"v1-signoff scratch server: {n} jobs, db {db}, http://127.0.0.1:{args.port}/ (LLM stubbed)",
        flush=True,
    )
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
