"""The browser extension's parser fixture tests (Node's built-in test runner), run from pytest.

Skips cleanly when Node or the extension's dev dependency (linkedom; `npm ci --prefix extension`) is missing.
`make ext-test` installs it and runs the same tests directly.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"


def test_extension_node_tests():
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is not installed; run `make ext-test` where Node 20+ is available")
    if not (EXT / "node_modules" / "linkedom").is_dir():
        pytest.skip("extension/node_modules missing; run `npm ci --prefix extension` (or `make ext-test`)")
    # Explicit files: Node 26 resolves a bare directory argument as a module instead of a test folder.
    files = sorted(str(f.relative_to(ROOT)) for f in (EXT / "test").glob("*.test.js"))
    assert files, "no extension/test/*.test.js files"
    proc = subprocess.run(
        [node, "--test", *files],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    out = proc.stdout + proc.stderr
    assert proc.returncode == 0, out[-6000:]
    assert "# fail 0" in out or "ℹ fail 0" in out, out[-3000:]
