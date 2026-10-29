"""LLM resume parser for JobLens spike S3 (free providers only, cached on disk).

parse_text_llm(text, as_of=(2026, 10), offline=False) -> (profile | None, meta)
Provider chain (first that returns valid JSON wins; 429/5xx/timeouts rotate to the next):
  1. Google Generative Language API (GEMINI_API_KEY): gemini-3-flash-preview, gemini-flash-lite-latest,
     gemini-3.1-flash-lite. (The originally planned 2.5/2.0 flash models now 404 for this key.)
  2. OpenRouter (OPENROUTER_API_KEY), ':free' models only.
  3. OmniRoute local OpenAI-compatible gateway at http://127.0.0.1:20128/v1 (OMNIROUTE_API_KEY), auto/best-free.
Keys are read from ~/.hermes/.env with a tiny parser and never printed, logged or cached.
Cache: cache/<sha256(prompt_version + as_of + text)[:16]>.json holds {provider, model, latency_ms, profile}.
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CACHE = HERE / "cache"
ENV_PATH = Path.home() / ".hermes" / ".env"
PROMPT_VERSION = "v1"

GEMINI_MODELS = ["gemini-3-flash-preview", "gemini-flash-lite-latest", "gemini-3.1-flash-lite"]
OPENROUTER_MODELS = ["google/gemma-4-31b-it:free", "nvidia/nemotron-3-ultra-550b-a55b:free"]
OMNIROUTE_MODELS = ["auto/best-free"]

SCHEMA = {
    "type": "object",
    "properties": {
        "titles": {"type": "array", "items": {"type": "string"},
                   "description": "job titles held, most recent first, as written (no company names)"},
        "total_years_experience": {"type": "number"},
        "seniority": {"type": "string", "enum": ["intern", "junior", "mid", "senior", "lead", "executive"]},
        "skills": {"type": "array", "items": {"type": "string"}},
        "industries": {"type": "array", "items": {"type": "string"}},
        "education": {"type": "array", "items": {"type": "object", "properties": {
            "degree": {"type": "string"}, "institution": {"type": "string"}}}},
        "locations": {"type": "array", "items": {"type": "string"}},
        "links": {"type": "array", "items": {"type": "string"}},
        "email": {"type": ["string", "null"]},
    },
    "required": ["titles", "total_years_experience", "seniority", "skills", "industries", "education",
                 "locations", "links", "email"],
}

PROMPT = """You extract a structured candidate profile from a resume. Return ONLY JSON matching this JSON Schema:
{schema}

Rules:
- Today is {as_of}. Treat "Present"/"current"/"heute" as {as_of}.
- titles: every job title in work experience, most recent first, without company or location.
- total_years_experience: sum of paid work-experience date ranges, in years with one decimal. Merge overlapping
  ranges. Exclude education, internships during study only if listed under education, articleship or student
  teaching listed under education. Do not trust a self-reported total if the dates disagree.
- seniority: one of intern, junior, mid, senior, lead, executive, judged from the most recent title and years.
  "Head", "Lead", "Principal" -> lead; Director/VP/C-level -> executive; plain titles with <2y junior, 2-7y mid,
  7y+ senior.
- skills: concrete skills, tools, methods and certifications the resume explicitly mentions (skills section AND
  experience bullets). Use short canonical names (e.g. "AWS", "A/B Testing", "Epic EHR"). No soft skills.
- links: URLs/profiles without scheme or www. locations: "City, Region, Country" where possible.
- Never invent facts not in the text.

