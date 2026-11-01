"""Colour-vision and small-size checks for RESEARCH-2 (logo + verdict colours + candidate palettes).

    .venv/bin/python docs/design/research2/tools/cvd.py render   # renders the current favicon via headless Chromium
    .venv/bin/python docs/design/research2/tools/cvd.py report   # CVD sheet + pair metrics + palette contrast table

Simulation: Machado, Oliveira & Fernandes (2009) matrices at severity 1.0, applied in linear sRGB.
Colour difference: CIEDE2000 on CIELAB (D65). Contrast: WCAG 2.x relative-luminance ratio.
"""

from __future__ import annotations

import json
import math
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[4]
R2 = ROOT / "docs/design/research2"
SCR = Path.home() / ".hermes/cache/scratch/joblens-r2/logo"
SCR.mkdir(parents=True, exist_ok=True)
CHROME = next(iter(sorted(Path.home().glob(".cache/ms-playwright/chromium-*/chrome-linux*/chrome"))), None)

M = {
    "normal": np.eye(3),
    "deuteranopia": np.array([[0.367322, 0.860646, -0.227968], [0.280085, 0.672501, 0.047413],
                              [-0.011820, 0.042940, 0.968881]]),
    "protanopia": np.array([[0.152286, 1.052583, -0.204868], [0.114503, 0.786281, 0.099216],
                            [-0.003882, -0.048116, 1.051998]]),
    "tritanopia": np.array([[1.255528, -0.076749, -0.178779], [-0.078411, 0.930809, 0.147602],
                            [0.004733, 0.691367, 0.303900]]),
}  # fmt: skip


def to_lin(c: np.ndarray) -> np.ndarray:
    c = c / 255.0
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0, 1)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * c ** (1 / 2.4) - 0.055) * 255.0


def hex2rgb(h: str) -> np.ndarray:
    h = h.lstrip("#")
    return np.array([int(h[i : i + 2], 16) for i in (0, 2, 4)], dtype=float)


def simulate_rgb(rgb: np.ndarray, kind: str) -> np.ndarray:
    return to_srgb(to_lin(rgb) @ M[kind].T)


def lum(rgb: np.ndarray) -> float:
    lin = to_lin(np.asarray(rgb, dtype=float))
    return float(0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2])


def contrast(a: str, b: str) -> float:
    la, lb = lum(hex2rgb(a)), lum(hex2rgb(b))
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def lab(rgb: np.ndarray) -> np.ndarray:
    lin = to_lin(np.asarray(rgb, dtype=float))
    xyz = np.array([[0.4124564, 0.3575761, 0.1804375], [0.2126729, 0.7151522, 0.0721750],
                    [0.0193339, 0.1191920, 0.9503041]]) @ lin  # fmt: skip
    xyz = xyz / np.array([0.95047, 1.0, 1.08883])
    f = np.where(xyz > (6 / 29) ** 3, np.cbrt(xyz), xyz / (3 * (6 / 29) ** 2) + 4 / 29)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def de2000(l1: np.ndarray, l2: np.ndarray) -> float:
    L1, a1, b1 = l1
    L2, a2, b2 = l2
    C1, C2 = math.hypot(a1, b1), math.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - math.sqrt(Cb**7 / (Cb**7 + 25**7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = math.hypot(a1p, b1), math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360
    h2p = math.degrees(math.atan2(b2, a2p)) % 360
    dLp, dCp = L2 - L1, C2p - C1p
    dh = h2p - h1p
    if C1p * C2p == 0:
        dh = 0
    elif dh > 180:
        dh -= 360
    elif dh < -180:
        dh += 360
    dHp = 2 * math.sqrt(C1p * C2p) * math.sin(math.radians(dh / 2))
    Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
    if C1p * C2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2
    else:
        hbp = (h1p + h2p + 360) / 2 if h1p + h2p < 360 else (h1p + h2p - 360) / 2
    T = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))  # fmt: skip
    dth = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    Rc = 2 * math.sqrt(Cbp**7 / (Cbp**7 + 25**7))
    Sl = 1 + 0.015 * (Lbp - 50) ** 2 / math.sqrt(20 + (Lbp - 50) ** 2)
    Sc, Sh = 1 + 0.045 * Cbp, 1 + 0.015 * Cbp * T
    Rt = -math.sin(math.radians(2 * dth)) * Rc
    return math.sqrt((dLp / Sl) ** 2 + (dCp / Sc) ** 2 + (dHp / Sh) ** 2 + Rt * (dCp / Sc) * (dHp / Sh))


