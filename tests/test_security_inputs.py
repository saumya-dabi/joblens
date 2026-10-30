"""S8 security review: resume upload parser bombs and paste SSRF edge cases. All inputs are synthetic and fictional."""

from __future__ import annotations

import io
import time
import zipfile
import zlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from joblens.config import Settings
from joblens.main import create_app
from joblens.paste.fetch import PasteError, check_url, ip_allowed, resolve_public
from joblens.profile import extract
from joblens.profile.extract import ExtractionError, extract_text

FICTIONAL_LINE = "FICTIONAL resume for tests: Backend Engineer, Python, PostgreSQL, Kafka, eight years. "


def _pdf_with_stream(content: bytes) -> bytes:
    """A one-page PDF whose content stream is `content`, Flate-compressed."""
    comp = zlib.compress(content, 9)
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R"
        b" /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(comp) + comp + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n" % i + o + b"\nendobj\n")
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1))
    for off in offsets:
        out.write(b"%010d 00000 n \n" % off)
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objs) + 1, xref))
    return out.getvalue()


def _docx(body_xml_extra: bytes = b"", extra_files: dict[str, bytes] | None = None) -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph(FICTIONAL_LINE * 3)
    buf = io.BytesIO()
    d.save(buf)
    src = zipfile.ZipFile(io.BytesIO(buf.getvalue()))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "word/document.xml" and body_xml_extra:
                data = data.replace(b"<w:body>", b"<w:body>" + body_xml_extra, 1)
            z.writestr(info.filename, data)
        for name, data in (extra_files or {}).items():
            z.writestr(name, data)
    return out.getvalue()


# ------------------------------------------------------------------------------------------------ uploads


def test_pdf_decompression_bomb_is_a_clean_422():
    """300 MB of zeros-like content in a 300 KB PDF: pypdf's LimitReachedError used to escape as a 500."""
    bomb = _pdf_with_stream(b"BT /F1 12 Tf 72 712 Td (FICTIONAL) Tj ET\n" + b" " * (300 * 1024 * 1024))
    assert len(bomb) < 1024 * 1024
    t = time.perf_counter()
    with pytest.raises(ExtractionError) as e:
        extract_text(bomb, 5 * 1024 * 1024)
    assert e.value.status_code == 422
    assert time.perf_counter() - t < 5


def test_pdf_stream_over_resume_limit_refused_but_normal_pdf_reads():
    big = _pdf_with_stream(
        b"BT /F1 12 Tf 72 712 Td (FICTIONAL) Tj ET\n" + b" " * 9_000_000
    )  # > 8 MB inflated
    with pytest.raises(ExtractionError):
        extract_text(big, 5 * 1024 * 1024)
    ok = _pdf_with_stream(f"BT /F1 10 Tf 72 712 Td ({FICTIONAL_LINE * 3}) Tj ET".encode())
    assert "FICTIONAL resume" in extract_text(ok, 5 * 1024 * 1024).text


def test_docx_xml_bomb_refused_fast():
    """A ~130 KB DOCX whose document.xml unpacks to 33 MB of empty paragraphs took 41 s and 700 MB before."""
    para = b"<w:p><w:r><w:t>x</w:t></w:r></w:p>"
    bomb = _docx(para * 1_000_000)
    assert len(bomb) < 1024 * 1024
    t = time.perf_counter()
    with pytest.raises(ExtractionError) as e:
        extract_text(bomb, 5 * 1024 * 1024)
    assert e.value.status_code == 422
    assert time.perf_counter() - t < 3


def test_docx_block_cap_bounds_work():
    para = b"<w:p><w:r><w:t>x</w:t></w:r></w:p>"
    many = _docx(para * 60_000)  # 2 MB of XML: under the size cap, over the block cap
    t = time.perf_counter()
    out = extract_text(many, 5 * 1024 * 1024)
    assert time.perf_counter() - t < 5
    assert out.text.count("\n") <= extract.MAX_DOCX_BLOCKS + 5