RESUME:
<<<
{text}
>>>"""


def _env() -> dict[str, str]:
    out: dict[str, str] = {}
    if ENV_PATH.exists():
        for ln in ENV_PATH.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:export\s+)?([A-Z0-9_]+)\s*=\s*(.*)", ln)
            if m:
                out[m.group(1)] = m.group(2).strip().strip("'\"")
    return out


def _parse_json(s: str) -> dict | None:
    s = s.strip()
    s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s)
    try:
        v = json.loads(s)
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", s, re.DOTALL)
        if not m:
            return None
        try:
            v = json.loads(m.group(0))
        except json.JSONDecodeError:
            return None
    return v if isinstance(v, dict) and "titles" in v else None


def _gemini(key: str, model: str, prompt: str) -> str:
    import httpx

    r = httpx.post(
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent",
        headers={"x-goog-api-key": key},
        json={"contents": [{"parts": [{"text": prompt}]}],
              "generationConfig": {"responseMimeType": "application/json", "temperature": 0}},
        timeout=60,
    )
    r.raise_for_status()
    return r.json()["candidates"][0]["content"]["parts"][0]["text"]


def _openai_compat(base: str, key: str, model: str, prompt: str) -> str:
    import httpx

    r = httpx.post(
        f"{base}/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json={"model": model, "temperature": 0, "response_format": {"type": "json_object"},
              "messages": [{"role": "user", "content": prompt}]},
        timeout=90,
    )
    r.raise_for_status()
    return r.json()["choices"][0]["message"]["content"]


def _providers():
    env = _env()
    if env.get("GEMINI_API_KEY"):
        for m in GEMINI_MODELS:
            yield "gemini", m, lambda p, m=m: _gemini(env["GEMINI_API_KEY"], m, p)
    if env.get("OPENROUTER_API_KEY"):
        for m in OPENROUTER_MODELS:
            assert m.endswith(":free")
            yield "openrouter", m, lambda p, m=m: _openai_compat("https://openrouter.ai/api/v1",
                                                                 env["OPENROUTER_API_KEY"], m, p)
    if env.get("OMNIROUTE_API_KEY"):
        for m in OMNIROUTE_MODELS:
            yield "omniroute", m, lambda p, m=m: _openai_compat("http://127.0.0.1:20128/v1",
                                                                env["OMNIROUTE_API_KEY"], m, p)


def cache_path(text: str, as_of: tuple[int, int]) -> Path:
    h = hashlib.sha256(f"{PROMPT_VERSION}|{as_of}|{text}".encode()).hexdigest()[:16]
    return CACHE / f"{h}.json"


def parse_text_llm(text: str, as_of: tuple[int, int] = (2026, 10), offline: bool = False):
    cp = cache_path(text, as_of)
    if cp.exists():
        c = json.loads(cp.read_text(encoding="utf-8"))
        return c["profile"], {"provider": c["provider"], "model": c["model"], "latency_ms": c["latency_ms"],
                              "cached": True}
    if offline:
        return None, {"provider": None, "error": "offline and no cache"}
    prompt = PROMPT.format(schema=json.dumps(SCHEMA), as_of=f"{as_of[0]}-{as_of[1]:02d}", text=text)
    errors = []
    for prov, model, call in _providers():
        t0 = time.perf_counter()
        try:
            raw = call(prompt)
        except Exception as e:  # noqa: BLE001 - rotate on 429/5xx/timeouts; never include request headers in errors
            code = getattr(getattr(e, "response", None), "status_code", None)
            errors.append(f"{prov}/{model}: {type(e).__name__} {code or ''}".strip())
            continue
        ms = round((time.perf_counter() - t0) * 1000)
        prof = _parse_json(raw)
        if prof is None:
            errors.append(f"{prov}/{model}: bad json")
            continue
        CACHE.mkdir(exist_ok=True)
        cp.write_text(json.dumps({"provider": prov, "model": model, "latency_ms": ms, "prompt_version": PROMPT_VERSION,
                                  "profile": prof}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return prof, {"provider": prov, "model": model, "latency_ms": ms, "cached": False, "errors": errors}
    return None, {"provider": None, "errors": errors}


if __name__ == "__main__":
    import sys

    from parse_rules import extract_text

    for p in sys.argv[1:]:
        prof, meta = parse_text_llm(extract_text(p))
        print(json.dumps({"meta": meta, "profile": prof}, indent=2, ensure_ascii=False))
