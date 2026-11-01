"""Compress RESEARCH-2 captures into docs/design/research2/<subdir>/ as WebP under 300 KB.

    .venv/bin/python docs/design/research2/tools/compress.py <src_dir> <dest_subdir> [--fold H]

Full-page shots keep their width when they fit the budget, otherwise they are scaled down step by step. With --fold,
a second file <name>-fold.webp holds only the first H pixels (the first viewport) at full width.
"""

from __future__ import annotations

import io
import sys
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[4]
BUDGET = 290 * 1024


def save_under_budget(im: Image.Image, dest: Path) -> tuple[int, tuple[int, int]]:
    im = im.convert("RGB")
    scale = 1.0
    while True:
        cur = (
            im if scale == 1.0 else im.resize((int(im.width * scale), int(im.height * scale)), Image.LANCZOS)
        )
        for q in (80, 70, 60, 50, 42):
            buf = io.BytesIO()
            cur.save(buf, "WEBP", quality=q, method=6)
            if buf.tell() <= BUDGET:
                dest.write_bytes(buf.getvalue())
                return buf.tell(), cur.size
        scale *= 0.8


def main() -> None:
    src = Path(sys.argv[1]).expanduser()
    dest = ROOT / "docs/design/research2" / sys.argv[2]
    dest.mkdir(parents=True, exist_ok=True)
    fold = None
    if "--fold" in sys.argv:
        fold = int(sys.argv[sys.argv.index("--fold") + 1])
    only = [a for a in sys.argv[3:] if not a.startswith("--") and not a.isdigit()]
    for p in sorted(src.glob("*.png")):
        if only and not any(o in p.name for o in only):
            continue
        im = Image.open(p)
        size, dims = save_under_budget(im, dest / f"{p.stem}.webp")
        line = f"{p.stem}.webp {dims[0]}x{dims[1]} {size // 1024} KB"
        if fold and im.height > fold and not p.stem.endswith(("-fold", "-logo")):
            h = 844 if p.stem.endswith("-390") else fold
            size2, dims2 = save_under_budget(
                im.crop((0, 0, im.width, min(h, im.height))), dest / f"{p.stem}-fold.webp"
            )
            line += f" | fold {dims2[0]}x{dims2[1]} {size2 // 1024} KB"
        print(line)


if __name__ == "__main__":
    main()
