"""Check candidate open-licence fonts for RESEARCH-2: licence dir, rupee glyph, default zero, tnum/zero features,
and the real woff2 size of a Latin subset (Basic Latin + Latin-1 + General Punctuation + U+20B9).

Run with a scratch venv that has fonttools + brotli (the project venv has no brotli):
    ~/.hermes/cache/scratch/fontvenv/bin/python docs/design/research2/tools/fonts.py
Fonts are fetched from github.com/google/fonts (the ofl/ directory = SIL Open Font License 1.1) into the scratch dir.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import httpx
from fontTools import subset
from fontTools.ttLib import TTFont

SCR = Path.home() / ".hermes/cache/scratch/joblens-r2/fonts"
SCR.mkdir(parents=True, exist_ok=True)
OUT = Path(__file__).resolve().parents[1] / "raw/fonts.json"
BASE = "https://raw.githubusercontent.com/google/fonts/main/"

CANDIDATES = {
    "Atkinson Hyperlegible Next": "ofl/atkinsonhyperlegiblenext/AtkinsonHyperlegibleNext[wght].ttf",
    "Atkinson Hyperlegible Mono": "ofl/atkinsonhyperlegiblemono/AtkinsonHyperlegibleMono[wght].ttf",
    "Atkinson Hyperlegible (2020)": "ofl/atkinsonhyperlegible/AtkinsonHyperlegible-Regular.ttf",
    "Inter": "ofl/inter/Inter[opsz,wght].ttf",
    "IBM Plex Sans": "ofl/ibmplexsans/IBMPlexSans[wdth,wght].ttf",
    "IBM Plex Mono": "ofl/ibmplexmono/IBMPlexMono-Regular.ttf",
    "Geist": "ofl/geist/Geist[wght].ttf",
    "Geist Mono": "ofl/geistmono/GeistMono[wght].ttf",
    "Instrument Sans": "ofl/instrumentsans/InstrumentSans[wdth,wght].ttf",
    "Public Sans": "ofl/publicsans/PublicSans[wght].ttf",
    "Source Serif 4": "ofl/sourceserif4/SourceSerif4[opsz,wght].ttf",
    "Newsreader": "ofl/newsreader/Newsreader[opsz,wght].ttf",
    "Fraunces": "ofl/fraunces/Fraunces[SOFT,WONK,opsz,wght].ttf",
    "JetBrains Mono": "ofl/jetbrainsmono/JetBrainsMono[wght].ttf",
    "Hanken Grotesk": "ofl/hankengrotesk/HankenGrotesk[wght].ttf",
    "Schibsted Grotesk": "ofl/schibstedgrotesk/SchibstedGrotesk[wght].ttf",
    "Mona Sans": "ofl/monasans/MonaSans[wdth,wght].ttf",
    "Bricolage Grotesque": "ofl/bricolagegrotesque/BricolageGrotesque[opsz,wdth,wght].ttf",
}

UNICODES = (
    list(range(0x20, 0x7F))
    + list(range(0xA0, 0x100))
    + list(range(0x2000, 0x2070))
    + [0x20B9, 0x20AC, 0x2192, 0x2190]
)


def features(f: TTFont) -> list[str]:
    if "GSUB" not in f:
        return []
    return sorted({fr.FeatureTag for fr in f["GSUB"].table.FeatureList.FeatureRecord})


def woff2_size(path: Path, wght: int | None = None) -> int:
    f = TTFont(path)
    if wght is not None and "fvar" in f:
        from fontTools.varLib import instancer

        axes = {a.axisTag: a.defaultValue for a in f["fvar"].axes}
        axes["wght"] = wght
        f = instancer.instantiateVariableFont(f, axes)
    opts = subset.Options()
    opts.flavor = "woff2"
    opts.layout_features = ["kern", "liga", "calt", "tnum", "zero", "case", "ss01", "ss02"]
    opts.name_IDs = ["*"]
    s = subset.Subsetter(opts)
    s.populate(unicodes=UNICODES)
    s.subset(f)
    buf = io.BytesIO()
    f.flavor = "woff2"
    f.save(buf)
    return buf.tell()


def main() -> None:
    res = {}
    with httpx.Client(timeout=60, follow_redirects=True) as c:
        for name, rel in CANDIDATES.items():
            p = SCR / Path(rel).name
            if not p.exists():
                r = c.get(BASE + rel)
                if r.status_code != 200:
                    res[name] = {"error": f"HTTP {r.status_code}", "url": BASE + rel}
                    print(name, "HTTP", r.status_code)
                    continue
                p.write_bytes(r.content)
            f = TTFont(p)
            cmap = f.getBestCmap()
            axes = (
                {a.axisTag: [a.minValue, a.defaultValue, a.maxValue] for a in f["fvar"].axes}
                if "fvar" in f
                else {}
            )
            info = {
                "source": "https://github.com/google/fonts/tree/main/" + str(Path(rel).parent),
                "licence_dir": rel.split("/")[0],
                "axes": axes,
                "glyphs": len(f.getGlyphOrder()),
                "rupee_U+20B9": 0x20B9 in cmap,
                "zero_glyph": cmap.get(0x30),
                "features": [
                    t
                    for t in features(f)
                    if t in ("tnum", "zero", "ss01", "ss02", "case", "cv01", "cv11", "salt")
                ],
                "woff2_latin_subset_default_bytes": woff2_size(p),
                "woff2_latin_subset_wght400_bytes": woff2_size(p, 400) if "wght" in axes else None,
            }
            res[name] = info
            print(name, json.dumps(info))
    OUT.write_text(json.dumps(res, indent=1))


if __name__ == "__main__":
    main()
