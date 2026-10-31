"""Build the browser extension's download, joblens/web/static/extension/joblens-extension-<version>.zip (`make ext-zip`).

/connect links the zip through the templates' static() helper (a versioned /static URL) and visitors install it with
"Load unpacked" (docs/extension.md). The zip is committed: tests/test_private_repo.py fails `make check` when it no
longer equals a fresh build, so run this after every change under extension/ and commit the result.

- Allow-list, never a deny-list: only the files the extension runs ship (ALLOW). node_modules/, test/,
  package.json, package-lock.json, README.md and anything else in extension/ stay out.
- Every entry sits under one top folder, joblens-extension-<version>/, the folder "Load unpacked" points at.
- Deterministic bytes: sorted entries, a fixed 1980-01-01 00:00:00 timestamp, mode 0644, deflate, no extra fields
  and no comment, so two builds of the same files are byte-identical whatever the files' times and modes.
- Older joblens-extension-*.zip files in the output directory are deleted, so one version is served.
- Fails loudly when a shipped file names the private repo (github.com/saumya-dabi).
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import stat
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = ROOT / "extension"
OUT_DIR = ROOT / "joblens" / "web" / "static" / "extension"
ALLOW = (
    "manifest.json",
    "background.js",
    "popup.html",
    "popup.js",
    "popup.css",
    "lib/*.js",
    "parsers/*.js",
    "icons/*.png",
)
FORBIDDEN = b"github.com/saumya-dabi"  # the repo is private: nothing that ships may point at it
EPOCH = (1980, 1, 1, 0, 0, 0)  # the earliest time a zip entry can carry
MODE = stat.S_IFREG | 0o644


class BuildError(Exception):
    """The extension tree can't ship as it is."""


def manifest_version(ext_dir: Path) -> str:
    version = json.loads((ext_dir / "manifest.json").read_text(encoding="utf-8")).get("version")
    if not isinstance(version, str) or not re.fullmatch(r"\d+(\.\d+){0,3}", version):
        raise BuildError(
            f"{ext_dir / 'manifest.json'}: version {version!r} is not 1 to 4 dot-separated integers"
        )
    return version


def shipped_files(ext_dir: Path) -> list[str]:
    """The allow-listed files under ext_dir, as sorted posix paths relative to it."""
    names: set[str] = set()
    for pattern in ALLOW:
        found = [p.relative_to(ext_dir).as_posix() for p in ext_dir.glob(pattern) if p.is_file()]
        if not found:
            raise BuildError(f"{ext_dir / pattern}: nothing to ship")
        names.update(found)
    return sorted(names)


def build_zip(ext_dir: Path = EXT_DIR) -> tuple[str, bytes]:
    """The zip's file name and bytes for the extension in ext_dir (nothing is written)."""
    top = f"joblens-extension-{manifest_version(ext_dir)}"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        for rel in shipped_files(ext_dir):
            data = (ext_dir / rel).read_bytes()
            if FORBIDDEN in data:
                raise BuildError(f"{ext_dir / rel} contains {FORBIDDEN.decode()}: the repo is private")
            info = zipfile.ZipInfo(f"{top}/{rel}", date_time=EPOCH)
            info.create_system = 3  # unix, so unzip tools read the mode below
            info.external_attr = MODE << 16
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, data, compresslevel=9)
    return f"{top}.zip", buf.getvalue()


def write_zip(ext_dir: Path = EXT_DIR, out_dir: Path = OUT_DIR) -> Path:
    """Write the zip into out_dir and delete older joblens-extension-*.zip files there. Identical bytes are left in
    place, so the static() URL (versioned by mtime) only changes when the zip does."""
    name, data = build_zip(ext_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name
    if not path.is_file() or path.read_bytes() != data:
        tmp = path.with_name(name + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(path)  # the live site serves this directory: never a half-written zip
    for old in out_dir.glob("joblens-extension-*.zip"):
        if old != path:
            old.unlink()
    return path


def main() -> int:
    try:
        path = write_zip(EXT_DIR, OUT_DIR)
    except BuildError as e:
        print(f"build_extension_zip: {e}", file=sys.stderr)
        return 1
    data = path.read_bytes()
    with zipfile.ZipFile(path) as zf:
        count = len(zf.namelist())
    shown = path.relative_to(ROOT) if path.is_relative_to(ROOT) else path
    print(f"{shown}: {count} files, {len(data)} bytes, sha256 {hashlib.sha256(data).hexdigest()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
