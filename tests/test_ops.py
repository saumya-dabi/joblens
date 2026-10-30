"""P7 ops helpers: tunnel URL discovery, self-rotation, the Vercel rewrite body and the .env sync parser."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

from joblens.ops import rotate
from joblens.ops.proxy_sync import newest_tunnel
from joblens.ops.vercel import vercel_json

ROOT = Path(__file__).resolve().parent.parent

START_A = (
    "2026-10-30T01:00:00Z INF |  https://first-alpha-beta.trycloudflare.com  |\n"
    "2026-10-30T01:00:02Z INF Registered tunnel connection connIndex=0 location=bom01 protocol=quic\n"
)
START_B = "2026-10-30T02:00:00Z INF |  https://second-gamma-delta.trycloudflare.com  |\n"


def test_newest_tunnel_waits_for_registration(tmp_path):
    log = tmp_path / "tunnel.log"
    log.write_text(START_A + START_B)
    assert newest_tunnel(log) == ("https://second-gamma-delta.trycloudflare.com", False)
    with open(log, "a") as fh:
        fh.write("2026-10-30T02:00:03Z INF Registered tunnel connection connIndex=0\n")
    assert newest_tunnel(log) == ("https://second-gamma-delta.trycloudflare.com", True)


def test_newest_tunnel_falls_back_to_rotated_file(tmp_path):
    log = tmp_path / "tunnel.log"
    (tmp_path / "tunnel.log.1").write_text(START_A)
    log.write_text("2026-10-30T03:00:00Z INF connection events only\n")
    assert newest_tunnel(log) == ("https://first-alpha-beta.trycloudflare.com", True)
    log.unlink()
    (tmp_path / "tunnel.log.1").unlink()
    assert newest_tunnel(log) == (None, False)


def test_rotate_copytruncate_keeps_inode(tmp_path):
    log = tmp_path / "tunnel.log"
    log.write_bytes(b"x" * 100)
    inode = log.stat().st_ino
    assert rotate(log, max_bytes=50, keep=3)
    assert log.stat().st_ino == inode and log.stat().st_size == 0
    assert (tmp_path / "tunnel.log.1").read_bytes() == b"x" * 100
    log.write_bytes(b"y" * 60)
    assert rotate(log, max_bytes=50, keep=3)
    assert (tmp_path / "tunnel.log.2").read_bytes() == b"x" * 100
    assert not rotate(log, max_bytes=50, keep=3)  # empty now


def test_vercel_json_rewrites_everything_to_the_tunnel():
    body = vercel_json("https://abc.trycloudflare.com/")
    assert body == {"rewrites": [{"source": "/(.*)", "destination": "https://abc.trycloudflare.com/$1"}]}
    json.dumps(body)


def test_sync_env_parser(tmp_path):
    spec = importlib.util.spec_from_file_location("sync_env", ROOT / "scripts" / "sync_env.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    f = tmp_path / "secrets.env"
    f.write_text("# c\nexport A_KEY='q v'\nB=\"x\"\nC=plain\nbad line\n")
    assert mod.parse_env(f) == {"A_KEY": "q v", "B": "x", "C": "plain"}
    out = mod.render({"A_KEY": "q v", "C": "plain"})
    g = tmp_path / "out.env"
    g.write_text(out)
    assert mod.parse_env(g) == {"A_KEY": "q v", "C": "plain"}
