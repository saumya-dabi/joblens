"""joblens.llm: rotation, cooldowns, SQLite cache, kill switch, free-only guard, no key leakage (mocked HTTP)."""

from __future__ import annotations

import json

import httpx
import pytest

from joblens import llm as llm_mod
from joblens.db import connect, migrate
from joblens.llm import LLMClient, cache_key, parse_models

KEYS = {"gemini": "test-gemini-key-SECRET", "openrouter": "test-or-key-SECRET", "omniroute": "test-om-SECRET"}
ANSWER = {"titles": ["Engineer"], "skills": ["Python"]}


@pytest.fixture(autouse=True)
def _reset():
    llm_mod.reset_cooldowns()
    yield
    llm_mod.reset_cooldowns()


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "llm.db")
    migrate(c)
    yield c
    c.close()


def gemini_ok(payload=ANSWER) -> httpx.Response:
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}]})


def openai_ok(payload=ANSWER) -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(payload)}}]})


class Recorder:
    def __init__(self, plan):
        self.plan = plan  # model name substring -> response factory or list of them
        self.calls: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        body = request.content.decode()
        for needle, resp in self.plan.items():
            if needle in str(request.url) or needle in body:
                r = resp.pop(0) if isinstance(resp, list) else resp
                return r() if callable(r) else r
        return httpx.Response(500)

    def models_called(self) -> list[str]:
        out = []
        for r in self.calls:
            if "generateContent" in str(r.url):
                out.append(str(r.url).split("/models/")[1].split(":")[0])
            else:
                out.append(json.loads(r.content)["model"])
        return out


def client(rec: Recorder, models: str, **kw) -> LLMClient:
    return LLMClient(models, keys=KEYS, transport=httpx.MockTransport(rec), **kw)


def test_parse_models_free_only_and_provider_check():
    specs = parse_models(
        "gemini:a, openrouter:paid/model, openrouter:x/y:free, bogus:z, omniroute:auto/best-free"
    )
    assert [s.name for s in specs] == ["gemini:a", "openrouter:x/y:free", "omniroute:auto/best-free"]
    assert [s.name for s in parse_models(None)][0] == "nvidia:nvidia/nemotron-3.5-super-vl-120b-a12b"


def test_rotates_on_429_and_cools_the_model_down(conn):
    rec = Recorder({"m1": httpx.Response(429, headers={"retry-after": "120"}), "m2": gemini_ok})
    c = client(rec, "gemini:m1,gemini:m2")
    res = c.complete_json("prompt one", conn=conn)
    assert res is not None and res.model == "gemini:m2" and res.data == ANSWER
    assert rec.models_called() == ["m1", "m2"]
    assert any("429" in e for e in res.errors)
    res2 = c.complete_json("prompt two", conn=conn)  # m1 is cooling down: not called again
    assert res2 is not None and rec.models_called() == ["m1", "m2", "m2"]


@pytest.mark.parametrize("status", [404, 500, 503])
def test_rotates_on_404_and_5xx(conn, status):
    rec = Recorder({"m1": httpx.Response(status), "or/free:free": openai_ok})
    res = client(rec, "gemini:m1,openrouter:or/free:free").complete_json("p", conn=conn)
    assert res is not None and res.model == "openrouter:or/free:free"


def test_rotates_on_invalid_json_and_on_validation_failure(conn):
    bad = httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json"}]}}]})
    rec = Recorder({"m1": bad, "m2": lambda: gemini_ok({"wrong": 1}), "m3": gemini_ok})
    res = client(rec, "gemini:m1,gemini:m2,gemini:m3").complete_json(
        "p", conn=conn, validate=lambda d: "titles" in d
    )
    assert res is not None and res.model == "gemini:m3"


def test_timeout_rotates(conn):
    def raise_timeout():
        raise httpx.ReadTimeout("slow")

    rec = Recorder({"m1": raise_timeout, "m2": gemini_ok})
    res = client(rec, "gemini:m1,gemini:m2").complete_json("p", conn=conn)
    assert res is not None and res.model == "gemini:m2"


def test_results_are_cached_by_sha256_of_model_plus_prompt(conn):
    rec = Recorder({"m1": gemini_ok})
    c = client(rec, "gemini:m1")
    first = c.complete_json("same prompt", conn=conn, kind="profile")
    second = c.complete_json("same prompt", conn=conn, kind="profile")
    assert first is not None and second is not None
    assert not first.cached and second.cached and second.data == ANSWER
    assert len(rec.calls) == 1
    row = conn.execute("SELECT key, model, kind FROM llm_cache").fetchone()
    assert row["key"] == cache_key("gemini:m1", "same prompt") and row["kind"] == "profile"
    # offline clients read the cache but never call out
    off = client(Recorder({}), "gemini:m1", offline=True)
    assert off.complete_json("same prompt", conn=conn).cached
    assert off.complete_json("other prompt", conn=conn) is None


def test_kill_switch_returns_none_even_with_cache(conn):
    rec = Recorder({"m1": gemini_ok})
    client(rec, "gemini:m1").complete_json("p", conn=conn)
    off = client(rec, "gemini:m1", enabled=False)
    assert off.complete_json("p", conn=conn) is None
    assert off.complete_json("new", conn=conn) is None
    assert len(rec.calls) == 1


def test_from_settings_honours_kill_switch(monkeypatch, tmp_path):
    from joblens.config import Settings

    monkeypatch.setenv("JOBLENS_LLM_MODELS", "gemini:only-model")
    s = Settings(JOBLENS_DB_PATH=tmp_path / "x.db", JOBLENS_LLM_ENABLED=False)
    c = LLMClient.from_settings(s)
    assert c.enabled is False and [m.name for m in c.models] == ["gemini:only-model"]
    assert c.complete_json("p") is None


