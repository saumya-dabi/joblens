"""systemd unit limits that keep the public API responsive while background jobs run (QA-05)."""

from __future__ import annotations

import re
from pathlib import Path

UNITS = Path(__file__).resolve().parents[1] / "deploy" / "systemd"


def _directives(name: str) -> dict[str, str]:
    out = {}
    for line in (UNITS / name).read_text(encoding="utf-8").splitlines():
        m = re.match(r"^([A-Za-z]+)=(.*)$", line)
        if m:
            out[m.group(1)] = m.group(2)
    return out


def _bytes(v: str) -> int:
    m = re.fullmatch(r"(\d+)([KMG]?)", v)
    assert m, v
    n, unit = m.groups()
    return int(n) * {"": 1, "K": 2**10, "M": 2**20, "G": 2**30}[unit]


def test_api_memory_high_leaves_room_for_a_cold_rank():
    # Idle RSS ~1.15G + 150-400M for a cold rank or the JobMeta refresh: MemoryHigh=1300M throttled the whole
    # process into multi-second (idle VM) to multi-minute (loaded VM) stalls.
    d = _directives("joblens-api.service")
    assert _bytes(d["MemoryHigh"]) >= 2 * 2**30
    assert _bytes(d["MemoryMax"]) > _bytes(d["MemoryHigh"])


def test_background_units_yield_cpu_to_the_api():
    api = int(_directives("joblens-api.service")["CPUWeight"])
    for name in ("joblens-ingest@.service", "joblens-embed.service", "joblens-purge.service"):
        d = _directives(name)
        assert int(d["CPUWeight"]) * 10 <= api, name
        assert d["Nice"] == "10" and d["IOSchedulingClass"] == "idle", name
