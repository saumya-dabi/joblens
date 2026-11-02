"""Text extraction from an uploaded resume, entirely in memory (DR-008: the raw file is never written to disk).

Supported: PDF (pypdf), DOCX (python-docx, body in document order so Word tables stay in place, plus text boxes
and the page header), and plain text (UTF-8, UTF-16 with BOM, else Latin-1). The type comes from magic bytes, not
the file name or the client's Content-Type. An image-only PDF raises UnsupportedScan (no OCR, by design).
"""

from __future__ import annotations

import contextlib
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from typing import Literal

MAX_PDF_PAGES = 15
MAX_TEXT_CHARS = 200_000
MAX_DOCX_UNCOMPRESSED = 40 * 1024 * 1024  # zip-bomb guard
# Parser-bomb guards (SECURITY.md S8-05/S8-06). A real resume's word/document.xml is 20-500 KB and has a few hundred
# body blocks; a 130 KB DOCX with a 33 MB document.xml of empty paragraphs took 41 s and 700 MB to read.
MAX_DOCX_XML = 4 * 1024 * 1024  # uncompressed word/document.xml (and each header part)
MAX_DOCX_BLOCKS = 5000  # body paragraphs + tables read
# pypdf limits, far below its 75 MB defaults: a resume page's content stream is a few hundred KB.
PDF_LIMITS = {
    "zlib_maximum_output_length": 8_000_000,
    "maximum_declared_stream_length": 8_000_000,
    "lzw_maximum_output_length": 8_000_000,
    "run_length_maximum_output_length": 8_000_000,
    "array_based_stream_maximum_output_length": 8_000_000,
    "stream_decoding_work_maximum_length": 40_000_000,
    "stream_parsing_work_maximum_count": 400_000,
}
MIN_TEXT_CHARS = 120  # fewer non-space characters than this is not a usable resume


class ExtractionError(ValueError):
    """Base for a file we can't read. status_code is the HTTP status the API returns."""

    status_code = 422


class FileTooLarge(ExtractionError):
    status_code = 413


class UnsupportedType(ExtractionError):
    status_code = 415


class UnsupportedScan(ExtractionError):
    """An image-only (scanned) PDF: there is no text layer to parse."""

    status_code = 422


class EmptyDocument(ExtractionError):
    status_code = 422


SCAN_MESSAGE = (
    "This PDF looks like a scan (it contains images but no selectable text), and JobLens doesn't run OCR. "
    "Please upload the original DOCX, a text-based PDF exported from your editor, or a TXT file."
)


@dataclass(frozen=True)
class Extracted:
    text: str
    kind: Literal["pdf", "docx", "txt"]
    sha256: str
    pages: int | None = None


def sniff(data: bytes) -> Literal["pdf", "docx", "txt"]:
    """Decide the type from magic bytes. Raises UnsupportedType for anything else."""
    head = data[:1024]
    if b"%PDF-" in head:
        return "pdf"
    if data.startswith(b"PK\x03\x04"):
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                if "word/document.xml" in z.namelist():
                    return "docx"
        except zipfile.BadZipFile:
            pass
        raise UnsupportedType("This ZIP file isn't a Word document. Upload a PDF, DOCX or TXT resume.")
    if data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        raise UnsupportedType("Legacy .doc files aren't supported. Save it as DOCX or PDF and upload again.")
    if data.startswith(b"{\\rtf"):
        raise UnsupportedType("RTF isn't supported. Save it as DOCX, PDF or TXT and upload again.")
    if (
        data.startswith((b"\x89PNG", b"\xff\xd8\xff", b"GIF8", b"II*\x00", b"MM\x00*"))
        or data[8:12] == b"WEBP"
    ):
        raise UnsupportedType("That's an image. JobLens doesn't run OCR; upload a PDF, DOCX or TXT resume.")
    if _decode_text(data) is not None:
        return "txt"
    raise UnsupportedType("Unsupported file type. Upload a PDF, DOCX or TXT resume.")


def _decode_text(data: bytes) -> str | None:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            return None
    if b"\x00" in data[:8192]:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        pass
    text = data.decode("latin-1")
    sample = text[:8192]
    printable = sum(ch.isprintable() or ch in "\n\r\t" for ch in sample)
    return text if sample and printable / len(sample) >= 0.97 else None


