import logging

from sqlalchemy import delete
from sqlalchemy.orm import Session

from app import storage
from app.ai import get_ai_provider
from app.database import SessionLocal
from app.extraction import ExtractionError, chunk_text, detect_kind, extract_text, normalize_text
from app.models import Material, MaterialChunk, MaterialStatus

log = logging.getLogger(__name__)


def create_from_file(db: Session, *, filename: str, data: bytes, title: str | None, user_id: int) -> Material:
    kind = detect_kind(filename, data)  # raises ExtractionError
    ext = filename.rsplit(".", 1)[-1].lower()
    rel = storage.save_bytes(data, ext)
    stem = filename.rsplit(".", 1)[0] if "." in filename else filename
    m = Material(
        title=(title or stem).strip()[:200] or "Untitled",
        source_type="file",
        original_filename=filename[:255],
        kind=kind,
        size_bytes=len(data),
        storage_path=rel,
        status=MaterialStatus.PENDING,
        created_by=user_id,
    )
    db.add(m)
    db.commit()
    return m


def create_from_text(db: Session, *, title: str, text: str, user_id: int) -> Material:
    text = normalize_text(text)
    m = Material(
        title=title.strip()[:200],
        source_type="text",
        kind="txt",
        size_bytes=len(text.encode()),
        status=MaterialStatus.PENDING,
        text=text,
        created_by=user_id,
    )
    db.add(m)
    db.commit()
    return m


def _fail(db: Session, m: Material, message: str) -> None:
    m.status = MaterialStatus.FAILED
    m.error = message
    db.commit()


def process_material(material_id: int) -> None:
    """Extract text, chunk it, and mark the material ready (or failed with a readable reason)."""
    with SessionLocal() as db:
        m = db.get(Material, material_id)
        if m is None:
            return
        m.status = MaterialStatus.PROCESSING
        m.error = None
        db.commit()
        try:
            if m.source_type == "file":
                data = storage.read_bytes(m.storage_path or "")
                text = extract_text(m.kind or "", data, filename=m.original_filename or "", provider=get_ai_provider())
            else:
                text = normalize_text(m.text or "")
                if len(text) < 50:
                    raise ExtractionError("Text is too short (minimum 50 characters).")
            chunks = chunk_text(text)
            db.execute(delete(MaterialChunk).where(MaterialChunk.material_id == m.id))
            db.add_all(MaterialChunk(material_id=m.id, idx=i, text=c) for i, c in enumerate(chunks))
            m.text = text
            m.char_count = len(text)
            m.chunk_count = len(chunks)
            m.status = MaterialStatus.READY
            db.commit()
        except ExtractionError as exc:
            db.rollback()
            _fail(db, m, str(exc))
        except FileNotFoundError:
            db.rollback()
            _fail(db, m, "Stored file is missing. Please upload it again.")
        except Exception:
            log.exception("Unexpected error processing material %s", material_id)
            db.rollback()
            _fail(db, m, "Unexpected error while reading the file.")


def delete_material(db: Session, m: Material) -> None:
    path = m.storage_path
    db.delete(m)
    db.commit()
    storage.delete(path)
