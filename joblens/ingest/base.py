"""Connector interface and registry."""

from __future__ import annotations

from collections.abc import Iterable
from typing import ClassVar, Protocol

from joblens.ingest.http import PoliteClient
from joblens.ingest.models import FetchResult


class Connector(Protocol):
    source_id: ClassVar[str]
    kind: ClassVar[str]  # ats | aggregator | search
    rate_limit_per_min: ClassVar[float | None]
    daily_cap: ClassVar[int | None]

    def targets(self) -> Iterable[str]:
        """Board slugs for ATS connectors, or a single '' for feed-style sources."""
        ...

    def fetch(self, client: PoliteClient, target: str) -> FetchResult: ...


REGISTRY: dict[str, type] = {}


def register(cls):
    REGISTRY[cls.source_id] = cls
    return cls


def get_connector(source_id: str):
    import joblens.ingest.sources  # noqa: F401  (populates REGISTRY)

    return REGISTRY[source_id]()


def all_source_ids() -> list[str]:
    import joblens.ingest.sources  # noqa: F401

    return sorted(REGISTRY)
