import pytest

from app.extraction import ExtractionError, chunk_text, detect_kind, extract_text, normalize_text
from tests import samples


def test_detect_kind_accepts_real_files():
    assert detect_kind("a.pdf", samples.make_pdf()) == "pdf"
    assert detect_kind("a.DOCX", samples.make_docx()) == "docx"
    assert detect_kind("a.pptx", samples.make_pptx()) == "pptx"
    assert detect_kind("a.txt", b"hello world") == "txt"
    assert detect_kind("a.md", b"# hi") == "txt"
    assert detect_kind("a.png", samples.make_png()) == "image"


@pytest.mark.parametrize(
    "name,data",
    [
        ("evil.exe", b"MZ..."),
        ("noext", b"hello"),
        ("a.pdf", b"not a pdf"),
        ("a.docx", b"not a zip"),
        ("a.docx", samples.make_pptx()),  # real zip, wrong content for the extension
        ("a.pptx", samples.make_docx()),
        ("a.png", b"\xff\xd8\xff fake jpeg bytes"),
        ("a.txt", b"binary\x00data"),
        ("a.pdf", b""),
    ],
)
def test_detect_kind_rejects_mismatches(name, data):
    with pytest.raises(ExtractionError):
        detect_kind(name, data)


def test_zip_bomb_rejected():
    with pytest.raises(ExtractionError, match="too large"):
        detect_kind("bomb.docx", samples.make_zip_bomb_docx())


def test_extract_each_format():
    assert "Calvin cycle" in extract_text("pdf", samples.make_pdf())
    d = extract_text("docx", samples.make_docx())
    assert "Chlorophyll" in d and "Stroma" in d  # paragraphs and table cells
    p = extract_text("pptx", samples.make_pptx())
    assert "Cell Biology" in p and "mitochondria" in p  # title, body and notes
    assert "hello" in extract_text("txt", ("hello " * 20).encode())


def test_extract_utf8_bom_and_latin1():
    assert "café" in extract_text("txt", ("﻿café is a place to drink coffee and read. " * 3).encode("utf-8"))
    assert "café" in extract_text("txt", ("café is a place to drink coffee and read. " * 3).encode("latin-1"))


def test_extract_too_little_text_has_helpful_error():
    with pytest.raises(ExtractionError, match="No readable text"):
        extract_text("txt", b"tiny")
    from reportlab.pdfgen import canvas
    import io

    buf = io.BytesIO()
    c = canvas.Canvas(buf)
    c.showPage()
    c.save()
    with pytest.raises(ExtractionError, match="Scanned PDFs"):
        extract_text("pdf", buf.getvalue())


def test_corrupt_pdf_is_clean_error():
    with pytest.raises(ExtractionError):
        extract_text("pdf", b"%PDF-1.4\ngarbage that is not a pdf")


def test_pdf_page_limit(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "max_pdf_pages", 2)
    with pytest.raises(ExtractionError, match="too many pages"):
        extract_text("pdf", samples.make_pdf(pages=3))


def test_image_uses_provider(fake_ai):
    assert "Transcribed" in extract_text("image", samples.make_png(), filename="x.png", provider=fake_ai)


def test_normalize_text():
    assert normalize_text("a \x00 b\r\n\r\n\r\n\r\nc\t\td ") == "a b\n\nc d"


def test_chunking_sizes_and_coverage():
    paras = [f"Paragraph {i}. " + "word " * 60 for i in range(40)]
    text = "\n\n".join(paras)
    chunks = chunk_text(text, size=500, overlap=80)
    assert len(chunks) > 5
    assert all(len(c) <= 500 + 80 + 2 for c in chunks)
    joined = "\n".join(chunks)
    assert all(f"Paragraph {i}." in joined for i in range(40))  # nothing lost


def test_chunking_handles_one_huge_paragraph_and_tiny_text():
    assert chunk_text("short text", size=500, overlap=50) == ["short text"]
    chunks = chunk_text("lorem " * 1000, size=300, overlap=0)
    assert len(chunks) >= 20 and all(len(c) <= 300 for c in chunks)
    assert chunk_text("", size=100, overlap=10) == []
