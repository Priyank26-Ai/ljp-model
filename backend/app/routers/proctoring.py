"""Admin-only review of proctoring data. Students have no access to any of this."""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import storage
from app.database import get_db
from app.deps import require_admin
from app.models import Attempt, Exam, ProctorSnapshot, User
from app.services import proctoring as svc

router = APIRouter(prefix="/api/admin", tags=["admin: proctoring"], dependencies=[Depends(require_admin)])


class EventOut(BaseModel):
    id: int
    type: str
    detail: str | None
    counted: bool
    occurred_at: datetime


class SnapshotMeta(BaseModel):
    id: int
    taken_at: datetime
    faces: int | None
    size_bytes: int


class ProctoringReport(BaseModel):
    student_name: str
    student_email: str
    proctoring_mode: str
    max_violations: int
    violation_count: int
    attempt_status: str
    submit_reason: str | None
    consent_at: datetime | None
    events: list[EventOut]
    snapshots: list[SnapshotMeta]


def _attempt(db: Session, exam_id: int, user_id: int) -> tuple[Exam, Attempt, User]:
    row = db.execute(
        select(Attempt, Exam, User)
        .join(Exam, Exam.id == Attempt.exam_id)
        .join(User, User.id == Attempt.user_id)
        .options(selectinload(Attempt.events), selectinload(Attempt.snapshots))
        .where(Attempt.exam_id == exam_id, Attempt.user_id == user_id)
        .execution_options(populate_existing=True)
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Attempt not found")
    return row[1], row[0], row[2]


@router.get("/exams/{exam_id}/attempts/{user_id}/proctoring", response_model=ProctoringReport)
def report(exam_id: int, user_id: int, db: Session = Depends(get_db)):
    exam, attempt, user = _attempt(db, exam_id, user_id)
    return ProctoringReport(
        student_name=user.full_name,
        student_email=user.email,
        proctoring_mode=exam.proctoring_mode,
        max_violations=exam.max_violations,
        violation_count=attempt.violation_count,
        attempt_status=attempt.status,
        submit_reason=attempt.submit_reason,
        consent_at=attempt.proctoring_consent_at,
        events=[EventOut(id=e.id, type=e.type, detail=e.detail, counted=e.counted, occurred_at=e.occurred_at) for e in attempt.events],
        snapshots=[SnapshotMeta(id=s.id, taken_at=s.taken_at, faces=s.faces, size_bytes=s.size_bytes) for s in attempt.snapshots],
    )


@router.get("/proctoring/snapshots/{snapshot_id}/image")
def snapshot_image(snapshot_id: int, db: Session = Depends(get_db)):
    snap = db.get(ProctorSnapshot, snapshot_id)
    if snap is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Snapshot not found")
    try:
        data = storage.read_bytes(snap.storage_path)
    except (FileNotFoundError, ValueError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Snapshot file is missing")
    return Response(
        content=data,
        media_type="image/jpeg",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.delete("/exams/{exam_id}/attempts/{user_id}/snapshots", status_code=status.HTTP_204_NO_CONTENT)
def delete_snapshots(exam_id: int, user_id: int, db: Session = Depends(get_db)):
    """Let an admin erase a student's webcam images (e.g. after the review is finished)."""
    _, attempt, _ = _attempt(db, exam_id, user_id)
    svc.delete_snapshots(db, list(attempt.snapshots))