def test_all_fail_returns_none_and_never_leaks_keys(conn, caplog):
    rec = Recorder({"m1": httpx.Response(401, text="bad key"), "auto": httpx.Response(500)})
    c = client(rec, "gemini:m1,omniroute:auto/best-free")
    with caplog.at_level("DEBUG"):
        assert c.complete_json("p", conn=conn) is None
    for secret in KEYS.values():
        assert secret not in caplog.text
    # keys travel in headers only, never in the URL
    assert all("SECRET" not in str(r.url) for r in rec.calls)
    assert rec.calls[0].headers["x-goog-api-key"] == KEYS["gemini"]
    assert rec.calls[1].headers["authorization"] == f"Bearer {KEYS['omniroute']}"


def test_models_without_keys_are_skipped(conn):
    rec = Recorder({"m2": openai_ok})
    c = LLMClient(
        "gemini:m1,openrouter:m2:free", keys={"openrouter": "k"}, transport=httpx.MockTransport(rec)
    )
    res = c.complete_json("p", conn=conn)
    assert res is not None and res.model == "openrouter:m2:free" and len(rec.calls) == 1


def test_daily_quota_429_cools_for_an_hour(conn):
    clock = [1000.0]
    rec = Recorder({"m1": [httpx.Response(429, text="Quota exceeded: GenerateRequestsPerDay"), gemini_ok]})
    c = client(rec, "gemini:m1", clock=lambda: clock[0])
    assert c.complete_json("p1", conn=conn) is None
    clock[0] += 600  # 10 min later: still cooling
    assert c.complete_json("p2", conn=conn) is None
    clock[0] += 3600
    assert c.complete_json("p3", conn=conn) is not None
    assert len(rec.calls) == 2


def test_env_file_keys_are_read_when_not_in_environment(monkeypatch, tmp_path):
    f = tmp_path / ".env"
    f.write_text("export GEMINI_API_KEY='from-file'\nOTHER=1\n", encoding="utf-8")
    # Every provider key the shell may export (an agent shell exports ~/.hermes/.env, which also carries
    # GOOGLE_API_KEY for the gemini2 project) must be cleared, or the expected dict picks it up.
    for env in llm_mod.KEY_ENV.values():
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setenv("JOBLENS_SECRETS_FILE", str(f))
    llm_mod._file_secrets.cache_clear()
    try:
        assert llm_mod.load_keys() == {"gemini": "from-file"}
    finally:
        llm_mod._file_secrets.cache_clear()


def test_gemini2_is_a_second_gemini_project_key():
    from joblens.llm import GEMINI_PROVIDERS, KEY_ENV

    assert KEY_ENV["gemini2"] == "GOOGLE_API_KEY" and "gemini2" in GEMINI_PROVIDERS
    names = [s.name for s in parse_models("gemini2:gemini-3.5-flash,openrouter:x/y")]
    assert names == ["gemini2:gemini-3.5-flash"]  # non-free OpenRouter entries are still refused


def test_nvidia_and_groq_use_their_openai_compatible_endpoints(conn):
    rec = Recorder({"nvidia/nemotron": openai_ok(), "groq-model": openai_ok()})
    keys = {"nvidia": "test-nv-SECRET", "groq": "test-groq-SECRET"}
    res = LLMClient("nvidia:nvidia/nemotron-x", keys=keys, transport=httpx.MockTransport(rec)).complete_json(
        "p"
    )
    assert res is not None and res.model == "nvidia:nvidia/nemotron-x"
    req = rec.calls[-1]
    assert str(req.url) == "https://integrate.api.nvidia.com/v1/chat/completions"
    assert req.headers["authorization"] == "Bearer test-nv-SECRET"
    body = json.loads(req.content)
    assert "response_format" not in body  # NVIDIA gets a JSON-only system message instead
    assert body["messages"][0]["role"] == "system" and body["messages"][-1] == {
        "role": "user",
        "content": "p",
    }
    res = LLMClient("groq:groq-model", keys=keys, transport=httpx.MockTransport(rec)).complete_json("q")
    assert res is not None and str(rec.calls[-1].url) == "https://api.groq.com/openai/v1/chat/completions"
    assert json.loads(rec.calls[-1].content)["response_format"] == {"type": "json_object"}


def test_reasoning_block_is_stripped_before_parsing(conn):
    think = httpx.Response(
        200,
        json={
            "choices": [{"message": {"content": "<think>{not json} weigh it</think>\n" + json.dumps(ANSWER)}}]
        },
    )
    rec = Recorder({"nemotron": think})
    res = LLMClient(
        "nvidia:nemotron", keys={"nvidia": "k"}, transport=httpx.MockTransport(rec)
    ).complete_json("p")
    assert res is not None and res.data == ANSWER


def test_nvidia_failure_falls_through_to_gemini(conn):
    rec = Recorder({"integrate.api.nvidia.com": httpx.Response(429), "generateContent": gemini_ok()})
    keys = {"nvidia": "k1", "gemini": "k2"}
    res = LLMClient("nvidia:nemotron,gemini:m1", keys=keys, transport=httpx.MockTransport(rec)).complete_json(
        "p", conn=conn
    )
    assert res is not None and res.model == "gemini:m1"


def test_default_chain_leads_with_free_nemotron_and_keeps_gemini():
    names = [s.name for s in parse_models(None)]
    assert names[0].startswith("nvidia:nvidia/nemotron")
    assert all(n.endswith(":free") for n in names if n.startswith("openrouter:"))
    assert any(n.startswith("gemini:") for n in names) and any(n.startswith("gemini2:") for n in names)
