"""Hotfix "private repo" (owner, docs/INBOX.md 2026-10-31T15:15Z): the GitHub repo is private, so no public page links
it or calls JobLens open source, /terms gives a contact that works (the JobLens LinkedIn page), and the browser
extension downloads from JobLens itself: a deterministic zip of an allow-list of extension files, built by
scripts/build_extension_zip.py (`make ext-zip`), committed under joblens/web/static/extension/ and served by /static.
Fictional data only: the synthetic index from test_match_retrieve and the fictional sample resume."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import zipfile
from functools import cache
from html.parser import HTMLParser
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.match import api as A
from joblens.match import embed as E
from joblens.match import feed as F
from joblens.match import retrieve as R
from joblens.match.vectors import load_index
from joblens.web import STATIC_IMMUTABLE
from joblens.web import demo as D
from joblens.web import router as web_router
from joblens.web import sample as S
from joblens.web import stats as web_stats
from tests.test_match_retrieve import FakeEmbedder, make_db

ROOT = Path(__file__).resolve().parents[1]
EXT = ROOT / "extension"
WEB = ROOT / "joblens" / "web"
ZIP_DIR = WEB / "static" / "extension"
BUILDER = ROOT / "scripts" / "build_extension_zip.py"
VERSION = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))["version"]
ZIP_NAME = f"joblens-extension-{VERSION}.zip"
TOP = f"joblens-extension-{VERSION}/"

REPO = "github.com/saumya-dabi"
OPEN_SOURCE = re.compile(r"open[\s-]+source", re.I)
LINKEDIN = "https://www.linkedin.com/company/getjoblens"
# H2 allow-list: the files the extension runs. Anything else in extension/ (node_modules/, test/, package.json,
# package-lock.json, README.md, stray files) never ships.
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
# the pages the hotfix names plus every sitemap page; the demo feed and a public job page are checked separately
PUBLIC_PAGES = sorted(
    {"/", "/terms", "/privacy", "/connect", "/check", "/jobs/sample", *web_router.SITEMAP_PATHS}
)


@pytest.fixture
def client(tmp_path, monkeypatch):
    """A synthetic index with vectors (so /jobs/sample and the demo feed show ranked cards); no session yet."""
    db = tmp_path / "private.db"
    make_db(db).close()
    fake = FakeEmbedder()
    E.run_embed(db, root=tmp_path / "vectors", embedder=fake, log=lambda **k: None)
    index = load_index(tmp_path / "vectors")
    monkeypatch.setattr(F, "get_index", lambda: index)
    E.set_query_embedder(fake)
    R.clear_meta_cache()
    F.VEC_CACHE.clear()
    A.clear_cache()
    web_stats.clear()
    D.limiter.reset()
    S.clear_cache()
    settings = Settings(
        PUBLIC_BASE_URL="https://joblens.club/", JOBLENS_DB_PATH=db, JOBLENS_LLM_ENABLED=False
    )
    with TestClient(create_app(settings), base_url="https://testserver") as c:
        yield c
    E.set_query_embedder(None)
    R.clear_meta_cache()
    A.clear_cache()
    D.limiter.reset()
    S.clear_cache()


class _Anchors(HTMLParser):
    """Every <a> in a page: its attributes and its visible text."""

    def __init__(self) -> None:
        super().__init__()
        self.found: list[tuple[dict[str, str | None], str]] = []
        self._open: tuple[dict[str, str | None], list[str]] | None = None

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self._open = (dict(attrs), [])

    def handle_data(self, data):
        if self._open is not None:
            self._open[1].append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._open is not None:
            self.found.append((self._open[0], "".join(self._open[1]).strip()))
            self._open = None


def _anchors(html: str) -> list[tuple[dict[str, str | None], str]]:
    p = _Anchors()
    p.feed(html)
    return p.found


def _assert_private(html: str, where: str) -> None:
    assert REPO not in html, f"{where} links the private repo"
    said = OPEN_SOURCE.search(html)
    assert said is None, f"{where} says {said.group(0)!r}"


@cache
def _builder():
    assert BUILDER.is_file(), "scripts/build_extension_zip.py builds the extension zip"
    spec = importlib.util.spec_from_file_location("build_extension_zip", BUILDER)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _allow_listed(ext: Path) -> list[str]:
    return sorted(
        {p.relative_to(ext).as_posix() for pattern in ALLOW for p in ext.glob(pattern) if p.is_file()}
    )


def _ext_copy(tmp_path: Path) -> Path:
    copy = tmp_path / "extension"
    shutil.copytree(EXT, copy, ignore=shutil.ignore_patterns("node_modules"))
    return copy


def _names(data: bytes) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        return zf.namelist()


# ------------------------------------------------------------------------------------------------ public pages


@pytest.mark.parametrize("path", PUBLIC_PAGES)
def test_public_page_never_links_the_private_repo_or_says_open_source(client, path):
    r = client.get(path)
    assert r.status_code == 200, path
    _assert_private(r.text, path)


def test_demo_feed_and_job_pages_never_link_the_private_repo_or_say_open_source(client):
    feed = client.get("/demo")  # follows the 303 into a guest session's ranked demo feed
    assert feed.status_code == 200 and re.search(r"/p/\d+/feed$", str(feed.url))
    assert 'class="job-card"' in feed.text  # a real feed, not an error page
    _assert_private(feed.text, "the demo feed")
    job_ids = re.findall(r'href="/jobs/(\d+)"', client.get("/jobs/sample").text)
    assert job_ids, "the sample feed links public job pages"
    job = client.get(f"/jobs/{job_ids[0]}")
    assert job.status_code == 200
    _assert_private(job.text, "a public job page")


def test_terms_contact_is_the_joblens_linkedin_page(client):
    html = client.get("/terms").text
    contact = html.split("<h2>Contact and changes</h2>", 1)[1].split("</article>", 1)[0]
    links = _anchors(contact)
    assert len(links) == 1, links
    attrs, text = links[0]
    assert attrs.get("href") == LINKEDIN and text == "linkedin.com/company/getjoblens"
    assert "noopener" in (attrs.get("rel") or "").split()
    assert "If these terms change, this page changes with them." in contact
    assert "@" not in contact and "mailto:" not in contact  # no email address
    assert "saumya" not in html.lower()  # no person's name


def test_no_template_or_static_text_file_names_the_private_repo():
    seen = []
    for root in (WEB / "templates", WEB / "static"):
        for p in sorted(root.rglob("*")):
            if not p.is_file():
                continue
            data = p.read_bytes()
            if b"\0" in data:
                continue  # binary: images, fonts and the extension zip (its entries are checked below)
            seen.append(p.relative_to(WEB).as_posix())
            assert REPO.encode() not in data, p.relative_to(ROOT).as_posix()
    assert {"templates/terms.html", "templates/connect.html", "static/app.js"} <= set(seen)


# ------------------------------------------------------------------------------------------------ the /connect link


def test_connect_links_the_versioned_zip_and_the_app_serves_it(client):
    hrefs = [
        a["href"] for a, _ in _anchors(client.get("/connect").text) if "/extension/" in (a.get("href") or "")
    ]
    assert len(hrefs) == 1 and hrefs[0].startswith(f"/static/extension/{ZIP_NAME}?v="), hrefs
    r = client.get(hrefs[0])
    assert r.status_code == 200
    assert "zip" in r.headers["content-type"], r.headers["content-type"]
    assert r.headers["cache-control"] == STATIC_IMMUTABLE  # a static() ?v= URL
    assert r.content == (ZIP_DIR / ZIP_NAME).read_bytes()


def test_connect_takes_the_extension_version_from_the_manifest(client, tmp_path, monkeypatch):
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({**json.loads((EXT / "manifest.json").read_text()), "version": "9.8.7"}))
    monkeypatch.setattr(web_router, "EXTENSION_MANIFEST", manifest)
    html = client.get("/connect").text
    assert "Download the extension (v9.8.7, zip)" in html
    assert 'href="/static/extension/joblens-extension-9.8.7.zip?v=' in html
    assert "<code>joblens-extension-9.8.7</code>" in html


def test_connect_renders_without_the_extension_folder(client, tmp_path, monkeypatch):
    """The Vercel deploy ships only the joblens package: no extension/manifest.json (the /connect 500 of 2026-12-05).
    The version then comes from the zip in static/extension/."""
    monkeypatch.setattr(web_router, "EXTENSION_MANIFEST", tmp_path / "missing" / "manifest.json")
    r = client.get("/connect")
    assert r.status_code == 200, r.text[:300]
    version = json.loads((EXT / "manifest.json").read_text())["version"]
    assert f"Download the extension (v{version}, zip)" in r.text


# ------------------------------------------------------------------------------------------------ the zip


def test_committed_zip_is_the_only_one_and_equals_a_fresh_build():
    """Drift guard: editing extension/ without `make ext-zip` (and committing the new zip) fails `make check`."""
    assert sorted(p.name for p in ZIP_DIR.glob("joblens-extension-*.zip")) == [ZIP_NAME]
    name, data = _builder().build_zip(EXT)
    assert name == ZIP_NAME
    if (ZIP_DIR / ZIP_NAME).read_bytes() != data:
        pytest.fail(f"{ZIP_NAME} is stale: run `make ext-zip` and commit the zip")


def test_zip_lists_exactly_the_allow_list_under_one_top_folder():
    names = _names((ZIP_DIR / ZIP_NAME).read_bytes())
    assert names and all(n.startswith(TOP) for n in names), names
    shipped = sorted(n.removeprefix(TOP) for n in names)
    assert shipped == _allow_listed(EXT)
    assert {
        "manifest.json",
        "background.js",
        "popup.html",
        "lib/api.js",
        "parsers/linkedin.js",
        "icons/icon128.png",
    } <= set(shipped)
    for s in shipped:
        assert not s.startswith(("node_modules/", "test/")), s
        assert Path(s).name not in ("package.json", "package-lock.json", "README.md"), s


def test_zip_manifest_version_matches_the_file_name():
    zips = sorted(ZIP_DIR.glob("joblens-extension-*.zip"))
    assert zips
    for path in zips:
        version = re.fullmatch(r"joblens-extension-(.+)\.zip", path.name).group(1)
        with zipfile.ZipFile(path) as zf:
            manifest = json.loads(zf.read(f"joblens-extension-{version}/manifest.json"))
            shipped = {n: zf.read(n) for n in zf.namelist()}
        assert manifest["version"] == version == VERSION, path.name
        assert not [n for n, data in shipped.items() if REPO.encode() in data]


def test_zip_bytes_are_deterministic(tmp_path):
    b = _builder()
    first = b.build_zip(EXT)
    assert b.build_zip(EXT) == first, "two builds differ"
    copy = _ext_copy(tmp_path)
    for i, p in enumerate(sorted(copy.rglob("*"))):  # other file times and modes must not change a byte
        if p.is_file():
            os.utime(p, (1_700_000_000 + i * 3600, 1_700_000_000 + i * 3600))
            p.chmod(0o755 if i % 2 else 0o600)
    assert b.build_zip(copy) == first, "the zip depends on file times or modes"
    with zipfile.ZipFile(io.BytesIO(first[1])) as zf:
        infos = zf.infolist()
        assert zf.comment == b""
    assert [i.filename for i in infos] == sorted(i.filename for i in infos)
    for info in infos:
        assert info.date_time == (1980, 1, 1, 0, 0, 0), info.filename
        assert info.compress_type == zipfile.ZIP_DEFLATED, info.filename
        assert (info.external_attr >> 16) & 0o7777 == 0o644, info.filename
        assert info.extra == b"", info.filename


def test_build_ships_only_allow_listed_files(tmp_path):
    copy = _ext_copy(tmp_path)
    for junk in (
        "node_modules/linkedom/index.js",
        "test/more.test.js",
        "package.json",
        "notes.md",
        ".env",
        "lib/vendor/extra.js",
        "parsers/README.md",
        "icons/icon.svg",
        "popup.js.map",
    ):
        f = copy / junk
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("// fictional junk\n")
    name, data = _builder().build_zip(copy)
    assert name == ZIP_NAME
    assert sorted(n.removeprefix(TOP) for n in _names(data)) == _allow_listed(EXT)


def test_build_writes_one_zip_and_deletes_older_versions(tmp_path):
    b = _builder()
    out = tmp_path / "out"
    out.mkdir()
    (out / "joblens-extension-0.0.1.zip").write_bytes(b"older")
    (out / "notes.txt").write_text("not a build output")
    path = b.write_zip(EXT, out)
    assert path == out / ZIP_NAME
    assert sorted(p.name for p in out.iterdir()) == [ZIP_NAME, "notes.txt"]
    assert path.read_bytes() == b.build_zip(EXT)[1]


def test_build_fails_loudly_when_a_shipped_file_links_the_private_repo(tmp_path):
    b = _builder()
    copy = _ext_copy(tmp_path)
    (copy / "README.md").write_text(f"https://{REPO}/joblens\n")  # not shipped, so not a problem
    b.build_zip(copy)
    target = copy / "parsers" / "common.js"
    target.write_text(
        target.read_text(encoding="utf-8") + f"\n// https://{REPO}/joblens/issues\n", encoding="utf-8"
    )
    out = tmp_path / "out"
    out.mkdir()
    (out / "joblens-extension-0.0.1.zip").write_bytes(b"older")
    with pytest.raises(b.BuildError, match=r"parsers/common\.js"):
        b.write_zip(copy, out)
    assert [p.name for p in out.iterdir()] == ["joblens-extension-0.0.1.zip"]  # nothing written or deleted


def test_make_ext_zip_entry_point_exits_nonzero_with_the_reason(tmp_path, monkeypatch, capsys):
    b = _builder()
    copy, out = _ext_copy(tmp_path), tmp_path / "static" / "extension"
    monkeypatch.setattr(b, "EXT_DIR", copy)
    monkeypatch.setattr(b, "OUT_DIR", out)
    assert b.main() == 0
    assert [p.name for p in out.iterdir()] == [ZIP_NAME]
    (copy / "popup.html").write_text(f'<a href="https://{REPO}/joblens">source</a>\n')
    assert b.main() == 1
    assert "popup.html" in capsys.readouterr().err