def _pdf_text(data: bytes) -> tuple[str, int]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        from pypdf import apply_configuration

        limits = apply_configuration(**PDF_LIMITS)
    except ImportError:  # pragma: no cover - pypdf < 6.2 has only its built-in 75 MB limits
        limits = contextlib.nullcontext()
    try:
        with limits:
            reader = PdfReader(io.BytesIO(data))
            if reader.is_encrypted and not reader.decrypt(""):
                raise ExtractionError("This PDF is password-protected. Remove the password and upload again.")
            pages = reader.pages[:MAX_PDF_PAGES]
            texts = [(p.extract_text() or "") for p in pages]
    except ExtractionError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, AttributeError, RecursionError, MemoryError) as exc:
        # PyPdfError covers PdfReadError and LimitReachedError (a decompression bomb), which used to escape as a 500.
        raise ExtractionError(
            "We couldn't read this PDF. Try exporting it again, or upload DOCX or TXT."
        ) from exc
    text = "\n".join(texts)
    if _visible_chars(text) < MIN_TEXT_CHARS:
        if any(_page_has_image(p) for p in pages):
            raise UnsupportedScan(SCAN_MESSAGE)
        raise EmptyDocument("This PDF has no readable text. Upload a DOCX or TXT version.")
    return text, len(reader.pages)


def _page_has_image(page) -> bool:
    try:
        resources = page.get("/Resources") or {}
        xobjects = resources.get_object().get("/XObject") if resources else None
        if not xobjects:
            return False
        for ref in xobjects.get_object().values():
            obj = ref.get_object()
            if obj.get("/Subtype") == "/Image":
                return True
            if obj.get("/Subtype") == "/Form" and _page_has_image(obj):
                return True
    except Exception:  # malformed resources: treat as "no image"
        return False
    return False


def _docx_text(data: bytes) -> str:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        infos = z.infolist()
        if sum(i.file_size for i in infos) > MAX_DOCX_UNCOMPRESSED:
            raise ExtractionError("This DOCX is too large once unpacked. Upload a PDF or TXT version.")
        if any(i.file_size > MAX_DOCX_XML for i in infos if i.filename.lower().endswith(".xml")):
            raise ExtractionError("This DOCX has more text than a resume can. Upload a PDF or TXT version.")
    try:
        d = docx.Document(io.BytesIO(data))
    except Exception as exc:  # python-docx raises a variety of errors on damaged files
        raise ExtractionError(
            "We couldn't read this DOCX. Try saving it again, or upload PDF or TXT."
        ) from exc

    parts: list[str] = []
    try:  # name and contact lines often live in the page header
        for p in d.sections[0].header.paragraphs:
            if p.text.strip():
                parts.append(p.text)
    except (IndexError, AttributeError):
        pass

    def table_rows(tbl: Table) -> None:
        for row in tbl.rows:
            cells: list[str] = []
            for c in row.cells:
                t = c.text.strip()
                if t and (not cells or cells[-1] != t):  # merged cells repeat
                    cells.append(t)
            if cells:
                parts.append(" | ".join(cells))

    size = 0
    for n, el in enumerate(d.element.body.iterchildren()):  # document order: tables stay where they are
        if n >= MAX_DOCX_BLOCKS or size > MAX_TEXT_CHARS:  # the text is cut to MAX_TEXT_CHARS anyway
            break
        before = len(parts)
        tag = el.tag.rsplit("}", 1)[-1]
        if tag == "p":
            parts.append(Paragraph(el, d).text)
            parts.extend(_textbox_paragraphs(el))
        elif tag == "tbl":
            table_rows(Table(el, d))
        size += sum(len(p) + 1 for p in parts[before:])
    return "\n".join(parts)


_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


def _textbox_paragraphs(el) -> list[str]:
    """Text boxes (common in designed templates) aren't part of Paragraph.text. Word stores each box twice
    (mc:Choice and mc:Fallback); read only the Choice copy."""
    out: list[str] = []
    for box in el.iter(f"{_W}txbxContent"):
        anc = box.getparent()
        while anc is not None and anc.tag != _FALLBACK:
            anc = anc.getparent()
        if anc is not None:
            continue
        for p in box.iter(f"{_W}p"):
            t = "".join(t.text or "" for t in p.iter(f"{_W}t"))
            if t.strip():
                out.append(t)
    return out


def _visible_chars(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def extract_text(data: bytes, max_bytes: int | None = None) -> Extracted:
    """Bytes in, text out. Never touches the filesystem."""
    if max_bytes is not None and len(data) > max_bytes:
        raise FileTooLarge(
            f"This file is over {max_bytes // (1024 * 1024)} MB. Upload a PDF, DOCX or TXT under {max_bytes // (1024 * 1024)} MB."
        )
    if not data:
        raise EmptyDocument("This file is empty. Upload a PDF, DOCX or TXT resume with text in it.")
    kind = sniff(data)
    pages = None
    if kind == "pdf":
        text, pages = _pdf_text(data)
    elif kind == "docx":
        text = _docx_text(data)
    else:
        text = _decode_text(data) or ""
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")[:MAX_TEXT_CHARS]
    if _visible_chars(text) < MIN_TEXT_CHARS:
        raise EmptyDocument(
            "We found almost no text in this file. Check it is your resume, or upload a DOCX or TXT version."
        )
    return Extracted(text=text, kind=kind, sha256=hashlib.sha256(data).hexdigest(), pages=pages)
