"""Minimal Turso client over the HTTP (Hrana v2 pipeline) API: no native driver, so it runs anywhere httpx does.

Values are sent as Hrana typed values (`bytes` as base64 blobs). The token is sent only in the Authorization header
and never logged or put in an error message.
"""

from __future__ import annotations

import base64
import os
import random
import time
from collections.abc import Sequence
from typing import Any

import httpx

TURSO_TABLES = (
    "CREATE TABLE IF NOT EXISTS jvec (job_id INTEGER PRIMARY KEY, title BLOB, body BLOB)",
    "CREATE TABLE IF NOT EXISTS jdesc (job_id INTEGER PRIMARY KEY, description_z BLOB)",  # zlib(utf-8),
)


class TursoError(RuntimeError):
    pass


RETRIES = 5  # attempts per pipeline on a dropped connection, 429 or 5xx (seen mid-load on 2026-12-04)
RETRY_STATUS = {429, 500, 502, 503, 504}


def _arg(v: Any) -> dict[str, Any]:
    if v is None:
        return {"type": "null"}
    if isinstance(v, bool):
        return {"type": "integer", "value": str(int(v))}
    if isinstance(v, int):
        return {"type": "integer", "value": str(v)}
    if isinstance(v, float):
        return {"type": "float", "value": v}
    if isinstance(v, bytes | bytearray | memoryview):
        return {"type": "blob", "base64": base64.b64encode(bytes(v)).decode().rstrip("=")}
    return {"type": "text", "value": str(v)}


def _value(v: dict[str, Any]) -> Any:
    t = v.get("type")
    if t == "null":
        return None
    if t == "integer":
        return int(v["value"])
    if t == "float":
        return float(v["value"])
    if t == "blob":
        s = v.get("base64", "")
        return base64.b64decode(s + "=" * (-len(s) % 4))
    return v.get("value")


class Turso:
    def __init__(
        self,
        url: str | None = None,
        token: str | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        timeout: float = 300.0,
    ) -> None:
        url = url or os.environ.get("TURSO_DATABASE_URL")
        token = token or os.environ.get("TURSO_AUTH_TOKEN")
        if not url or not token:
            raise TursoError("TURSO_DATABASE_URL / TURSO_AUTH_TOKEN not set")
        self.base = url.strip().replace("libsql://", "https://", 1).rstrip("/")
        self._client = httpx.Client(
            transport=transport, timeout=timeout, headers={"Authorization": f"Bearer {token.strip()}"}
        )

    def close(self) -> None:
        self._client.close()

    sleep = staticmethod(time.sleep)

    def _sleep(self, attempt: int) -> None:
        self.sleep(min(30.0, 2.0**attempt) * (0.5 + random.random()))

    def pipeline(self, stmts: Sequence[tuple[str, Sequence[Any]]]) -> list[dict[str, Any]]:
        """Run statements in one HTTP request (not a transaction). Raises TursoError on the first failed one."""
        if not stmts:
            return []
        reqs = [{"type": "execute", "stmt": {"sql": s, "args": [_arg(a) for a in args]}} for s, args in stmts]
        body = {"requests": [*reqs, {"type": "close"}]}
        # Retried whole: callers send upserts, deletes and reads, which are safe to repeat if a lost response had
        # in fact been applied. Do not send a non-idempotent statement through here.
        for attempt in range(RETRIES):
            last = attempt == RETRIES - 1
            try:
                r = self._client.post(f"{self.base}/v2/pipeline", json=body)
            except httpx.TransportError:
                if last:
                    raise
                self._sleep(attempt)
                continue
            if r.status_code in RETRY_STATUS and not last:
                self._sleep(attempt)
                continue
            break
        if r.status_code != 200:
            raise TursoError(f"HTTP {r.status_code} from Turso")
        out = []
        for item in r.json().get("results", [])[: len(stmts)]:
            if item.get("type") != "ok":
                raise TursoError((item.get("error") or {}).get("message", "statement failed")[:300])
            out.append(item["response"]["result"])
        return out

    def execute(self, sql: str, *args: Any) -> dict[str, Any]:
        return self.pipeline([(sql, list(args))])[0]

    @staticmethod
    def rows(result: dict[str, Any]) -> list[list[Any]]:
        return [[_value(v) for v in row] for row in result.get("rows", [])]

    def migrate(self) -> None:
        self.pipeline([(s, []) for s in TURSO_TABLES])