def test_docx_zip_bomb_refused():
    bomb = _docx(extra_files={"word/media/fictional.bin": b"\0" * (extract.MAX_DOCX_UNCOMPRESSED + 1)})
    assert len(bomb) < 1024 * 1024
    with pytest.raises(ExtractionError):
        extract_text(bomb, 5 * 1024 * 1024)


def test_docx_external_entities_not_resolved():
    """XXE: an entity pointing at a local file must not be expanded into the resume text."""
    import docx  # noqa: F401 - python-docx's parser has resolve_entities=False

    doc = _docx()
    src = zipfile.ZipFile(io.BytesIO(doc))
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        for info in src.infolist():
            data = src.read(info.filename)
            if info.filename == "word/document.xml":
                data = data.replace(
                    b"<w:document",
                    b'<!DOCTYPE w:document [<!ENTITY xxe SYSTEM "file:///etc/hostname">]><w:document',
                    1,
                ).replace(b"FICTIONAL resume", b"&xxe; FICTIONAL resume", 1)
            z.writestr(info.filename, data)
    try:
        text = extract_text(out.getvalue(), 5 * 1024 * 1024).text
    except ExtractionError:
        return  # refusing the file is fine too
    hostfile = Path("/etc/hostname")
    hostname = hostfile.read_text().strip() if hostfile.exists() else ""
    assert not hostname or hostname not in text


def test_upload_api_bomb_is_422_not_500(tmp_path):
    settings = Settings(
        PUBLIC_BASE_URL="https://getjoblens.vercel.app/",
        JOBLENS_DB_PATH=tmp_path / "u.db",
        JOBLENS_LLM_ENABLED=False,
    )
    bomb = _pdf_with_stream(b"BT /F1 12 Tf 72 712 Td (FICTIONAL) Tj ET\n" + b" " * (100 * 1024 * 1024))
    with TestClient(create_app(settings), base_url="https://testserver", raise_server_exceptions=False) as c:
        r = c.post("/api/profile", files={"file": ("fictional.pdf", bomb, "application/pdf")})
        assert r.status_code == 422, r.text
        r = c.post(
            "/api/profile",
            files={"file": ("fictional.txt", b"x" * (5 * 1024 * 1024 + 10), "text/plain")},
        )
        assert r.status_code == 413
        r = c.post("/api/profile", headers={"Content-Length": str(50 * 1024 * 1024)}, content=b"")
        assert r.status_code in (413, 415)


# ------------------------------------------------------------------------------------------------ SSRF


@pytest.mark.parametrize(
    "url",
    [
        "http://0x7f.1/",  # hex
        "http://127.1/",  # short form
        "http://0177.0.0.1/",  # octal
        "http://2130706433/",  # decimal
        "http://017700000001/",
        "http://[::ffff:7f00:1]/",  # IPv4-mapped IPv6, hex form
        "http://[0:0:0:0:0:ffff:127.0.0.1]/",
        "http://[::]/",
        "http://[fe80::1%25eth0]/",  # link-local with zone
        "http://[64:ff9b::a9fe:a9fe]/",  # NAT64 of the metadata IP
        "http://[2002:7f00:1::]/",  # 6to4 of loopback
        "http://169.254.169.254:80/",
        "http://127.0.0.1:8710/healthz",  # our own API port
        "http://LOCALHOST./",
        "http://foo.localhost/",
    ],
)
def test_ssrf_encodings_and_ipv6_blocked(url):
    def resolver(host, port):  # the system resolver's view of numeric/short forms
        import socket

        return sorted({str(i[4][0]) for i in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)})

    with pytest.raises(PasteError) as e:
        host, port = check_url(url)
        resolve_public(host, port, resolver)
    assert e.value.code == "blocked_host", url


@pytest.mark.parametrize(
    "ip", ["0.0.0.0", "100.64.0.1", "192.0.0.8", "198.18.0.1", "240.0.0.1", "::", "fc00::1"]
)
def test_ssrf_reserved_ranges(ip):
    assert not ip_allowed(ip)
