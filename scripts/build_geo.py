"""Rebuild joblens/ingest/data/geonames.tsv.gz from the GeoNames dumps (CC BY 4.0, https://www.geonames.org).

    .venv/bin/python scripts/build_geo.py            # downloads into .cache/geonames/ when missing

The output is one gzipped TSV with three record types, read by joblens.ingest.geo_data:

    C  iso2  iso3  name  continent  capital
    A  cc  admin1_code  name  ascii_name
    P  name  ascii_name  cc  admin1_code  population  alt_keys ('|'-joined folded names, big cities only)

Cities come from cities5000 (every place with population >= 5000). Alternate names are kept only for cities with
population > ALT_MIN_POP (50k) and only in Latin script, as folded lookup keys, to keep the file small.
"""

from __future__ import annotations

import argparse
import gzip
import io
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from joblens.ingest.geo_data import fold, is_latin  # noqa: E402

BASE = "https://download.geonames.org/export/dump/"
CACHE = ROOT / ".cache" / "geonames"
OUT = ROOT / "joblens" / "ingest" / "data" / "geonames.tsv.gz"
ALT_MIN_POP = 50_000
SKIP_FEATURES = {"PPLH", "PPLQ", "PPLW", "PPLCH", "STLMT"}


def fetch(name: str) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / name
    if not path.exists():
        print(f"downloading {name}", file=sys.stderr)
        urllib.request.urlretrieve(BASE + name, path)  # noqa: S310 (fixed https host)
    return path


def countries() -> list[list[str]]:
    rows = []
    for line in fetch("countryInfo.txt").read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        f = line.rstrip("\r").split("\t")
        rows.append(["C", f[0], f[1], f[4], f[8], f[5]])
    return rows


def admin1() -> list[list[str]]:
    rows = []
    for line in fetch("admin1CodesASCII.txt").read_text(encoding="utf-8").splitlines():
        f = line.split("\t")
        if len(f) < 3:
            continue
        cc, _, code = f[0].partition(".")
        rows.append(["A", cc, code, f[1], f[2]])
    return rows


def cities(source: str) -> list[list[str]]:
    with zipfile.ZipFile(fetch(f"{source}.zip")) as z:
        text = io.TextIOWrapper(z.open(f"{source}.txt"), encoding="utf-8")
        rows = []
        for line in text:
            f = line.rstrip("\n").split("\t")
            if f[7] in SKIP_FEATURES:
                continue
            name, ascii_name, pop = f[1], f[2], int(f[14] or 0)
            alts = ""
            if pop > ALT_MIN_POP and f[3]:
                own = {fold(name), fold(ascii_name)}
                keys = []
                for alt in f[3].split(","):
                    k = fold(alt)
                    if len(k) < 3 or k in own or not is_latin(alt) or k in keys:
                        continue
                    keys.append(k)
                alts = "|".join(keys)
            rows.append(["P", name, ascii_name, f[8], f[10], str(pop), alts])
    rows.sort(key=lambda r: (r[3], -int(r[5]), r[1]))
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--cities", default="cities5000", choices=["cities500", "cities1000", "cities5000", "cities15000"]
    )
    args = ap.parse_args()
    rows = countries() + admin1() + cities(args.cities)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    body = "".join("\t".join(r) + "\n" for r in rows)
    header = (
        "# GeoNames-derived tables (CC BY 4.0, https://www.geonames.org). Built by scripts/build_geo.py.\n"
    )
    with gzip.GzipFile(OUT, "wb", compresslevel=9, mtime=0) as fh:
        fh.write((header + body).encode("utf-8"))
    n = {k: sum(1 for r in rows if r[0] == k) for k in "CAP"}
    print(f"wrote {OUT.relative_to(ROOT)}: {OUT.stat().st_size / 1e6:.2f} MB, {n}")


if __name__ == "__main__":
    main()
