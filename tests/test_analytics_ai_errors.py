"""B5: `$ai_generation` for every LLM attempt (never prompt or answer text) and scrubbed `$exception` events."""

from __future__ import annotations

import json
import logging

import httpx
import pytest
from fastapi.testclient import TestClient

from joblens import analytics
from joblens import llm as llm_mod
from joblens.analytics import errors
from joblens.db import connect, migrate
from joblens.llm import LLMClient

KEYS = {"gemini": "test-gemini-key-SECRET", "openrouter": "test-or-key-SECRET"}
PROMPT = "Extract skills. QUOKKA-PROMPT-9 resume line: Jane Doe, jane@doe.example"
ANSWER = {"titles": ["Engineer"], "skills": ["Python"], "secret": "WOMBAT-ANSWER-7"}


@pytest.fixture(autouse=True)
def _reset():
    llm_mod.reset_cooldowns()
    errors.reset()
    yield
    llm_mod.reset_cooldowns()
    errors.reset()


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "llm.db")
    migrate(c)
    yield c
    c.close()


def gemini_ok() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(ANSWER)}]}}],
            "usageMetadata": {"promptTokenCount": 321, "candidatesTokenCount": 45, "totalTokenCount": 366},
        },
    )


def make_client(plan: dict, models: str) -> LLMClient:
    def handler(request: httpx.Request) -> httpx.Response:
        for needle, resp in plan.items():
            if needle in str(request.url):
                r = resp.pop(0) if isinstance(resp, list) else resp
                return r() if callable(r) else r
        return httpx.Response(500)

    return LLMClient(models, keys=KEYS, transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------- $ai_generation


def test_gemini_call_emits_ai_generation_without_text(conn, ph_events):
    res = make_client({"m1": gemini_ok}, "gemini:m1").complete_json(PROMPT, conn=conn, kind="resume_read")
    assert res is not None and res.data == ANSWER
    gens = ph_events.by("$ai_generation")
    assert len(gens) == 1
    p = gens[0]["properties"]
    assert p["$ai_model"] == "m1" and p["$ai_provider"] == "gemini"
    assert p["$ai_input_tokens"] == 321 and p["$ai_output_tokens"] == 45
    assert p["$ai_http_status"] == 200 and p["outcome"] == "ok" and p["kind"] == "resume_read"
    assert p["cached"] is False and p["app"] == "joblens"
    assert isinstance(p["$ai_latency"], float) and 0 <= p["$ai_latency"] < 5
    assert len(p["$ai_trace_id"]) == 36
    for key in ("$ai_input", "$ai_output_choices", "$ai_output"):
        assert key not in p
    blob = json.dumps(gens[0])
    for sentinel in ("QUOKKA-PROMPT-9", "jane@doe", "WOMBAT-ANSWER-7", "SECRET"):
        assert sentinel not in blob


def test_429_rotation_emits_two_generations_with_outcomes(conn, ph_events):
    c = make_client(
        {"m1": httpx.Response(429, headers={"retry-after": "120"}), "m2": gemini_ok}, "gemini:m1,gemini2:m2"
    )
    c._keys = {"gemini": "k1", "gemini2": "k2"}
    assert c.complete_json(PROMPT, conn=conn, kind="jd_fit") is not None
    gens = ph_events.by("$ai_generation")
    assert [(g["properties"]["$ai_model"], g["properties"]["outcome"]) for g in gens] == [
        ("m1", "429"),
        ("m2", "ok"),
    ]
    assert gens[0]["properties"]["$ai_http_status"] == 429
    assert gens[0]["properties"]["$ai_provider"] == "gemini"
    assert gens[1]["properties"]["$ai_provider"] == "gemini2"
    assert "$ai_input_tokens" not in gens[0]["properties"]
    # one trace per complete_json call
    assert gens[0]["properties"]["$ai_trace_id"] == gens[1]["properties"]["$ai_trace_id"]
    # a second call: m1 is cooling down (an event with outcome "cooling"), new trace id
    ph_events.events.clear()
    assert c.complete_json("another prompt", conn=conn, kind="jd_fit") is not None
    gens2 = ph_events.by("$ai_generation")
    assert [g["properties"]["outcome"] for g in gens2] == ["cooling", "ok"]
    assert gens2[0]["properties"]["$ai_trace_id"] != gens[0]["properties"]["$ai_trace_id"]


def test_5xx_timeout_and_bad_json_outcomes(conn, ph_events):
    def raise_timeout():
        raise httpx.ReadTimeout("slow")

    bad = httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json QUOKKA"}]}}]})
    c = make_client(
        {"m1": httpx.Response(503), "m2": raise_timeout, "m3": bad, "m4": gemini_ok},
        "gemini:m1,gemini:m2,gemini:m3,gemini:m4",
    )
    assert c.complete_json(PROMPT, conn=conn) is not None
    outcomes = [g["properties"]["outcome"] for g in ph_events.by("$ai_generation")]
    assert outcomes == ["5xx", "timeout", "bad_json", "ok"]
    assert "QUOKKA" not in json.dumps(ph_events.events)


def test_cache_hit_emits_nothing(conn, ph_events):
    c = make_client({"m1": gemini_ok}, "gemini:m1")
    assert c.complete_json(PROMPT, conn=conn) is not None
    ph_events.events.clear()
    res = c.complete_json(PROMPT, conn=conn)
    assert res is not None and res.cached
    assert ph_events.events == []


def test_no_events_when_analytics_is_off(conn):
    analytics.use(None)
    assert make_client({"m1": gemini_ok}, "gemini:m1").complete_json(PROMPT, conn=conn) is not None


# ---------------------------------------------------------------- $exception


@pytest.fixture
def handler():
    h = errors.ExceptionHandler()
    yield h


def _log_into(h: logging.Handler, name: str = "joblens.web.router") -> logging.Logger:
    lg = logging.getLogger(name)
    lg.addHandler(h)
    return lg


def _boom():
    raise ValueError("alice@example.com wrote 'ZEBRA line' at https://x.y/fit/abc123 4242")


def test_logged_exception_becomes_a_scrubbed_exception_event(ph_events, handler):
    lg = _log_into(handler)
    try:
        try:
            _boom()
        except ValueError:
            lg.exception("upload failed for alice@example.com")
    finally:
        lg.removeHandler(handler)
    exc = ph_events.by("$exception")
    assert len(exc) == 1
    p = exc[0]["properties"]
    assert p["$exception_level"] == "error" and p["logger"] == "joblens.web.router"
    entries = p["$exception_list"]
    assert entries[0]["type"] == "ValueError"
    blob = json.dumps(exc[0])
    for s in ("alice", "example.com", "ZEBRA", "https://", "x.y/fit", "abc123", "4242"):
        assert s not in blob, s
    assert "wrote" in entries[0]["value"]
    frames = [f for e in entries for f in e["stacktrace"]["frames"]]
    assert frames and any(f["function"] == "_boom" for f in frames)
    for f in frames:
        for k in ("pre_context", "context_line", "post_context", "vars"):
            assert k not in f


def test_content_bearing_types_send_no_message(ph_events, handler):
    lg = _log_into(handler)
    try:
        for exc in (
            json.JSONDecodeError("Expecting value near 'PANGOLIN resume'", "PANGOLIN", 0),
            httpx.ConnectError("failed for https://api.example/PANGOLIN"),
            UnicodeDecodeError("utf-8", b"PANGOLIN\xff", 8, 9, "invalid PANGOLIN"),
        ):
            try:
                raise exc
            except Exception:
                lg.exception("x")
    finally:
        lg.removeHandler(handler)
    exc_events = ph_events.by("$exception")
    assert len(exc_events) == 3
    for e in exc_events:
        assert e["properties"]["$exception_list"][0]["value"] == ""
    assert "PANGOLIN" not in json.dumps(exc_events)


def test_long_messages_are_cut(ph_events, handler):
    lg = _log_into(handler)
    try:
        try:
            raise RuntimeError("word " * 100)
        except RuntimeError:
            lg.exception("x")
    finally:
        lg.removeHandler(handler)
    assert len(ph_events.by("$exception")[0]["properties"]["$exception_list"][0]["value"]) <= 160


def test_records_without_exc_info_or_below_error_are_ignored(ph_events, handler):
    lg = _log_into(handler)
    try:
        lg.error("plain error, no traceback")
        try:
            _boom()
        except ValueError:
            lg.warning("warned", exc_info=True)
    finally:
        lg.removeHandler(handler)
    assert ph_events.by("$exception") == []


@pytest.mark.parametrize(
    ("raw", "want"),
    [
        ("/fit/Zx9-secretToken_abc/print", "/fit/:rid/print"),
        ("/fit/abc123", "/fit/:rid"),
        ("/p/12345/feed?q=alice@example.com", "/p/:id/feed"),
        ("/jobs/77", "/jobs/:id"),
        ("/", "/"),
    ],
)
def test_path_normaliser(raw, want):
    assert errors.normalise_path(raw) == want


def test_500_handler_path_is_normalised(settings, ph_events):
    from joblens.main import create_app

    app = create_app(settings)

    def explode():
        raise RuntimeError("boom for bob@example.org")

    app.add_api_route("/p/{pid}/explode", explode)
    with TestClient(app, raise_server_exceptions=False) as c:
        assert c.get("/p/98765/explode?resume=OCELOT").status_code == 500
        exc = ph_events.by("$exception")
    assert len(exc) == 1
    p = exc[0]["properties"]
    assert p["path"] == "/p/:id/explode"
    assert p["logger"] == "joblens.web"
    blob = json.dumps(exc[0])
    assert "98765" not in blob and "OCELOT" not in blob and "bob@" not in blob
    # shutdown detached the handler from the root logger
    assert not any(isinstance(h, errors.ExceptionHandler) for h in logging.getLogger().handlers)


def test_handler_attached_by_init_and_detached_by_shutdown(settings, ph_events):
    analytics.init(settings)
    try:
        assert sum(isinstance(h, errors.ExceptionHandler) for h in logging.getLogger().handlers) == 1
        analytics.init(settings)  # idempotent
        assert sum(isinstance(h, errors.ExceptionHandler) for h in logging.getLogger().handlers) == 1
    finally:
        analytics.shutdown()
    assert not any(isinstance(h, errors.ExceptionHandler) for h in logging.getLogger().handlers)


def test_exception_rate_limit(ph_events):
    now = [1000.0]
    h = errors.ExceptionHandler(clock=lambda: now[0])
    lg = _log_into(h)
    try:
        for _ in range(45):
            try:
                _boom()
            except ValueError:
                lg.exception("x")
        assert len(ph_events.by("$exception")) == 30
        now[0] += 61
        try:
            _boom()
        except ValueError:
            lg.exception("x")
        assert len(ph_events.by("$exception")) == 31
    finally:
        lg.removeHandler(h)


@pytest.mark.parametrize(
    "name", ["posthog", "posthog.consumer", "urllib3.connectionpool", "joblens.analytics"]
)
def test_posthog_logger_records_are_ignored(ph_events, handler, name):
    lg = _log_into(handler, name)
    try:
        try:
            _boom()
        except ValueError:
            lg.exception("x")
    finally:
        lg.removeHandler(handler)
    assert ph_events.by("$exception") == []


def test_same_exception_logged_twice_is_one_event(ph_events, handler):
    """The 500 handler logs the exception, then the server logs it again on its way out: one event."""
    lg = _log_into(handler)
    try:
        try:
            _boom()
        except ValueError:
            lg.exception("unhandled error")
            logging.getLogger("uvicorn.error").addHandler(handler)
            try:
                logging.getLogger("uvicorn.error").exception("Exception in ASGI application")
            finally:
                logging.getLogger("uvicorn.error").removeHandler(handler)
    finally:
        lg.removeHandler(handler)
    assert len(ph_events.by("$exception")) == 1


def test_content_type_inside_an_exception_group_sends_no_message(ph_events, handler):
    lg = _log_into(handler)
    try:
        try:
            raise ExceptionGroup("group", [json.JSONDecodeError("bad near PANGOLIN", "PANGOLIN doc", 0)])
        except ExceptionGroup:
            lg.exception("x")
    finally:
        lg.removeHandler(handler)
    assert "PANGOLIN" not in json.dumps(ph_events.by("$exception"))
