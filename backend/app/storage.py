import os
import uuid
from pathlib import Path

from app.config import get_settings


def _root() -> Path:
    root = Path(get_settings().upload_dir)
    root.mkdir(parents=True, exist_ok=True)
    return root.resolve()


def save_bytes(data: bytes, ext: str) -> str:
    """Store under a random name (never the user's filename). Returns a path relative to the upload dir."""
    name = f"{uuid.uuid4().hex}.{ext}"
    rel = f"{name[:2]}/{name}"
    path = _root() / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return rel


def _resolve(rel: str) -> Path:
    path = (_root() / rel).resolve()
    if _root() not in path.parents:
        raise ValueError("Invalid storage path")
    return path


def read_bytes(rel: str) -> bytes:
    return _resolve(rel).read_bytes()


def delete(rel: str | None) -> None:
    if not rel:
        return
    try:
        os.remove(_resolve(rel))
    except (FileNotFoundError, ValueError):
        pass
