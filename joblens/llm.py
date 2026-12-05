"""Free-tier LLM client (DR-004): a provider/model chain with rotation, cooldowns, a SQLite cache and a kill switch.

- The chain is configuration: JOBLENS_LLM_MODELS is a comma-separated list of `provider:model` entries, where
  provider is nvidia (NVIDIA API Catalog, free Nemotron endpoints), groq (free tier), gemini / gemini2, openrouter
  or omniroute (an OpenAI-compatible gateway). OpenRouter entries must end in ':free'; anything else is skipped, so a
  typo can't spend money.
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
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

import httpx

log = logging.getLogger("joblens.llm")

# Nemotron only (Saumya, 2026-12-04): NVIDIA's free API Catalog endpoints, largest first. OpenRouter and Gemini are
# no longer in the default chain; their providers stay supported through JOBLENS_LLM_MODELS. Model ids checked
# against https://integrate.api.nvidia.com/v1/models on 2026-12-03. Without NVIDIA_API_KEY the chain is empty and AI
# features return None (each caller's no-AI fallback applies).
DEFAULT_MODELS = (
    "nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b,"
    "nvidia:nvidia/nemotron-3-ultra-550b-a55b,"
    "nvidia:nvidia/nemotron-3.5-lightning-30b-a3b"
)
GEMINI_BASE = "https://generativelanguage.googleapis.com/v1beta"
OPENROUTER_BASE = "https://openrouter.ai/api/v1"
NVIDIA_BASE = "https://integrate.api.nvidia.com/v1"
GROQ_BASE = "https://api.groq.com/openai/v1"
OMNIROUTE_BASE = "http://127.0.0.1:20128/v1"
# gemini2 = the same Gemini API on a second Google project (GOOGLE_API_KEY): free-tier quotas are per project and
# per model, so it doubles the free daily allowance without any paid tier.
KEY_ENV = {
    "nvidia": "NVIDIA_API_KEY",
    "groq": "GROQ_API_KEY",
    "gemini": "GEMINI_API_KEY",
    "gemini2": "GOOGLE_API_KEY",
    "openrouter": "OPENROUTER_API_KEY",
    "omniroute": "OMNIROUTE_API_KEY",
}
GEMINI_PROVIDERS = ("gemini", "gemini2")
# Providers whose endpoint accepts response_format=json_object. NVIDIA's endpoints vary by model, so it gets a JSON-only
# system message instead and the answer goes through parse_json_text (reasoning blocks stripped).
JSON_MODE_PROVIDERS = ("openrouter", "omniroute", "groq")
JSON_ONLY_SYSTEM = "Answer with exactly one JSON object and nothing else: no prose, no code fences."
# 60 s since DR-034: the Nemotron chain answers a tailoring prompt in about 40 s (measured 2026-12-05).
CALL_TIMEOUT_S = 60.0
NVIDIA_THINKING_ENV = "JOBLENS_NVIDIA_THINKING"


def nvidia_thinking() -> bool:
    """Whether NVIDIA calls leave the model's reasoning pass on (JOBLENS_NVIDIA_THINKING=1). Off by default."""
    return os.environ.get(NVIDIA_THINKING_ENV, "0").strip().lower() in ("1", "true", "yes", "on")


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
    s = re.sub(r"<think>.*?</think>", "", s, flags=re.DOTALL)  # reasoning models (Nemotron) may prepend one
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

    def _call(
        self,
        client: httpx.Client,
        spec: ModelSpec,
        prompt: str,
        temperature: float,
        timeout_s: float | None = None,
    ) -> tuple[str, dict[str, int]]:
        """One provider call: (answer text, usage). usage has `http_status` and, when the provider reports them,
        `input_tokens` / `output_tokens` (Gemini `usageMetadata`, OpenAI-style `usage`)."""
        key = self.keys[spec.provider]
        # a shorter read timeout for this call only, when the caller's deadline is nearer than the client's
        extra: dict[str, Any] = (
            {"timeout": httpx.Timeout(timeout_s, connect=min(10.0, timeout_s))} if timeout_s else {}
        )
        if spec.provider in GEMINI_PROVIDERS:
            r = client.post(
                f"{GEMINI_BASE}/models/{spec.model}:generateContent",
                headers={"x-goog-api-key": key},
                **extra,
                json={
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {"responseMimeType": "application/json", "temperature": temperature},
                },
            )
            r.raise_for_status()
            body = r.json()
            parts = body["candidates"][0]["content"]["parts"]
            text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
            meta = body.get("usageMetadata") if isinstance(body, dict) else None
            return text, _usage(r.status_code, meta, "promptTokenCount", "candidatesTokenCount")
        base = {
            "openrouter": OPENROUTER_BASE,
            "nvidia": NVIDIA_BASE,
            "groq": GROQ_BASE,
        }.get(spec.provider) or self.omniroute_base.rstrip("/")
        headers = {"Authorization": f"Bearer {key}"}
        if spec.provider == "openrouter":
            headers |= {"HTTP-Referer": "https://joblens.club", "X-Title": "JobLens"}
        payload: dict[str, Any] = {
            "model": spec.model,
            "temperature": temperature,
            "messages": [{"role": "user", "content": prompt}],
        }
        if spec.provider == "nvidia" and not nvidia_thinking():
            # Nemotron reasons before it answers unless told not to: 12 to 34 s a call with it, 2 to 5 s without
            # (measured 2026-12-05 on the jdfit prompts, same labelled-set accuracy; evals/jdfit/NOTES.md).
            payload["chat_template_kwargs"] = {"enable_thinking": False}
        if spec.provider in JSON_MODE_PROVIDERS:
            payload["response_format"] = {"type": "json_object"}
        else:
            payload["messages"].insert(0, {"role": "system", "content": JSON_ONLY_SYSTEM})
        r = client.post(f"{base}/chat/completions", headers=headers, json=payload, **extra)
        r.raise_for_status()
        body = r.json()
        text = body["choices"][0]["message"]["content"] or ""
        meta = body.get("usage") if isinstance(body, dict) else None
        return text, _usage(r.status_code, meta, "prompt_tokens", "completion_tokens")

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
        trace_id = str(uuid.uuid4())  # one $ai_trace_id per call; each attempt below is one $ai_generation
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
                    _track_generation(trace_id, spec, kind, "cooling")
                    continue
                t0 = time.perf_counter()
                # The call may not outlive the caller's deadline (a serverless step has a hard time limit, DR-034).
                left = max(1.0, deadline_s - (now - start))
                cut_short = left < self.timeout_s
                try:
                    text, usage = self._call(
                        client, spec, prompt, temperature, timeout_s=left if cut_short else None
                    )
                except (httpx.HTTPError, KeyError, IndexError, TypeError, ValueError) as exc:
                    secs, why = self._cooldown_for(exc)
                    if cut_short and isinstance(exc, httpx.TimeoutException):
                        secs, why = (
                            0.0,
                            "deadline reached",
                        )  # our deadline, not the model's fault: no cooldown
                    if secs:
                        _cool(spec.name, secs, self.clock())
                    errors.append(f"{spec.name}: {why}")
                    log.info("llm rotate", extra={"model": spec.name, "reason": why})
                    _track_generation(
                        trace_id, spec, kind, _outcome_for(exc), time.perf_counter() - t0, _status_of(exc)
                    )
                    continue
                elapsed = time.perf_counter() - t0
                ms = round(elapsed * 1000)
                data = parse_json_text(text)
                if data is None or (validate is not None and not validate(data)):
                    errors.append(f"{spec.name}: invalid JSON answer")
                    _track_generation(
                        trace_id, spec, kind, "bad_json", elapsed, usage.get("http_status"), usage
                    )
                    continue
                _track_generation(trace_id, spec, kind, "ok", elapsed, usage.get("http_status"), usage)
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


