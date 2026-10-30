"""Static checks on the Chrome MV3 extension: manifest fields, least-privilege permissions, no remote code, and the
privacy guardrails (no cookies, passwords, clicks or background crawling)."""

from __future__ import annotations

import json
import re
import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"
PLATFORMS = ("linkedin", "naukri", "indeed", "wellfound", "instahyre")


def manifest() -> dict:
    return json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))


def ext_sources() -> dict[str, str]:
    files = [*EXT.glob("*.js"), *EXT.glob("*.html"), *EXT.glob("lib/*.js"), *EXT.glob("parsers/*.js")]
    return {str(p.relative_to(EXT)): p.read_text(encoding="utf-8") for p in files}


def test_manifest_fields():
    m = manifest()
    assert m["manifest_version"] == 3
    assert m["name"] and len(m["name"]) <= 45
    assert re.fullmatch(r"\d+(\.\d+){0,3}", m["version"])
    assert 0 < len(m["description"]) <= 132
    assert sorted(m["permissions"]) == ["activeTab", "scripting", "storage"]
    assert m["background"] == {"service_worker": "background.js"}
    assert m["action"]["default_popup"] == "popup.html"
    for f in [m["background"]["service_worker"], m["action"]["default_popup"]]:
        assert (EXT / f).is_file(), f
    for size, rel in {**m["icons"], **m["action"]["default_icon"]}.items():
        data = (EXT / rel).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        w, h = struct.unpack(">II", data[16:24])
        assert (w, h) == (int(size), int(size)), rel
    csp = m["content_security_policy"]["extension_pages"]
    assert "script-src 'self'" in csp and "unsafe-eval" not in csp and "http" not in csp


def test_host_permissions_are_only_the_five_platforms_and_joblens():
    hosts = manifest()["host_permissions"]
    assert set(hosts) == {
        "https://www.linkedin.com/jobs/*",
        "https://www.naukri.com/*",
        "https://*.indeed.com/*",
        "https://wellfound.com/*",
        "https://www.instahyre.com/*",
        "https://getjoblens.vercel.app/*",
    }
    m = manifest()
    for key in (
        "content_scripts",
        "optional_host_permissions",
        "externally_connectable",
        "web_accessible_resources",
    ):
        assert key not in m, f"{key} widens what the extension touches"
    assert "<all_urls>" not in json.dumps(m)


def test_one_parser_per_platform_and_files_exist():
    for p in PLATFORMS:
        src = (EXT / "parsers" / f"{p}.js").read_text(encoding="utf-8")
        assert "function parse(document, location)" in src
        assert f"JobLensParsers = root.JobLensParsers || {{}}).{p} = mod" in src
    assert (EXT / "package.json").is_file() and (EXT / "package-lock.json").is_file()
    assert json.loads((EXT / "package.json").read_text())["devDependencies"].keys() == {"linkedom"}


def test_no_remote_code_and_no_dynamic_eval():
    for name, src in ext_sources().items():
        assert not re.search(r"<script[^>]+src=[\"']https?:", src), name
        assert not re.search(r"\beval\s*\(|new Function\s*\(|importScripts\(\s*[\"']https?:", src), name
        assert "innerHTML" not in src, f"{name}: build DOM with textContent"


def test_privacy_guardrails():
    srcs = ext_sources()
    for name, src in srcs.items():
        assert "document.cookie" not in src and "chrome.cookies" not in src, name
        assert not re.search(r"password", src, re.I), name
        assert "chrome.alarms" not in src and "setInterval" not in src, f"{name}: no background polling"
    for p in PLATFORMS + ("common",):
        src = re.sub(r"/\*.*?\*/|^\s*//.*$", "", srcs[f"parsers/{p}.js"], flags=re.S | re.M)  # code only
        # parsers are pure readers: no network, clicks, form submits, scrolling, navigation or page changes
        for bad in (
            "fetch(",
            "XMLHttpRequest",
            ".click(",
            ".submit(",
            "scrollTo",
            "scrollBy",
            "scrollIntoView",
            "location.assign",
            "location.href =",
            "setAttribute(",
            "appendChild",
            "removeChild",
            "chrome.",
        ):
            assert bad not in src, f"parsers/{p}.js uses {bad}"
    api = srcs["lib/api.js"]
    assert set(re.findall(r'"/api/[a-z/]+"', api)) == {'"/api/ext/pair"', '"/api/ext/jobs"'}
    assert 'credentials: "omit"' in api
    bg = srcs["background.js"]
    assert "fetch(" not in bg.replace("Api.pair(fetch", "").replace("Api.syncJobs(fetch", "").replace(
        "Api.unpair(fetch", ""
    ), "the worker only calls the JobLens API through lib/api.js"
