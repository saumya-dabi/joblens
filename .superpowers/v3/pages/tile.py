"""Tile full-page shots for vision review: a tall 390 shot becomes side-by-side columns; a tall 1440 shot becomes
stacked segments saved as separate files. Usage: .venv/bin/python tile.py SHOT.png [--seg 1800] [--cols 4]"""

import sys
from pathlib import Path

from PIL import Image

src = Path(sys.argv[1])
seg = 1800
cols = 4
args = sys.argv[2:]
for i, a in enumerate(args):
    if a == "--seg":
        seg = int(args[i + 1])
    if a == "--cols":
        cols = int(args[i + 1])
im = Image.open(src).convert("RGB")
w, h = im.size
out = src.parent.parent / "tiles"
out.mkdir(exist_ok=True)
if w <= 500:
    # phone: columns of `seg` px, `cols` per sheet
    parts = [im.crop((0, y, w, min(y + seg, h))) for y in range(0, h, seg)]
    for s in range(0, len(parts), cols):
        group = parts[s : s + cols]
        sheet = Image.new("RGB", (w * len(group) + 12 * (len(group) - 1), seg), (200, 40, 160))
        for k, p in enumerate(group):
            sheet.paste(p, (k * (w + 12), 0))
        name = out / f"{src.stem}-sheet{s // cols + 1}.png"
        sheet.save(name)
        print(name)
else:
    for k, y in enumerate(range(0, h, seg)):
        part = im.crop((0, y, w, min(y + seg, h)))
        name = out / f"{src.stem}-part{k + 1}.png"
        part.save(name)
        print(name)
