"""A fake PostHog client for tests: records each event after running the same `scrub` the real client runs."""

from __future__ import annotations

import copy

from joblens.analytics.client import scrub


class Recorder:
    def __init__(self) -> None:
        self.events: list[dict] = []

    def capture(self, event: str, *, distinct_id=None, properties=None, **_ignored) -> None:
        msg = scrub(
            {"event": event, "distinct_id": distinct_id, "properties": copy.deepcopy(properties or {})}
        )
        if msg is not None:
            self.events.append(msg)

    def by(self, name: str) -> list[dict]:
        return [e for e in self.events if e["event"] == name]

    def flush(self, *_a, **_k) -> None:
        pass

    def shutdown(self) -> None:
        pass
