"""Render RESEARCH-2 logo concept sketches at 128 / 32 / 16 px on light and dark tab grounds, plus a deuteranopia pass.

    .venv/bin/python docs/design/research2/tools/logo_sketches.py

These are direction sketches to test legibility and colour-vision safety, not finished marks.
Outputs: logo/concepts.svg sources inline below, logo/concepts.png (normal) and logo/concepts-deutan.png.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cvd import CHROME, M, to_lin, to_srgb  # noqa: E402

R2 = Path(__file__).resolve().parents[1]
SCR = Path.home() / ".hermes/cache/scratch/joblens-r2/logo"
SCR.mkdir(parents=True, exist_ok=True)

CURRENT = (R2.parents[2] / "joblens/web/static/favicon.svg").read_text()

MARKS = {
    "current: duochrome magnifier": CURRENT,
    "A1 Cited: bracket lens [\u2022] (blue tile)": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#2348C9"/>'
        '<path d="M12 7.5H8.5v17H12M20 7.5h3.5v17H20" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="square"/>'
        '<circle cx="16" cy="16" r="3.4" fill="#fff"/></svg>'
    ),
    "A2 Cited: bracket lens (ink tile, blue dot)": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#14171C"/>'
        '<path d="M12 7.5H8.5v17H12M20 7.5h3.5v17H20" fill="none" stroke="#fff" stroke-width="3.2" stroke-linecap="square"/>'
        '<circle cx="16" cy="16" r="3.4" fill="#8FA8FF"/></svg>'
    ),
    "B Ledger: the line that counts": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#14171C"/>'
        '<path d="M8 10h16M8 22h10" stroke="#fff" stroke-opacity=".45" stroke-width="3" stroke-linecap="round"/>'
        '<path d="M8 16h11" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="24" cy="16" r="2.8" fill="#8FA8FF"/></svg>'
    ),
    "C Focus: aperture arcs + focal dot": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><rect width="32" height="32" rx="7" fill="#2F2BD9"/>'
        '<path d="M9.5 12.5a7.5 7.5 0 0 1 7-5.2M22.5 19.5a7.5 7.5 0 0 1-7 5.2" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round"/>'
        '<circle cx="16" cy="16" r="3" fill="#fff"/></svg>'
    ),
}


def page() -> str:
    rows = []
    for name, svg in MARKS.items():
        cells = []
        for ground, ink in (("#ffffff", "#111"), ("#dfe3e8", "#111"), ("#202124", "#eee")):
            cells.append(
                f"<div style='background:{ground};color:{ink};padding:10px 14px;display:flex;align-items:center;gap:14px'>"
                f"<span style='width:64px;height:64px;display:inline-block'>{svg.replace('<svg ', '<svg width=\"64\" height=\"64\" ')}</span>"
                f"<span style='width:32px;height:32px;display:inline-block'>{svg.replace('<svg ', '<svg width=\"32\" height=\"32\" ')}</span>"
                f"<span style='width:16px;height:16px;display:inline-block'>{svg.replace('<svg ', '<svg width=\"16\" height=\"16\" ')}</span>"
                f"<span style='font:13px system-ui'>Tab title</span></div>"
            )
        rows.append(
            "<div style='display:flex;align-items:center;gap:0;border-bottom:1px solid #ccc'>"
            f"<div style='width:300px;font:600 14px system-ui;padding:0 12px'>{name}</div>{''.join(cells)}</div>"
        )
    return "<html><body style='margin:0;background:#fff'>" + "".join(rows) + "</body></html>"


def main() -> None:
    html = SCR / "concepts.html"
    html.write_text(page())
    png = SCR / "concepts.png"
    h = 86 * len(MARKS) + 4
    subprocess.run(
        [str(CHROME), "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
         f"--window-size=1110,{h}", f"--screenshot={png}", f"file://{html}"],
        check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    im = Image.open(png).convert("RGB")
    im.save(R2 / "logo/concepts.png")
    arr = np.asarray(im, dtype=float)
    deut = Image.fromarray(to_srgb(to_lin(arr) @ M["deuteranopia"].T).astype(np.uint8))
    deut.save(R2 / "logo/concepts-deutan.png")
    print("ok", im.size)


if __name__ == "__main__":
    main()