# ---------------------------------------------------------------------- analytics ($ai_generation, spec section 6.1)


def _usage(status: int, meta: Any, input_key: str, output_key: str) -> dict[str, int]:
    out = {"http_status": int(status)}
    if isinstance(meta, dict):
        for src, dst in ((input_key, "input_tokens"), (output_key, "output_tokens")):
            value = meta.get(src)
            if isinstance(value, int) and not isinstance(value, bool):
                out[dst] = value
    return out


def _status_of(exc: Exception) -> int | None:
    return exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else None


def _outcome_for(exc: Exception) -> str:
    """429 / 5xx / timeout for the provider failing, bad_json for an answer of the wrong shape, else `error`
    (404, 401/403, other 4xx, connection errors)."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code == 429:
            return "429"
        if code >= 500:
            return "5xx"
        return "error"
    if isinstance(exc, httpx.TimeoutException):
        return "timeout"
    if isinstance(exc, httpx.HTTPError):
        return "error"
    return "bad_json"  # KeyError/IndexError/TypeError/ValueError: the response body wasn't the expected JSON


def _track_generation(
    trace_id: str,
    spec: ModelSpec,
    kind: str,
    outcome: str,
    latency_s: float | None = None,
    http_status: int | None = None,
    usage: dict[str, int] | None = None,
) -> None:
    """One `$ai_generation` per attempt (PostHog LLM analytics in privacy mode): model, provider, latency in seconds,
    status, token counts and outcome. Never the prompt or the answer (`$ai_input` / `$ai_output_choices`). A no-op
    while analytics is off (the CLI, timers and evals never turn it on)."""
    from joblens import analytics

    if not analytics.enabled():
        return
    props: dict[str, Any] = {
        "$ai_trace_id": trace_id,
        "$ai_model": spec.model,
        "$ai_provider": spec.provider,
        "outcome": outcome,
        "kind": kind,
        "cached": False,
    }
    if latency_s is not None:
        props["$ai_latency"] = round(float(latency_s), 3)
    if http_status is not None:
        props["$ai_http_status"] = http_status
    if usage:
        if "input_tokens" in usage:
            props["$ai_input_tokens"] = usage["input_tokens"]
        if "output_tokens" in usage:
            props["$ai_output_tokens"] = usage["output_tokens"]
    analytics.track("$ai_generation", props=props)
