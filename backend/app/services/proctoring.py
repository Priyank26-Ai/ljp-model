"""Proctoring: violation events (with auto-submit at the limit), webcam snapshots, retention."""
import io
import logging
from datetime import timedelta

from fastapi import HTTPException, status
from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import storage
from app.config import get_settings
from app.models import Attempt, Exam, ProctorSnapshot, ViolationEvent, ViolationType
from app.services import attempts as svc

log = logging.getLogger(__name__)


def record_violation(db: Session, exam: Exam, attempt: Attempt, vtype: str, detail: str | None) -> tuple[bool, bool]:
    """Log an event. Returns (counted, auto_submitted). The server, not the browser, decides what counts."""
    s = get_settings()
    if exam.proctoring_mode == "off":
        raise HTTPException(status.HTTP_409_CONFLICT, "This exam is not proctored.")
    if vtype not in ViolationType.ALL:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown violation type")
    if vtype in ViolationType.CAMERA and exam.proctoring_mode != "strict":
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Camera events are only valid for strict exams")

    total = db.scalar(select(func.count()).select_from(ViolationEvent).where(ViolationEvent.attempt_id == attempt.id)) or 0
    if total >= s.max_events_per_attempt:
        return False, False  # protects the database from a misbehaving client

    counted = vtype in ViolationType.COUNTED
    if counted:
        # A tab switch usually fires several browser events at once; count the burst a single time.
        since = svc.now() - timedelta(seconds=s.violation_dedupe_seconds)
        recent = db.scalar(
            select(func.count()).select_from(ViolationEvent).where(
                ViolationEvent.attempt_id == attempt.id, ViolationEvent.counted.is_(True), ViolationEvent.occurred_at >= since
            )
        )
        if recent:
            counted = False
    db.add(ViolationEvent(attempt_id=attempt.id, type=vtype, detail=(detail or None), counted=counted, occurred_at=svc.now()))
    auto = False
    if counted:
        attempt.violation_count += 1
        if exam.max_violations > 0 and attempt.violation_count >= exam.max_violations:
            svc.finalize(db, attempt, "violations")  # commits
            auto = True
    if not auto:
        db.commit()
    return counted, auto


def validate_jpeg(data: bytes) -> None:
    s = get_settings()
    if len(data) > s.snapshot_max_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Snapshot is too large")
    if not data.startswith(b"\xff\xd8\xff"):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Snapshot must be a JPEG image")
    try:
        img = Image.open(io.BytesIO(data))
        img.verify()
        w, h = Image.open(io.BytesIO(data)).size
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Snapshot is not a valid image")
    if img.format != "JPEG" or max(w, h) > s.snapshot_max_dimension:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Snapshot must be a JPEG no larger than 1920 pixels")


def save_snapshot(db: Session, exam: Exam, attempt: Attempt, data: bytes, faces: int | None) -> None:
    s = get_settings()
    if exam.proctoring_mode != "strict":
        raise HTTPException(status.HTTP_409_CONFLICT, "This exam does not use webcam monitoring.")
    if attempt.proctoring_consent_at is None:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Camera consent was not given.")
    validate_jpeg(data)
    count, last = db.execute(
        select(func.count(), func.max(ProctorSnapshot.taken_at)).where(ProctorSnapshot.attempt_id == attempt.id)
    ).one()
    if count >= s.max_snapshots_per_attempt:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Snapshot limit reached")
    if last is not None and (svc.now() - svc.aware(last)).total_seconds() < s.snapshot_min_interval_seconds:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Snapshots are being sent too quickly")
    rel = storage.save_bytes(data, "jpg")
    db.add(
        ProctorSnapshot(
            attempt_id=attempt.id,
            storage_path=rel,
            size_bytes=len(data),
            faces=faces if faces is None or 0 <= faces <= 20 else None,
            taken_at=svc.now(),
        )
    )
    db.commit()


def delete_snapshots(db: Session, snapshots: list[ProctorSnapshot]) -> int:
    paths = [s.storage_path for s in snapshots]
    for s in snapshots:
        db.delete(s)
    db.commit()
    for p in paths:
        storage.delete(p)
    return len(paths)


def purge_old_snapshots(db: Session) -> int:
    """Privacy: webcam images are kept only for SNAPSHOT_RETENTION_DAYS."""
    days = get_settings().snapshot_retention_days
    if days <= 0:
        return 0
    cutoff = svc.now() - timedelta(days=days)
    old = list(db.scalars(select(ProctorSnapshot).where(ProctorSnapshot.taken_at < cutoff)))
    return delete_snapshots(db, old) if old else 0
