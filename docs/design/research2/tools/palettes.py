"""Contrast and colour-vision checks for the RESEARCH-2 candidate palettes.

    .venv/bin/python docs/design/research2/tools/palettes.py

Prints every text pair's WCAG contrast and, for each verdict trio, the CIEDE2000 distance between the colours under
normal vision and simulated deuteranopia / protanopia / tritanopia (Machado 2009, severity 1.0). Writes raw/palettes.json.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cvd import contrast, pair_metrics  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "raw/palettes.json"

PALETTES = {
    "A Cited (light)": {
        "colors": {
            "paper": "#FFFFFF", "ground": "#F6F7F9", "ink": "#14171C", "ink-2": "#3F4652", "ink-3": "#5B6370",
            "rule": "#E3E6EA", "rule-strong": "#8A939E", "lens": "#2348C9", "lens-tint": "#EAEFFC",
            "strong": "#005766", "strong-tint": "#E0F0F2", "partial": "#4A5260", "partial-tint": "#EEF0F3",
            "gap": "#BD400D", "gap-tint": "#FDEEE7",
        },
        "text_pairs": [
            ("ink", "paper"), ("ink", "ground"), ("ink-2", "paper"), ("ink-2", "ground"), ("ink-3", "paper"),
            ("ink-3", "ground"), ("lens", "paper"), ("lens", "ground"), ("lens", "lens-tint"), ("paper", "lens"),
            ("paper", "ink"), ("strong", "paper"), ("strong", "strong-tint"), ("partial", "paper"),
            ("partial", "partial-tint"), ("gap", "paper"), ("gap", "gap-tint"), ("rule-strong", "paper"),
            ("strong", "gap"),
        ],
        "verdicts": ("strong", "partial", "gap"),
    },
    "B Ledger (dark operate)": {
        "colors": {
            "bg": "#0E1014", "surface": "#161A20", "raised": "#1E242C", "rule": "#2B323C", "text": "#ECEFF3",
            "text-2": "#AEB6C1", "text-3": "#8D97A4", "signal": "#8FA8FF", "strong": "#6CCFE0", "partial": "#AEB6C1",
            "gap": "#FF9466",
        },
        "text_pairs": [
            ("text", "bg"), ("text", "surface"), ("text-2", "surface"), ("text-3", "surface"), ("text-3", "raised"),
            ("signal", "surface"), ("strong", "surface"), ("partial", "surface"), ("gap", "surface"), ("bg", "signal"),
        ],
        "verdicts": ("strong", "partial", "gap"),
    },
    "C Focus (light, one committed colour)": {
        "colors": {
            "paper": "#FFFFFF", "ground": "#F4F5F7", "ink": "#0F1115", "ink-2": "#424955", "ink-3": "#5D6572",
            "focus": "#2F2BD9", "focus-deep": "#1D1A8F", "focus-tint": "#ECEBFD", "strong": "#005F6B",
            "partial": "#4D5562", "gap": "#C4440E",
        },
        "text_pairs": [
            ("ink", "paper"), ("ink-2", "ground"), ("ink-3", "ground"), ("focus", "paper"), ("paper", "focus"),
            ("paper", "focus-deep"), ("focus", "focus-tint"), ("strong", "paper"), ("partial", "paper"), ("gap", "paper"),
        ],
        "verdicts": ("strong", "partial", "gap"),
    },
    "current DESIGN.md (eye test)": {
        "colors": {"strong": "#17784a", "partial": "#b07800", "gap": "#c42b2b", "paper": "#ffffff",
                   "duo-red": "#f05a4f", "duo-green": "#46b873", "lamp": "#ffd23f", "ink": "#0f1419"},
        "text_pairs": [("strong", "paper"), ("partial", "paper"), ("gap", "paper"), ("ink", "duo-red"),
                       ("ink", "duo-green"), ("ink", "lamp")],
        "verdicts": ("strong", "partial", "gap"),
    },
}  # fmt: skip


def main() -> None:
    out = {}
    for name, p in PALETTES.items():
        c = p["colors"]
        pairs = {f"{a} on {b}": round(contrast(c[a], c[b]), 2) for a, b in p["text_pairs"]}
        s, pa, g = p["verdicts"]
        cvd = {
            f"{s} vs {g}": pair_metrics(c[s], c[g]),
            f"{s} vs {pa}": pair_metrics(c[s], c[pa]),
            f"{pa} vs {g}": pair_metrics(c[pa], c[g]),
        }
        out[name] = {"colors": c, "contrast": pairs, "verdict_cvd_dE2000": cvd}
        print(f"\n## {name}")
        for k, v in pairs.items():
            flag = "" if v >= 4.5 else ("  (3:1 large/UI only)" if v >= 3 else "  FAIL")
            print(f"  {k}: {v}{flag}")
        for k, v in cvd.items():
            print(f"  {k}: {v}")
    OUT.write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
