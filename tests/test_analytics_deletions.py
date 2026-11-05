"""B4: the PostHog deletion queue (spec 5.1). A signed-in user's "Delete my data" queues a bulk_delete of their `u_`
id; the hourly `joblens purge` sends it, confirms it, sends once more an hour later, and never loses it while PostHog
is down. All requests go to an httpx.MockTransport; the key is fictional."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from joblens import analytics, cli
from joblens.analytics import deletions
from joblens.config import Settings, get_settings
from joblens.db import connect, migrate

T0 = datetime(2026, 11, 5, 12, 0, tzinfo=UTC)
UID = "u_" + "ab" * 16
FAKE_KEY = "phx_fictional_delete_key_0123456789"
URL = "https://us.posthog.com/api/projects/712125/persons/bulk_delete/"


class FakePostHog:
    """Scripted answers for bulk_delete: each item is (status, persons_found) or an exception to raise."""

    def __init__(self, *answers) -> None:
        self.answers = list(answers)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.answers.pop(0) if self.answers else (202, 1)
        if isinstance(answer, Exception):
            raise answer
        status, found = answer
        return httpx.Response(status, json={"persons_found": found} if status == 202 else {"detail": "x"})


@pytest.fixture(autouse=True)
def _clean_analytics():
    analytics.use(None)
    yield
    analytics.use(None)


@pytest.fixture
def conn(tmp_path):
    c = connect(tmp_path / "d.db")
    migrate(c)
    yield c
    c.close()


def _settings(tmp_path, key: str | None = FAKE_KEY) -> Settings:
    env = {"JOBLENS_DB_PATH": tmp_path / "d.db"}
    if key is not None:
        env["JOBLENS_POSTHOG_DELETE_KEY"] = key
    return Settings(**env)


def _row(conn):
    r = conn.execute(
        "SELECT distinct_id, requested_at, attempts, found_at, last_status FROM analytics_deletions"
    ).fetchone()
    return dict(r) if r is not None else None


def _run(conn, tmp_path, fake, at):
    return deletions.process(conn, _settings(tmp_path), now=at, transport=httpx.MockTransport(fake))


def test_migration_creates_the_table(conn):
    cols = {r[1]: r for r in conn.execute("PRAGMA table_info(analytics_deletions)")}
    assert list(cols) == ["distinct_id", "requested_at", "attempts", "found_at", "last_status"]
    assert cols["distinct_id"][5] == 1  # primary key
    assert cols["requested_at"][3] == 1 and cols["attempts"][3] == 1 and cols["attempts"][4] == "0"


def test_queue_records_the_id_once_and_forgets_it(conn, ph_events):
    deletions.queue(conn, UID, now=T0)
    deletions.queue(conn, UID, now=T0 + timedelta(minutes=5))  # a second request keeps the first time
    row = _row(conn)
    assert row == {
        "distinct_id": UID,
        "requested_at": "2026-11-05T12:00:00Z",
        "attempts": 0,
        "found_at": None,
        "last_status": None,
    }
    analytics.track("job_saved", distinct_id=UID)
    assert ph_events.events == []


def test_waits_15_minutes(conn, tmp_path):
    deletions.queue(conn, UID, now=T0)
    fake = FakePostHog((202, 1))
    out = _run(conn, tmp_path, fake, T0 + timedelta(minutes=14))
    assert out == {"sent": 0, "confirmed": 0, "done": 0, "dropped": 0, "failed": 0}
    assert fake.requests == []
    out = _run(conn, tmp_path, fake, T0 + timedelta(minutes=15))
    assert out["sent"] == 1 and out["confirmed"] == 1
    req = fake.requests[0]
    assert req.method == "POST" and str(req.url) == URL
    assert req.headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert json.loads(req.content) == {"distinct_ids": [UID], "delete_events": True}


def test_found_then_second_pass_then_done(conn, tmp_path):
    deletions.queue(conn, UID, now=T0)
    fake = FakePostHog((202, 1), (202, 0))
    t1 = T0 + timedelta(minutes=20)
    assert _run(conn, tmp_path, fake, t1) == {"sent": 1, "confirmed": 1, "done": 0, "dropped": 0, "failed": 0}
    row = _row(conn)
    assert row["found_at"] == "2026-11-05T12:20:00Z" and row["last_status"] == 202
    # less than an hour after found_at: nothing is sent, the row stays
    out = _run(conn, tmp_path, fake, t1 + timedelta(minutes=59))
    assert out["sent"] == 0 and len(fake.requests) == 1 and _row(conn) is not None
    # an hour later: one more pass for stragglers, then the row goes
    out = _run(conn, tmp_path, fake, t1 + timedelta(hours=1))
    assert out == {"sent": 1, "confirmed": 0, "done": 1, "dropped": 0, "failed": 0}
    assert len(fake.requests) == 2 and _row(conn) is None


def test_not_found_for_24h_is_dropped(conn, tmp_path):
    deletions.queue(conn, UID, now=T0)
    fake = FakePostHog(*[(202, 0)] * 30)
    for hours in range(1, 24):
        out = _run(conn, tmp_path, fake, T0 + timedelta(hours=hours))
        assert out["sent"] == 1 and out["dropped"] == 0, hours
    row = _row(conn)
    assert row is not None and row["found_at"] is None and row["attempts"] == 23
    out = _run(conn, tmp_path, fake, T0 + timedelta(hours=24))
    assert out == {"sent": 1, "confirmed": 0, "done": 0, "dropped": 1, "failed": 0}
    assert _row(conn) is None


def test_5xx_and_timeouts_retry(conn, tmp_path):
    """PostHog down for more than a day: every run fails, nothing is lost; the first good answer continues."""
    deletions.queue(conn, UID, now=T0)
    fake = FakePostHog(
        (503, 0),
        httpx.ConnectTimeout("fake timeout"),
        (401, 0),
        (500, 0),
        (202, 1),
        (202, 1),
    )
    out = _run(conn, tmp_path, fake, T0 + timedelta(hours=1))
    assert out == {"sent": 1, "confirmed": 0, "done": 0, "dropped": 0, "failed": 1}
    assert _row(conn)["attempts"] == 1 and _row(conn)["last_status"] == 503
    out = _run(conn, tmp_path, fake, T0 + timedelta(hours=2))
    assert out["failed"] == 1 and _row(conn)["attempts"] == 2 and _row(conn)["last_status"] == 0
    _run(conn, tmp_path, fake, T0 + timedelta(hours=3))
    out = _run(conn, tmp_path, fake, T0 + timedelta(hours=30))  # past 24 h: still kept (never answered 202)
    assert out["failed"] == 1 and _row(conn)["attempts"] == 4 and _row(conn)["last_status"] == 500
    out = _run(conn, tmp_path, fake, T0 + timedelta(hours=31))
    assert out["confirmed"] == 1 and _row(conn)["found_at"] is not None
    out = _run(conn, tmp_path, fake, T0 + timedelta(hours=32))
    assert out["done"] == 1 and _row(conn) is None


def test_no_key_sends_nothing(conn, tmp_path):
    deletions.queue(conn, UID, now=T0)
    fake = FakePostHog((202, 1))
    out = deletions.process(
        conn, _settings(tmp_path, key=None), now=T0 + timedelta(hours=2), transport=httpx.MockTransport(fake)
    )
    assert out == {"sent": 0, "confirmed": 0, "done": 0, "dropped": 0, "failed": 0}
    assert fake.requests == [] and _row(conn)["attempts"] == 0


def test_cmd_purge_runs_deletions(tmp_path, monkeypatch, capsys):
    db = tmp_path / "purge.db"
    monkeypatch.setenv("JOBLENS_DB_PATH", str(db))
    monkeypatch.setenv("JOBLENS_POSTHOG_DELETE_KEY", FAKE_KEY)
    get_settings.cache_clear()
    c = connect(db)
    migrate(c)
    deletions.queue(c, UID, now=datetime.now(UTC) - timedelta(hours=1))
    c.close()
    fake = FakePostHog((202, 1))
    monkeypatch.setattr(deletions, "TRANSPORT", httpx.MockTransport(fake))
    assert cli.main(["purge"]) == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert set(out) == {"purged", "analytics_deletions"}
    assert out["analytics_deletions"] == {"sent": 1, "confirmed": 1, "done": 0, "dropped": 0, "failed": 0}
    assert [str(r.url) for r in fake.requests] == [URL]
