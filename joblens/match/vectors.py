"""On-disk vector store for job embeddings (DR-005), plus the per-process read-only index used by retrieval.

Layout under data/vectors/ (override with JOBLENS_VECTORS_DIR):

- manifest.json: model, dim, version, and the ordered segment lists below. Written atomically (tmp + rename);
  readers reload when its mtime changes.
- title_vec_NNNNN.npy (n x 384 float16): one row per UNIQUE normalized title (titles repeat a lot).
  title_keys_NNNNN.json: the normalized titles of those rows, in order. Global title row = offset of the segment
  plus the row inside it.
- title_map_NNNNN.npy (m x 3 int64): job_id, global title row, crc32 of the normalized title. A job can appear in
  several maps (its title changed); the last mapping wins.
- body_vec_NNNNN.npy (n x 384 float16) + body_ids_NNNNN.npy (n int64): one row per job, ~500 chars of
  description with company boilerplate stripped. body_empty_NNNNN.npy lists jobs with no usable description, so
  the embedder doesn't retry them.

Segments are only appended (each embed run or every few thousand rows adds one); closed or hidden jobs are filtered
at query time by SQL, so nothing is deleted until `joblens embed --rebuild` compacts everything into one segment
per kind. Readers mmap the segments (mmap_mode='r') and convert chunks to float32 for the dot products.
"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from joblens.config import PROJECT_ROOT

MODEL_NAME = "BAAI/bge-small-en-v1.5"
DIM = 384
CHUNK = 16384  # rows converted float16 -> float32 at a time


def vectors_dir() -> Path:
    return Path(os.environ.get("JOBLENS_VECTORS_DIR") or PROJECT_ROOT / "data" / "vectors")


def _empty_manifest() -> dict[str, Any]:
    return {
        "model": MODEL_NAME,
        "dim": DIM,
        "version": 0,
        "next_seq": 1,
        "updated_at": None,
        "title_segments": [],  # {"vec", "keys", "rows"}
        "title_maps": [],  # {"file", "rows"}
        "body_segments": [],  # {"vec", "ids", "rows", "empty"?, "empty_rows"?}
    }


class VectorStore:
    """Writer side. Only one writer at a time: hold `lock()` (an flock on .lock) around any append/compact."""

    def __init__(self, root: Path | None = None):
        self.root = Path(root or vectors_dir())
        self.root.mkdir(parents=True, exist_ok=True)
        self.manifest = self._read_manifest()

    # -- manifest -------------------------------------------------------------------------------------------
    def _read_manifest(self) -> dict[str, Any]:
        path = self.root / "manifest.json"
        if not path.exists():
            return _empty_manifest()
        m = json.loads(path.read_text())
        if m.get("model") != MODEL_NAME or m.get("dim") != DIM:
            raise RuntimeError(
                f"vector store {self.root} was built with {m.get('model')}; run embed --rebuild"
            )
        return m

    def _write_manifest(self) -> None:
        self.manifest["version"] = int(self.manifest.get("version", 0)) + 1
        self.manifest["updated_at"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        tmp = self.root / "manifest.json.tmp"
        tmp.write_text(json.dumps(self.manifest, indent=1))
        os.replace(tmp, self.root / "manifest.json")

    def _seq(self) -> str:
        n = int(self.manifest.get("next_seq", 1))
        self.manifest["next_seq"] = n + 1
        return f"{n:05d}"

    def _save_npy(self, name: str, arr: np.ndarray) -> None:
        tmp = self.root / (name + ".tmp")
        with open(tmp, "wb") as fh:
            np.save(fh, arr)
        os.replace(tmp, self.root / name)

    def lock(self):
        import fcntl

        fh = open(self.root / ".lock", "w")  # noqa: SIM115 - released by the context manager below

        class _Lock:
            def __enter__(self_inner):
                try:
                    fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError as exc:
                    fh.close()
                    raise RuntimeError("another `joblens embed` holds the vector store lock") from exc
                return self

            def __exit__(self_inner, *exc):
                fcntl.flock(fh, fcntl.LOCK_UN)
                fh.close()

        return _Lock()

    # -- reads used by the embedder -------------------------------------------------------------------------
    @property
    def n_titles(self) -> int:
        return sum(s["rows"] for s in self.manifest["title_segments"])

    def title_key_rows(self) -> dict[str, int]:
        out: dict[str, int] = {}
        off = 0
        for seg in self.manifest["title_segments"]:
            keys = json.loads((self.root / seg["keys"]).read_text())
            for i, k in enumerate(keys):
                out[k] = off + i
            off += seg["rows"]
        return out

    def title_job_map(self) -> dict[int, tuple[int, int]]:
        """job_id -> (title row, crc) with the last mapping winning."""
        out: dict[int, tuple[int, int]] = {}
        for seg in self.manifest["title_maps"]:
            arr = np.load(self.root / seg["file"])
            for jid, row, crc in arr.tolist():
                out[jid] = (row, crc)
        return out

    def body_done_ids(self) -> set[int]:
        done: set[int] = set()
        for seg in self.manifest["body_segments"]:
            if seg.get("rows"):
                done.update(np.load(self.root / seg["ids"]).tolist())
            if seg.get("empty"):
                done.update(np.load(self.root / seg["empty"]).tolist())
        return done

    # -- appends --------------------------------------------------------------------------------------------
    def append_titles(
        self, keys: list[str], vecs: np.ndarray | None, job_map: list[tuple[int, int, int]]
    ) -> None:
        """Add title vectors for new unique `keys` (rows numbered after the existing ones) and job mappings."""
        seq = self._seq()
        if keys:
            assert vecs is not None and vecs.shape == (len(keys), DIM)
            self._save_npy(f"title_vec_{seq}.npy", np.ascontiguousarray(vecs, dtype=np.float16))
            (self.root / f"title_keys_{seq}.json").write_text(json.dumps(keys, ensure_ascii=False))
            self.manifest["title_segments"].append(
                {"vec": f"title_vec_{seq}.npy", "keys": f"title_keys_{seq}.json", "rows": len(keys)}
            )
        if job_map:
            self._save_npy(f"title_map_{seq}.npy", np.asarray(job_map, dtype=np.int64).reshape(-1, 3))
            self.manifest["title_maps"].append({"file": f"title_map_{seq}.npy", "rows": len(job_map)})
        if keys or job_map:
            self._write_manifest()

    def append_bodies(
        self, ids: list[int], vecs: np.ndarray | None, empty_ids: list[int] | None = None
    ) -> None:
        seq = self._seq()
        seg: dict[str, Any] = {"rows": len(ids)}
        if ids:
            assert vecs is not None and vecs.shape == (len(ids), DIM)
            self._save_npy(f"body_vec_{seq}.npy", np.ascontiguousarray(vecs, dtype=np.float16))
            self._save_npy(f"body_ids_{seq}.npy", np.asarray(ids, dtype=np.int64))
            seg.update(vec=f"body_vec_{seq}.npy", ids=f"body_ids_{seq}.npy")
        if empty_ids:
            self._save_npy(f"body_empty_{seq}.npy", np.asarray(list(empty_ids), dtype=np.int64))
            seg.update(empty=f"body_empty_{seq}.npy", empty_rows=len(empty_ids))
        if ids or empty_ids:
            self.manifest["body_segments"].append(seg)
            self._write_manifest()

    # -- compaction -----------------------------------------------------------------------------------------
    def compact(self, keep_job_ids: set[int]) -> dict[str, int]:
        """Rewrite everything as one segment per kind, keeping only `keep_job_ids` (e.g. the visible jobs)."""
        old_files = self._all_files()
        tmap = {j: rc for j, rc in self.title_job_map().items() if j in keep_job_ids}
        used_rows = sorted({row for row, _ in tmap.values()})
        title_vecs = _concat(
            [np.load(self.root / s["vec"], mmap_mode="r") for s in self.manifest["title_segments"]]
        )
        keys_all: list[str] = []
        for seg in self.manifest["title_segments"]:
            keys_all.extend(json.loads((self.root / seg["keys"]).read_text()))
        new_row = {old: i for i, old in enumerate(used_rows)}
        new_keys = [keys_all[r] for r in used_rows]
        new_tvecs = np.asarray(title_vecs[used_rows], dtype=np.float16) if used_rows else None
        new_map = [(j, new_row[row], crc) for j, (row, crc) in sorted(tmap.items())]

        b_ids: list[int] = []
        b_rows: list[np.ndarray] = []
        empty: set[int] = set()
        last: dict[int, tuple[int, int]] = {}
        segs = []
        for seg in self.manifest["body_segments"]:
            if seg.get("rows"):
                ids = np.load(self.root / seg["ids"])
                segs.append(np.load(self.root / seg["vec"], mmap_mode="r"))
                for i, j in enumerate(ids.tolist()):
                    last[j] = (len(segs) - 1, i)
                    empty.discard(j)
            if seg.get("empty"):
                for j in np.load(self.root / seg["empty"]).tolist():
                    empty.add(j)
                    last.pop(j, None)
        for j in sorted(last):
            if j in keep_job_ids:
                s, i = last[j]
                b_ids.append(j)
                b_rows.append(np.asarray(segs[s][i], dtype=np.float16))
        empty_keep = sorted(j for j in empty if j in keep_job_ids)

        fresh = _empty_manifest()
        fresh["version"] = self.manifest.get("version", 0)
        fresh["next_seq"] = self.manifest.get("next_seq", 1)
        self.manifest = fresh
        # Write the new segments, then the manifest; old files are removed only after the switch.
        seq = self._seq()
        if new_keys and new_tvecs is not None:
            self._save_npy(f"title_vec_{seq}.npy", new_tvecs)
            (self.root / f"title_keys_{seq}.json").write_text(json.dumps(new_keys, ensure_ascii=False))
            self.manifest["title_segments"].append(
                {"vec": f"title_vec_{seq}.npy", "keys": f"title_keys_{seq}.json", "rows": len(new_keys)}
            )
        if new_map:
            self._save_npy(f"title_map_{seq}.npy", np.asarray(new_map, dtype=np.int64).reshape(-1, 3))
            self.manifest["title_maps"].append({"file": f"title_map_{seq}.npy", "rows": len(new_map)})
        seg: dict[str, Any] = {"rows": len(b_ids)}
        if b_ids:
            self._save_npy(f"body_vec_{seq}.npy", np.stack(b_rows).astype(np.float16))
            self._save_npy(f"body_ids_{seq}.npy", np.asarray(b_ids, dtype=np.int64))
            seg.update(vec=f"body_vec_{seq}.npy", ids=f"body_ids_{seq}.npy")
        if empty_keep:
            self._save_npy(f"body_empty_{seq}.npy", np.asarray(empty_keep, dtype=np.int64))
            seg.update(empty=f"body_empty_{seq}.npy", empty_rows=len(empty_keep))
        if b_ids or empty_keep:
            self.manifest["body_segments"].append(seg)
        self._write_manifest()
        for f in old_files - self._all_files():
            (self.root / f).unlink(missing_ok=True)
        return {
            "titles": len(new_keys),
            "title_jobs": len(new_map),
            "bodies": len(b_ids),
            "empty": len(empty_keep),
        }

    def _all_files(self) -> set[str]:
        out: set[str] = set()
        for s in self.manifest["title_segments"]:
            out.update((s["vec"], s["keys"]))
        for s in self.manifest["title_maps"]:
            out.add(s["file"])
        for s in self.manifest["body_segments"]:
            out.update(v for k, v in s.items() if k in ("vec", "ids", "empty"))
        return out


def _concat(arrs: list[np.ndarray]) -> np.ndarray:
    if not arrs:
        return np.zeros((0, DIM), dtype=np.float16)
    if len(arrs) == 1:
        return arrs[0]
    return np.concatenate(arrs)


# ---------------------------------------------------------------------------------------------------------------
# Reader: the per-process index
# ---------------------------------------------------------------------------------------------------------------


@dataclass
class VectorIndex:
    """Read-only view used at query time. `job_ids` is sorted; `title_row`/`body_row` are aligned with it
    (`body_row` = -1 when the job has no body vector yet: dense similarity then falls back to the title)."""

    title_segs: list[np.ndarray]
    body_segs: list[np.ndarray]
    job_ids: np.ndarray
    title_row: np.ndarray
    body_row: np.ndarray
    version: int = 0
    stamp: tuple = ()
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def n_jobs(self) -> int:
        return int(self.job_ids.size)

    @property
    def n_bodies(self) -> int:
        return int((self.body_row >= 0).sum())

    @classmethod
    def empty(cls) -> VectorIndex:
        z = np.zeros(0, dtype=np.int64)
        return cls([], [], z, z, z)

    @classmethod
    def from_arrays(
        cls,
        title_vecs: np.ndarray,
        title_job_ids: np.ndarray,
        title_rows: np.ndarray,
        body_vecs: np.ndarray | None = None,
        body_ids: np.ndarray | None = None,
    ) -> VectorIndex:
        """Build an in-memory index (tests, and the loader below)."""
        body_vecs = np.zeros((0, DIM), dtype=np.float16) if body_vecs is None else body_vecs
        body_ids = np.zeros(0, dtype=np.int64) if body_ids is None else np.asarray(body_ids, dtype=np.int64)
        return cls._build(
            [title_vecs], [body_vecs], np.asarray(title_job_ids), np.asarray(title_rows), body_ids
        )

    @classmethod
    def _build(cls, tsegs, bsegs, t_ids, t_rows, b_ids, **kw) -> VectorIndex:
        t_ids = np.asarray(t_ids, dtype=np.int64)
        t_rows = np.asarray(t_rows, dtype=np.int64)
        # last mapping wins: unique on the reversed arrays
        if t_ids.size:
            rev_ids = t_ids[::-1]
            uniq, idx = np.unique(rev_ids, return_index=True)
            job_ids = uniq
            title_row = t_rows[::-1][idx]
        else:
            job_ids = np.zeros(0, dtype=np.int64)
            title_row = np.zeros(0, dtype=np.int64)
        body_row = np.full(job_ids.size, -1, dtype=np.int64)
        b_ids = np.asarray(b_ids, dtype=np.int64)
        if b_ids.size and job_ids.size:
            rows = np.arange(b_ids.size, dtype=np.int64)
            rev = b_ids[::-1]
            ub, bi = np.unique(rev, return_index=True)
            brow = rows[::-1][bi]
            pos = np.searchsorted(job_ids, ub)
            ok = (pos < job_ids.size) & (job_ids[np.minimum(pos, job_ids.size - 1)] == ub)
            body_row[pos[ok]] = brow[ok]
        return cls(list(tsegs), list(bsegs), job_ids, title_row, body_row, **kw)

    # -- similarity -----------------------------------------------------------------------------------------
    @staticmethod
    def _sims(segs: list[np.ndarray], Q: np.ndarray) -> np.ndarray:
        """max over query rows of cosine(segment row, query), float32, concatenated over segments."""
        Qt = np.asarray(Q, dtype=np.float32).reshape(-1, DIM).T
        parts = []
        for seg in segs:
            for i in range(0, seg.shape[0], CHUNK):
                block = np.asarray(seg[i : i + CHUNK], dtype=np.float32) @ Qt
                parts.append(block.max(axis=1) if block.shape[1] > 1 else block[:, 0])
        return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)

    def dense(
        self, title_q: np.ndarray, body_q: np.ndarray | None
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Per job (aligned with job_ids): title sim, body sim (NaN when missing) and the fused dense score
        0.7*title + 0.3*body (title alone when the body vector is missing)."""
        if not self.job_ids.size:
            z = np.zeros(0, dtype=np.float32)
            return z, z, z
        tsim = self._sims(self.title_segs, title_q)[self.title_row]
        bsim = np.full(self.job_ids.size, np.nan, dtype=np.float32)
        has = self.body_row >= 0
        if body_q is not None and has.any():
            bs = self._sims(self.body_segs, body_q)
            bsim[has] = bs[self.body_row[has]]
        fused = np.where(has, 0.7 * tsim + 0.3 * np.nan_to_num(bsim), tsim).astype(np.float32)
        return tsim, bsim, fused

    def title_sims_for(self, ids: np.ndarray, Q: np.ndarray) -> np.ndarray:
        """Cosine of each job's title vector with EACH query row: shape (len(ids), n_queries), NaN when the job
        has no title vector. Used to weigh the target titles separately for the (few hundred) candidates."""
        Q = np.asarray(Q, dtype=np.float32).reshape(-1, DIM)
        ids = np.asarray(ids, dtype=np.int64)
        out = np.full((ids.size, Q.shape[0]), np.nan, dtype=np.float32)
        pos = self.positions(ids)
        ok = np.flatnonzero(pos >= 0)
        if not ok.size or not self.title_segs:
            return out
        rows = self.title_row[pos[ok]]
        offs = np.cumsum([0] + [s.shape[0] for s in self.title_segs])
        seg = np.searchsorted(offs, rows, side="right") - 1
        vecs = np.zeros((ok.size, DIM), dtype=np.float32)
        for si in np.unique(seg):
            sel = np.flatnonzero(seg == si)
            vecs[sel] = np.asarray(self.title_segs[si][rows[sel] - offs[si]], dtype=np.float32)
        out[ok] = vecs @ Q.T
        return out

    def body_sims_for(self, ids: np.ndarray, q: np.ndarray) -> np.ndarray:
        """Cosine of each job's body vector with the body query `q`: shape (len(ids),), NaN when the job has no
        body vector (yet). The same values dense() returns for those jobs, without scanning every body."""
        ids = np.asarray(ids, dtype=np.int64)
        out = np.full(ids.size, np.nan, dtype=np.float32)
        pos = self.positions(ids)
        ok = np.flatnonzero(pos >= 0)
        if not ok.size or not self.body_segs:
            return out
        rows = self.body_row[pos[ok]]
        has = rows >= 0
        ok, rows = ok[has], rows[has]
        if not ok.size:
            return out
        offs = np.cumsum([0] + [s.shape[0] for s in self.body_segs])
        seg = np.searchsorted(offs, rows, side="right") - 1
        vecs = np.zeros((ok.size, DIM), dtype=np.float32)
        for si in np.unique(seg):
            sel = np.flatnonzero(seg == si)
            vecs[sel] = np.asarray(self.body_segs[si][rows[sel] - offs[si]], dtype=np.float32)
        out[ok] = vecs @ np.asarray(q, dtype=np.float32).reshape(DIM)
        return out

    def positions(self, ids: np.ndarray) -> np.ndarray:
        """Index into job_ids for each id, or -1."""
        ids = np.asarray(ids, dtype=np.int64)
        if not self.job_ids.size:
            return np.full(ids.size, -1, dtype=np.int64)
        pos = np.searchsorted(self.job_ids, ids)
        pos_c = np.minimum(pos, self.job_ids.size - 1)
        return np.where(self.job_ids[pos_c] == ids, pos_c, -1)


