"""PoliteClient rate keys: per-domain schedules for multi-tenant ATS hosts, 429 pause/back-off/block per key,
per-thread request counts and the total request deadline. All traffic is mocked (fictional hosts)."""

from __future__ import annotations

import threading
import time

import httpx
import pytest

from joblens.ingest.http import PoliteClient, SourceBlocked, domain_rule, rate_key


def test_domain_rule_keys():
    assert domain_rule("acme.recruitee.com") == ("recruitee.com", 1.0)
    assert domain_rule("ACME.Recruitee.com:443")[0] == "recruitee.com"
    assert domain_rule("x.wd5.myworkdayjobs.com") == ("wd5.myworkdayjobs.com", 0.5)
    assert domain_rule("boards-api.greenhouse.io") is None
    assert domain_rule("notrecruitee.com") is None
    assert rate_key("apply.workable.com") == "apply.workable.com"
    assert rate_key("a.wd1.myworkdayjobs.com") != rate_key("b.wd5.myworkdayjobs.com")


def test_shared_domain_spacing_across_threads_and_subdomains():
    starts: list[float] = []
    lock = threading.Lock()

    def handler(request):
        with lock:
            starts.append(time.monotonic())
        return httpx.Response(200, json={"offers": []})

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler), domain_intervals={"recruitee.com": 0.05}
    )

    def worker(i):
        for j in range(3):
            client.get(f"https://board{i}-{j}.recruitee.com/api/offers/")

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    starts.sort()
    gaps = [b - a for a, b in zip(starts, starts[1:], strict=False)]
    assert len(starts) == 12
    # 12 different hosts, one shared schedule: request starts are scheduled 50 ms apart (thread wake-up jitter
    # moves single gaps by a few ms, never the overall rate).
    assert starts[-1] - starts[0] >= 11 * 0.05 * 0.95 and min(gaps) >= 0.025


def test_429_pauses_whole_domain_then_resumes():
    calls = []
    sleeps: list[float] = []

    def handler(request):
        calls.append(request.url.host)
        if len(calls) <= 2:
            return httpx.Response(429)
        return httpx.Response(200, json={"ok": True})

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler), sleep=sleeps.append, retry_429=3
    )
    assert client.get("https://a.recruitee.com/api/offers/").json() == {"ok": True}
    assert calls == ["a.recruitee.com"] * 3
    assert any(s >= 29 for s in sleeps) and any(s >= 59 for s in sleeps)  # 30 s, then 60 s back-off
    assert client.count_429["recruitee.com"] == 2
    # Another board on the same domain waits out the domain pause too.
    sleeps.clear()
    client.get("https://b.recruitee.com/api/offers/")
    assert sleeps and max(sleeps) >= 59


def test_retry_after_header_is_honoured():
    sleeps: list[float] = []
    responses = iter([httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200, json={})])
    client = PoliteClient(
        min_interval=0,
        transport=httpx.MockTransport(lambda r: next(responses)),
        sleep=sleeps.append,
        retry_429=2,
    )
    client.get("https://acme.recruitee.com/api/offers/")
    assert any(6.5 <= s <= 7.5 for s in sleeps)


def test_repeated_429_blocks_domain_and_later_requests_fail_fast():
    hits = []

    def handler(request):
        hits.append(request.url.host)
        return httpx.Response(429)

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler), sleep=lambda s: None, retry_429=2
    )
    with pytest.raises(SourceBlocked) as e:
        client.get("https://a.recruitee.com/api/offers/")
    assert e.value.shared and e.value.key == "recruitee.com" and not e.value.cached
    assert len(hits) == 3  # first try + 2 back-offs
    with pytest.raises(SourceBlocked) as e2:
        client.get("https://b.recruitee.com/api/offers/")
    assert e2.value.cached and len(hits) == 3  # no request made
    assert client.key_blocked("c.recruitee.com")
    # Other domains are unaffected.
    assert not client.key_blocked("x.wd1.myworkdayjobs.com")


def test_default_client_still_raises_on_first_429_and_999():
    for status in (429, 999):
        client = PoliteClient(
            min_interval=0,
            transport=httpx.MockTransport(lambda r, s=status: httpx.Response(s)),
            sleep=lambda s: None,
        )
        with pytest.raises(SourceBlocked) as e:
            client.get("https://www.example.com/x")
        assert e.value.status == status


def test_429_on_single_host_pauses_only_that_host():
    sleeps: list[float] = []
    state = {"n": 0}

    def handler(request):
        if request.url.host == "api.one.example":
            state["n"] += 1
            if state["n"] == 1:
                return httpx.Response(429)
        return httpx.Response(200, json={})

    client = PoliteClient(
        min_interval=0, transport=httpx.MockTransport(handler), sleep=sleeps.append, retry_429=3
    )
    client.get("https://api.one.example/a")
    assert any(s >= 29 for s in sleeps)
    sleeps.clear()
    client.get("https://api.two.example/a")
    assert not sleeps  # a different host has no pause


def test_thread_request_counts_are_per_thread():
    client = PoliteClient(
        min_interval=0,
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json={})),
        sleep=lambda s: None,
    )
    counts = {}

    def worker(name, n):
        client.reset_thread_requests()
        for i in range(n):
            client.get(f"https://{name}.example/{i}")
        counts[name] = client.thread_requests()

    threads = [threading.Thread(target=worker, args=(f"h{i}", i + 1)) for i in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert counts == {"h0": 1, "h1": 2, "h2": 3, "h3": 4}
    assert client.total_requests == 10


class _SlowStream(httpx.SyncByteStream):
    def __iter__(self):
        for _ in range(20):
            time.sleep(0.05)
            yield b"x" * 10


class _SlowTransport(httpx.BaseTransport):
    def handle_request(self, request):
        return httpx.Response(200, stream=_SlowStream())


def test_total_deadline_cuts_a_trickling_body():
    client = PoliteClient(min_interval=0, transport=_SlowTransport(), retries=0, total_timeout=0.2)
    t0 = time.monotonic()
    with pytest.raises(httpx.ReadTimeout):
        client.get("https://slow.example/")
    assert time.monotonic() - t0 < 0.6


def test_body_size_cap():
    client = PoliteClient(min_interval=0, transport=_SlowTransport(), retries=0, max_bytes=50)
    with pytest.raises(httpx.ReadError):
        client.get("https://slow.example/")


def test_streamed_body_is_returned_intact():
    client = PoliteClient(min_interval=0, transport=_SlowTransport(), retries=0)
    r = client.get("https://slow.example/")
    assert r.status_code == 200 and r.content == b"x" * 200
