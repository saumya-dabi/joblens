"""Resume text extraction: PDF, DOCX (document order), TXT, magic-byte typing, size cap, scanned PDFs."""

from __future__ import annotations

import io
import zipfile

import pytest

from joblens.profile.extract import (
    EmptyDocument,
    FileTooLarge,
    UnsupportedScan,
    UnsupportedType,
    extract_text,
    sniff,
)

BODY = (
    "FICTIONAL test resume. Alex Example, Software Engineer at Example Corp from Jan 2019 to Present. "
    "Built Python services on AWS with PostgreSQL and Kubernetes; mentored three engineers."
)


def make_pdf(text: str) -> bytes:
    from fpdf import FPDF

    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.set_font("Helvetica", size=10)
    pdf.multi_cell(0, 5, text)
    return bytes(pdf.output())


def make_scanned_pdf() -> bytes:
    from fpdf import FPDF
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (300, 400), "white").save(buf, format="PNG")
    pdf = FPDF(format="A4")
    pdf.add_page()
    pdf.image(io.BytesIO(buf.getvalue()), x=10, y=10, w=150)
    return bytes(pdf.output())


def make_docx_with_table() -> bytes:
    import docx

    d = docx.Document()
    d.add_paragraph("Experience")
    t = d.add_table(rows=1, cols=3)
    for cell, v in zip(
        t.rows[0].cells, ["Jan 2019 – Present", "Software Engineer", "Example Corp"], strict=True
    ):
        cell.text = v
    d.add_paragraph("Education")
    d.add_paragraph(BODY)
    out = io.BytesIO()
    d.save(out)
    return out.getvalue()


def test_txt_utf8_and_latin1():
    assert extract_text(BODY.encode("utf-8")).kind == "txt"
    latin = ("Curriculum vitae: José Müller, Ingeniero. " + BODY).encode("latin-1")
    ex = extract_text(latin)
    assert "José Müller" in ex.text and ex.kind == "txt"
    assert extract_text(b"\xef\xbb\xbf" + BODY.encode()).text.startswith("FICTIONAL")  # BOM stripped


def test_pdf_text_layer():
    ex = extract_text(make_pdf(BODY))
    assert ex.kind == "pdf" and ex.pages == 1
    assert "PostgreSQL" in ex.text
    assert len(ex.sha256) == 64


def test_docx_tables_stay_in_document_order():
    ex = extract_text(make_docx_with_table())
    assert ex.kind == "docx"
    lines = [ln for ln in ex.text.splitlines() if ln.strip()]
    assert lines[0] == "Experience"
    assert lines[1] == "Jan 2019 – Present | Software Engineer | Example Corp"
    assert lines[2] == "Education"


def test_scanned_pdf_raises_clear_error():
    with pytest.raises(UnsupportedScan) as exc:
        extract_text(make_scanned_pdf())
    assert "DOCX" in str(exc.value) and "TXT" in str(exc.value)
    assert exc.value.status_code == 422


def test_size_cap():
    with pytest.raises(FileTooLarge) as exc:
        extract_text(b"a" * (5 * 1024 * 1024 + 1), max_bytes=5 * 1024 * 1024)
    assert exc.value.status_code == 413


@pytest.mark.parametrize(
    "data",
    [
        b"\x89PNG\r\n\x1a\n" + b"\x00" * 100,
        b"\xff\xd8\xff\xe0" + b"\x00" * 100,
        b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 100,  # legacy .doc
        b"{\\rtf1\\ansi hello}",
        b"\x00\x01\x02binary" * 50,
    ],
)
def test_magic_bytes_reject_other_types(data):
    with pytest.raises(UnsupportedType) as exc:
        sniff(data)
    assert exc.value.status_code == 415


def test_zip_that_is_not_docx_is_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(UnsupportedType):
        extract_text(buf.getvalue())


def test_type_comes_from_content_not_name():
    # A PDF is a PDF whatever it is called; plain text that merely starts like a PDF name is still text.
    assert sniff(make_pdf(BODY)) == "pdf"
    assert sniff(b"resume.pdf " + BODY.encode()) == "txt"


def test_empty_or_tiny_files():
    with pytest.raises(EmptyDocument):
        extract_text(b"")
    with pytest.raises(EmptyDocument):
        extract_text(b"hello")


def test_extraction_never_writes_files(tmp_path, monkeypatch):
    import builtins
    import tempfile

    def no_disk(*a, **k):
        raise AssertionError("extraction must not touch the filesystem")

    real_open = builtins.open

    def guarded_open(file, mode="r", *a, **k):
        if any(c in mode for c in "wax+"):
            raise AssertionError(f"write attempted: {file}")
        return real_open(file, mode, *a, **k)

    monkeypatch.setattr(tempfile, "NamedTemporaryFile", no_disk)
    monkeypatch.setattr(tempfile, "mkstemp", no_disk)
    pdf, docx_bytes = make_pdf(BODY), make_docx_with_table()
    monkeypatch.setattr(builtins, "open", guarded_open)
    extract_text(pdf)
    extract_text(docx_bytes)
    extract_text(BODY.encode())
