"""Upload validation, text extraction and chunking. Pure functions; no DB access."""
import io
import re
import zipfile

from app.ai.base import AIError, AIProvider
from app.config import get_settings

ALLOWED_EXTENSIONS = {"pdf", "docx", "pptx", "txt", "md", "png", "jpg", "jpeg", "webp"}
IMAGE_MIME = {"png": "image/png", "jpg": "image/jpeg", "jpeg": "image/jpeg", "webp": "image/webp"}
MIN_TEXT_CHARS = 50
_MAX_ZIP_UNCOMPRESSED = 200_000_000
_MAX_ZIP_ENTRIES = 5000


class ExtractionError(Exception):
    """Message is safe to show to the admin."""


def _ext(filename: str) -> str:
    return filename.rsplit(".", 1)[-1].lower() if "." in filename else ""


def _check_zip(data: bytes, required: str) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            infos = zf.infolist()
            if len(infos) > _MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > _MAX_ZIP_UNCOMPRESSED:
                raise ExtractionError("File is too large once unpacked.")
            if required not in zf.namelist():
                raise ExtractionError("File content does not match its extension.")
    except zipfile.BadZipFile:
        raise ExtractionError("File is corrupted or not a valid Office document.")


def detect_kind(filename: str, data: bytes) -> str:
    """Return pdf/docx/pptx/txt/image after checking extension AND file signature."""
    ext = _ext(filename)
    if ext not in ALLOWED_EXTENSIONS:
        raise ExtractionError("Unsupported file type. Allowed: PDF, DOCX, PPTX, TXT, MD, PNG, JPG, WEBP.")
    if not data:
        raise ExtractionError("File is empty.")
    if ext == "pdf":
        if not data.startswith(b"%PDF-"):
            raise ExtractionError("File content does not match its extension.")
        return "pdf"
    if ext == "docx":
        if not data.startswith(b"PK\x03\x04"):
            raise ExtractionError("File content does not match its extension.")
        _check_zip(data, "word/document.xml")
        return "docx"
    if ext == "pptx":
        if not data.startswith(b"PK\x03\x04"):
            raise ExtractionError("File content does not match its extension.")
        _check_zip(data, "ppt/presentation.xml")
        return "pptx"
    if ext in ("txt", "md"):
        if b"\x00" in data[:4096]:
            raise ExtractionError("File does not look like plain text.")
        return "txt"
    sigs = {
        "png": data.startswith(b"\x89PNG\r\n\x1a\n"),
        "jpg": data.startswith(b"\xff\xd8\xff"),
        "jpeg": data.startswith(b"\xff\xd8\xff"),
        "webp": data[:4] == b"RIFF" and data[8:12] == b"WEBP",
    }
    if not sigs[ext]:
        raise ExtractionError("File content does not match its extension.")
    return "image"


def image_mime(filename: str) -> str:
    return IMAGE_MIME[_ext(filename)]


def normalize_text(text: str) -> str:
    text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t\f\v]+", " ", text)
    text = re.sub(r" ?\n ?", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_pdf(data: bytes) -> str:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            try:
                ok = reader.decrypt("")
            except Exception:
                ok = 0
            if not ok:
                raise ExtractionError("PDF is password-protected.")
        if len(reader.pages) > get_settings().max_pdf_pages:
            raise ExtractionError(f"PDF has too many pages (max {get_settings().max_pdf_pages}).")
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    except ExtractionError:
        raise
    except (PyPdfError, ValueError, KeyError, OSError, RecursionError):
        raise ExtractionError("PDF could not be read (it may be corrupted).")


def _extract_docx(data: bytes) -> str:
    import docx

    try:
        d = docx.Document(io.BytesIO(data))
    except Exception:
        raise ExtractionError("DOCX could not be read (it may be corrupted).")
    parts = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            parts.append(" | ".join(c.text.strip() for c in row.cells))
    return "\n".join(parts)


def _extract_pptx(data: bytes) -> str:
    from pptx import Presentation

    try:
        prs = Presentation(io.BytesIO(data))
    except Exception:
        raise ExtractionError("PPTX could not be read (it may be corrupted).")
    slides: list[str] = []
    for i, slide in enumerate(prs.slides, start=1):
        lines = [f"Slide {i}"]
        for shape in slide.shapes:
            if shape.has_text_frame:
                lines.append(shape.text_frame.text)
            if getattr(shape, "has_table", False) and shape.has_table:
                for row in shape.table.rows:
                    lines.append(" | ".join(c.text.strip() for c in row.cells))
        if slide.has_notes_slide:
            lines.append(slide.notes_slide.notes_text_frame.text)
        slides.append("\n".join(lines))
    return "\n\n".join(slides)


def _extract_txt(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):  # only trust UTF-16 when a BOM says so
        try:
            return data.decode("utf-16")
        except UnicodeDecodeError:
            pass
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("latin-1")


def extract_text(kind: str, data: bytes, *, filename: str = "", provider: AIProvider | None = None) -> str:
    if kind == "pdf":
        raw = _extract_pdf(data)
    elif kind == "docx":
        raw = _extract_docx(data)
    elif kind == "pptx":
        raw = _extract_pptx(data)
    elif kind == "txt":
        raw = _extract_txt(data)
    elif kind == "image":
        if provider is None:
            raise ExtractionError("Image transcription is not available.")
        try:
            raw = provider.transcribe_image(data, image_mime(filename))
        except AIError as exc:
            raise ExtractionError(str(exc))
    else:
        raise ExtractionError("Unsupported file type.")
    text = normalize_text(raw)
    if len(text) > get_settings().max_extracted_chars:
        raise ExtractionError("Document has too much text (limit is 2 million characters).")
    if len(text) < MIN_TEXT_CHARS:
        hint = " Scanned PDFs are not supported yet; upload page images instead." if kind == "pdf" else ""
        raise ExtractionError("No readable text found in the file." + hint)
    return text


def _split_long(piece: str, size: int) -> list[str]:
    out = []
    while len(piece) > size:
        cut = piece.rfind(" ", 0, size)
        if cut < size * 0.5:
            cut = size
        out.append(piece[:cut].strip())
        piece = piece[cut:].lstrip()
    if piece:
        out.append(piece)
    return out


def chunk_text(text: str, size: int | None = None, overlap: int | None = None) -> list[str]:
    s = get_settings()
    size = size or s.chunk_size
    overlap = s.chunk_overlap if overlap is None else overlap
    pieces: list[str] = []
    for para in re.split(r"\n\s*\n", text):
        para = para.strip()
        if para:
            pieces.extend(_split_long(para, size))
    chunks: list[str] = []
    cur = ""
    for piece in pieces:
        if cur and len(cur) + 2 + len(piece) > size:
            chunks.append(cur)
            tail = cur[-overlap:] if overlap else ""
            if tail:
                sp = tail.find(" ")
                tail = tail[sp + 1 :] if 0 <= sp < len(tail) - 1 else tail
            cur = f"{tail}\n\n{piece}" if tail else piece
        else:
            cur = f"{cur}\n\n{piece}" if cur else piece
    if cur:
        chunks.append(cur)
    return chunks
