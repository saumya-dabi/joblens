"""Free-tier LLM client (DR-004): a provider/model chain with rotation, cooldowns, a SQLite cache and a kill switch.

- The chain is configuration: JOBLENS_LLM_MODELS is a comma-separated list of `provider:model` entries, where
  provider is gemini, openrouter or omniroute (an OpenAI-compatible gateway). OpenRouter entries must end in
  ':free'; anything else is skipped, so a typo can't spend money.
- Each call tries the chain in order. 429, 404, 5xx, timeouts, transport errors, auth errors and unparseable JSON
  rotate to the next model. A 429 puts that model in a cooldown (Retry-After, else 60 s; a per-day quota message
  means 1 h); a 404 (retired model name) means 6 h; a 5xx or timeout 30 s; 401/403 1 h.
- Every successful response is cached in llm_cache under sha256(model + prompt). A later call with the same prompt
  is answered from the cache of the first model in chain order that has it, without any network call.
- settings.llm_enabled (JOBLENS_LLM_ENABLED=0) is a global kill switch: every call returns None, cache included.
- Keys come from the environment, else from ~/.hermes/.env (JOBLENS_SECRETS_FILE). They are sent only in headers
  and are never logged, cached or put in error messages.
- Each HTTP call has a 40 s timeout; a whole call stops trying new models after `deadline_s`.

Inspired by the model rotation in the JD Fit Engine (github.com/saumya-dabi, ai-portfolio/jdfit, same author, MIT): daily
quota 429s skip a model for an hour, and a malformed JSON answer falls through to the next model.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import sqlite3
import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("joblens.llm")

DEFAULT_MODELS = (
    "gemini:gemini-3.5-flash,"
    "gemini2:gemini-3.5-flash,"
    "gemini:gemini-3-flash-preview,"
    "gemini2:gemini-3-flash-preview,"
    "gemini:gemini-3.8-flash,"
    "gemini2:gemini-3.8-flash,"
    "gemini:gemini-3.1-flash-lite,"
    "gemini2:gemini-3.1-flash-lite,"
    "gemini:gemini-flash-lite-latest,"
    "gemini2:gemini-flash-lite-latest,"
    "gemini:gemini-3.5-flash-lite,"
    "gemini2:gemini-3.5-flash-lite"
)
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
OMNIROUTE_BASE = "http://127.0.0.1:20128/v1"
# gemini2 = the same Gemini API on a second Google project (GOOGLE_API_KEY): free-tier quotas are per project and
# per model, so it doubles the free daily allowance without any paid tier.
KEY_ENV = {
    "gemini": "GEMINI_API_KEY",
    "gemini2": "GOOGLE_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "omniroute": "OMNIROUTE_API_KEY",
}
GEMINI_PROVIDERS = ("gemini", "gemini2")
CALL_TIMEOUT_S = 40.0

COOLDOWN_429_S = 60.0
COOLDOWN_DAILY_S = 3600.0
COOLDOWN_404_S = 6 * 3600.0
COOLDOWN_5XX_S = 30.0
COOLDOWN_AUTH_S = 3600.0

_cooldowns: dict[str, float] = {}
_cooldown_lock = threading.Lock()


def reset_cooldowns() -> None:
    with _cooldown_lock:
        _cooldowns.clear()


def _cooling(name: str, now: float) -> bool:
    with _cooldown_lock:
        return _cooldowns.get(name, 0.0) > now


def _cool(name: str, seconds: float, now: float) -> None:
    with _cooldown_lock:
        _cooldowns[name] = max(_cooldowns.get(name, 0.0), now + seconds)


@dataclass(frozen=True)
class ModelSpec:
    provider: str
    model: str

    @property
    def name(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_models(spec: str | Iterable[str] | None) -> list[ModelSpec]:
    items = (spec.split(",") if isinstance(spec, str) else list(spec)) if spec else DEFAULT_MODELS.split(",")
    out: list[ModelSpec] = []
    for raw in items:
        raw = raw.strip()
        provider, _, model = raw.partition(":")
        provider = provider.strip().lower()
        if not model or provider not in KEY_ENV:
            log.warning("llm model entry ignored", extra={"entry": raw[:80]})
            continue
        if provider == "openrouter" and not model.endswith(":free"):
            log.warning("non-free OpenRouter model ignored (DR-004)", extra={"entry": raw[:80]})
            continue
        out.append(ModelSpec(provider, model.strip()))
    return out


def _parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return out
    for ln in lines:
        m = re.match(r"\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$", ln)
        if m:
            out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


@lru_cache(maxsize=4)
def _file_secrets(path: str) -> dict[str, str]:
    return _parse_env_file(Path(path))


def load_keys() -> dict[str, str]:
    """Provider -> API key, from the environment first, then the secrets file. Values are never logged."""
    path = os.environ.get("JOBLENS_SECRETS_FILE", str(Path.home() / ".hermes" / ".env"))
    file_vals = _file_secrets(path)
    keys = {}
    for provider, env in KEY_ENV.items():
        v = os.environ.get(env) or file_vals.get(env)
        if v:
            keys[provider] = v
    return keys


def cache_key(model_name: str, prompt: str) -> str:
    return hashlib.sha256((model_name + prompt).encode("utf-8")).hexdigest()


def parse_json_text(s: str) -> Any:
    """Parse a JSON answer, tolerating code fences and prose around one object."""
    s = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", s.strip())
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", s, re.DOTALL)
        if not m:
            return None
        try:
            return json.loads(m.group(0))
        except json.JSONDecodeError:
            return None


@dataclass
class LLMResult:
    data: Any
    model: str
    cached: bool
    latency_ms: int
    cache_key: str
    errors: list[str] = field(default_factory=list)


class LLMClient:
    def __init__(
        self,
        models: str | Iterable[str] | None = None,
        *,
        enabled: bool = True,
        keys: dict[str, str] | None = None,
        transport: httpx.BaseTransport | None = None,
        timeout_s: float = CALL_TIMEOUT_S,
        offline: bool = False,
        clock: Callable[[], float] = time.monotonic,
        omniroute_base: str | None = None,
        daily_calls_cap: int | None = None,
    ) -> None:
        self.models = parse_models(models)
        self.enabled = enabled
        self._keys = keys
        self.transport = transport
        self.timeout_s = min(timeout_s, CALL_TIMEOUT_S)
        self.offline = offline
        self.clock = clock
        self.omniroute_base = omniroute_base or os.environ.get("OMNIROUTE_BASE_URL", OMNIROUTE_BASE)
        self.daily_calls_cap = daily_calls_cap

    @classmethod
    def from_settings(cls, settings: Any, **kw: Any) -> LLMClient:
        cap = getattr(settings, "llm_daily_calls", 600)
        return cls(
            os.environ.get("JOBLENS_LLM_MODELS"),
            enabled=bool(settings.llm_enabled),
            daily_calls_cap=cap,
            **kw,
        )

    def all_cooling(self) -> bool:
        """True if every configured model in the chain is currently in cooldown."""
        if not self.enabled or self.offline or not self.models:
            return False
        now = self.clock()
        available = [m for m in self.models if m.provider in self.keys and not _cooling(m.name, now)]
        return len(available) == 0

    @property
    def keys(self) -> dict[str, str]:
        if self._keys is None:
            self._keys = load_keys()
        return self._keys

    # ------------------------------------------------------------------ cache

    def _cache_get(self, conn: sqlite3.Connection | None, prompt: str, validate) -> LLMResult | None:
        if conn is None or not self.models:
            return None
        keys = {cache_key(m.name, prompt): m.name for m in self.models}
        q = f"SELECT key, model, response FROM llm_cache WHERE key IN ({','.join('?' * len(keys))})"
        rows = {r[0]: (r[1], r[2]) for r in conn.execute(q, list(keys))}
        for key, name in keys.items():  # chain order
            if key in rows:
                data = parse_json_text(rows[key][1])
                if data is not None and (validate is None or validate(data)):
                    return LLMResult(data, name, True, 0, key)
        return None

    @staticmethod
    def _cache_put(conn: sqlite3.Connection | None, key: str, model: str, text: str, kind: str) -> None:
        if conn is None:
            return
        try:
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache(key, model, response, kind) VALUES (?, ?, ?, ?)",
                (key, model, text, kind),
            )
        except sqlite3.OperationalError:  # pre-0004 schema without the kind column
            conn.execute(
                "INSERT OR REPLACE INTO llm_cache(key, model, response) VALUES (?, ?, ?)", (key, model, text)
            )

    # ------------------------------------------------------------------ providers

    def _http(self) -> httpx.Client:
        return httpx.Client(transport=self.transport, timeout=httpx.Timeout(self.timeout_s, connect=10.0))

    def _call(self, client: httpx.Client, spec: ModelSpec, prompt: str, temperature: float) -> str:
        key = self.keys[spec.provider]
        if spec.provider in GEMINI_PROVIDERS:
            r = client.post(
                f"{GEMINI_BASE}/models/{spec.model}:generateContent",
                headers={"x-goog-api-key": key},
                json={
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": temperature},
                },
            )
            r.raise_for_status()
            parts = r.json()["candidates"][0]["content"]["parts"]
            return "".join(p.get("text", "") for p in parts if not p.get("thought"))
        base = OPENROUTER_BASE if spec.provider == "openrouter" else self.omniroute_base.rstrip("/")
        headers = {"Authorization": f"Bearer {key}"}
        if spec.provider == "openrouter":
            headers |= {"HTTP-Referer": "https://getjoblens.vercel.app", "X-Title": "JobLens"}
        r = client.post(
            f"{base}/chat/completions",
            headers=headers,
            json={
                "model": spec.model,
                "temperature": temperature,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"] or ""

    @staticmethod
    def _cooldown_for(exc: Exception) -> tuple[float, str]:
        if isinstance(exc, httpx.HTTPStatusError):
            code = exc.response.status_code
            if code == 429:
                body = exc.response.text[:2000].lower()
                if "perday" in body or "per day" in body or "daily" in body:
                    return COOLDOWN_DAILY_S, "HTTP 429 (daily quota)"
                retry = exc.response.headers.get("retry-after", "")
                secs = float(retry) if retry.replace(".", "", 1).isdigit() else COOLDOWN_429_S
                return min(max(secs, 5.0), COOLDOWN_DAILY_S), "HTTP 429"
            if code == 404:
                return COOLDOWN_404_S, "HTTP 404"
            if code in (401, 403):
                return COOLDOWN_AUTH_S, f"HTTP {code}"
            if code >= 500:
                return COOLDOWN_5XX_S, f"HTTP {code}"
            return 0.0, f"HTTP {code}"
        if isinstance(exc, httpx.TimeoutException):
            return COOLDOWN_5XX_S, "timeout"
        if isinstance(exc, httpx.TransportError):
            return COOLDOWN_5XX_S, type(exc).__name__
        return 0.0, f"bad response ({type(exc).__name__})"

    # ------------------------------------------------------------------ public

    def complete_json(
        self,
        prompt: str,
        *,
        conn: sqlite3.Connection | None = None,
        kind: str = "misc",
        validate: Callable[[Any], bool] | None = None,
        temperature: float = 0.0,
        deadline_s: float = 100.0,
    ) -> LLMResult | None:
        """JSON-mode completion through the chain. Returns None when disabled, offline with no cache hit, or
        when every model failed. `validate` rejects structurally wrong answers (rotates to the next model)."""
        if not self.enabled:
            return None
        if conn is not None and self.daily_calls_cap is not None:
            try:
                from joblens.trial import check_global_budget

                if not check_global_budget(conn, self.daily_calls_cap):
                    log.warning("daily AI budget exhausted", extra={"cap": self.daily_calls_cap})
                    return None
            except Exception:
                pass
        hit = self._cache_get(conn, prompt, validate)
        if hit is not None or self.offline:
            return hit
        errors: list[str] = []
        start = self.clock()
        with self._http() as client:
            for spec in self.models:
                now = self.clock()
                if now - start > deadline_s:
                    errors.append("deadline reached")
                    break
                if spec.provider not in self.keys:
                    continue
                if _cooling(spec.name, now):
                    errors.append(f"{spec.name}: cooling down")
                    continue
                t0 = time.perf_counter()
                try:
                    text = self._call(client, spec, prompt, temperature)
                except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                    secs, why = self._cooldown_for(exc)
                    if secs:
                        _cool(spec.name, secs, self.clock())
                    errors.append(f"{spec.name}: {why}")
                    log.info("llm rotate", extra={"model": spec.name, "reason": why})
                    continue
                ms = round((time.perf_counter() - t0) * 1000)
                data = parse_json_text(text)
                if data is None or (validate is not None and not validate(data)):
                    errors.append(f"{spec.name}: invalid JSON answer")
                    continue
                key = cache_key(spec.name, prompt)
                self._cache_put(conn, key, spec.name, text, kind)
                if conn is not None:
                    try:
                        from joblens.trial import record_global_ai_call

                        record_global_ai_call(conn)
                    except Exception:
                        pass
                log.info("llm ok", extra={"model": spec.name, "ms": ms, "rotations": len(errors)})
                return LLMResult(data, spec.name, False, ms, key, errors)
        log.warning("llm chain exhausted", extra={"errors": errors[-6:]})
        return None