def pair_metrics(a: str, b: str) -> dict:
    out = {"contrast": round(contrast(a, b), 2)}
    for k in M:
        sa, sb = simulate_rgb(hex2rgb(a), k), simulate_rgb(hex2rgb(b), k)
        out[k] = round(de2000(lab(sa), lab(sb)), 1)
    return out


def render() -> None:
    svg = (ROOT / "joblens/web/static/favicon.svg").read_text()
    html = SCR / "favicon.html"
    html.write_text(
        "<html><body style='margin:0;background:#fff'>"
        f"<div style='width:512px;height:512px'>{svg.replace('<svg ', '<svg width="512" height="512" ')}</div>"
        "</body></html>"
    )
    subprocess.run(
        [str(CHROME), "--headless=new", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
         "--window-size=512,512", f"--screenshot={SCR / 'favicon-512.png'}", f"file://{html}"],
        check=True, capture_output=True, timeout=60,
    )  # fmt: skip
    print("rendered", SCR / "favicon-512.png")


def font(size: int) -> ImageFont.ImageFont:
    for p in ("/usr/share/fonts/dejavu/DejaVuSans.ttf", "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def cvd_sheet(src: Path, out: Path, title: str) -> None:
    im = Image.open(src).convert("RGB")
    arr = np.asarray(im, dtype=float)
    cols = list(M)
    tile = 200
    sheet = Image.new("RGB", (len(cols) * (tile + 20) + 20, tile + 150), "#ffffff")
    d = ImageDraw.Draw(sheet)
    d.text((20, 6), title, fill="#111", font=font(15))
    for i, k in enumerate(cols):
        sim = to_srgb(to_lin(arr) @ M[k].T).astype(np.uint8)
        simg = Image.fromarray(sim)
        x = 20 + i * (tile + 20)
        sheet.paste(simg.resize((tile, tile), Image.LANCZOS), (x, 30))
        # 32px and 16px renditions, shown enlarged with nearest-neighbour so the pixels are visible
        for j, s in enumerate((32, 16)):
            small = simg.resize((s, s), Image.LANCZOS).resize((48, 48), Image.NEAREST)
            sheet.paste(small, (x + j * 60, tile + 40))
        d.text((x + 125, tile + 50), k, fill="#111", font=font(13))
        d.text((x + 125, tile + 68), "32px | 16px", fill="#555", font=font(11))
    sheet.save(out, quality=90)
    print("sheet", out)


PAIRS = {
    "logo halves: duochrome red vs green": ("#f05a4f", "#46b873"),
    "verdict: gap vs strong (DESIGN.md)": ("#c42b2b", "#17784a"),
    "verdict: partial vs strong": ("#b07800", "#17784a"),
    "verdict: partial vs gap": ("#b07800", "#c42b2b"),
}


def report() -> None:
    cvd_sheet(
        SCR / "favicon-512.png",
        R2 / "logo/current-mark-cvd.png",
        "Current JobLens favicon: normal vision and simulated CVD (Machado 2009, severity 1.0)",
    )
    res = {k: pair_metrics(*v) for k, v in PAIRS.items()}
    extra = json.loads(sys.argv[2]) if len(sys.argv) > 2 else {}
    for k, v in extra.items():
        res[k] = pair_metrics(*v)
    (R2 / "raw/cvd-pairs.json").write_text(json.dumps(res, indent=1))
    for k, v in res.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    {"render": render, "report": report}[sys.argv[1]]()