def load_index(root: Path | None = None) -> VectorIndex:
    root = Path(root or vectors_dir())
    path = root / "manifest.json"
    if not path.exists():
        return VectorIndex.empty()
    st = path.stat()
    m = json.loads(path.read_text())
    tsegs = [np.load(root / s["vec"], mmap_mode="r") for s in m["title_segments"]]
    maps = [np.load(root / s["file"]) for s in m["title_maps"]]
    tm = np.concatenate(maps) if maps else np.zeros((0, 3), dtype=np.int64)
    bsegs, bids = [], []
    for s in m["body_segments"]:
        if s.get("rows"):
            bsegs.append(np.load(root / s["vec"], mmap_mode="r"))
            bids.append(np.load(root / s["ids"]))
    b_ids = np.concatenate(bids) if bids else np.zeros(0, dtype=np.int64)
    return VectorIndex._build(
        tsegs,
        bsegs,
        tm[:, 0],
        tm[:, 1],
        b_ids,
        version=int(m.get("version", 0)),
        stamp=(st.st_mtime_ns, st.st_size),
        meta={"updated_at": m.get("updated_at"), "model": m.get("model")},
    )


_INDEX: dict[str, VectorIndex] = {}
_INDEX_LOCK = threading.Lock()


def get_index(root: Path | None = None) -> VectorIndex:
    """Lazy per-process singleton (mmap), reloaded when manifest.json changes."""
    root = Path(root or vectors_dir())
    key = str(root)
    path = root / "manifest.json"
    try:
        st = path.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        stamp = ()
    cur = _INDEX.get(key)
    if cur is not None and cur.stamp == stamp:
        return cur
    with _INDEX_LOCK:
        cur = _INDEX.get(key)
        if cur is None or cur.stamp != stamp:
            cur = load_index(root) if stamp else VectorIndex.empty()
            _INDEX[key] = cur
        return cur
