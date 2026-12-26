from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import Attempt, Batch, ProctorSnapshot, Exam, ExamAssignment, ExamStatus, Role, User
from app.services import attempts as svc

router = APIRouter(prefix="/api/admin/exams/{exam_id}", tags=["admin: assignments"], dependencies=[Depends(require_admin)])


class AssignIn(BaseModel):
    batch_ids: list[int] = Field(default_factory=list, max_length=100)
    emails: list[EmailStr] = Field(default_factory=list, max_length=1000)
    all_students: bool = False
    available_from: datetime | None = None
    available_until: datetime | None = None

    @field_validator("emails")
    @classmethod
    def _lower(cls, v):
        return [e.lower() for e in v]

    @model_validator(mode="after")
    def _check(self):
        if not (self.batch_ids or self.emails or self.all_students):
            raise ValueError("Choose at least one batch, email or 'all students'")
        f, u = svc.aware(self.available_from), svc.aware(self.available_until)
        if f and u and u <= f:
            raise ValueError("available_until must be after available_from")
        return self


class AssignOut(BaseModel):
    assigned: int
    already_assigned: int
    inactive_skipped: int
    unknown_emails: list[str]


class AssignmentRow(BaseModel):
    user_id: int
    full_name: str
    email: str
    batch_name: str | None
    available_from: datetime | None
    available_until: datetime | None
    attempt_status: str  # not_started | in_progress | submitted
    started_at: datetime | None
    submitted_at: datetime | None
    submit_reason: str | None
    violation_count: int
    snapshot_count: int = 0


def _exam(db: Session, exam_id: int) -> Exam:
    exam = db.get(Exam, exam_id)
    if exam is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exam not found")
    return exam


@router.post("/assign", response_model=AssignOut)
def assign(exam_id: int, data: AssignIn, db: Session = Depends(get_db)):
    exam = _exam(db, exam_id)
    if exam.status != ExamStatus.PUBLISHED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Publish the exam before assigning it to students.")
    if data.batch_ids:
        found = set(db.scalars(select(Batch.id).where(Batch.id.in_(data.batch_ids))))
        missing = [b for b in data.batch_ids if b not in found]
        if missing:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Batch(es) not found: {missing}")

    students: dict[int, User] = {}
    q = select(User).where(User.role == Role.STUDENT)
    if data.all_students:
        students.update({u.id: u for u in db.scalars(q)})
    else:
        if data.batch_ids:
            students.update({u.id: u for u in db.scalars(q.where(User.batch_id.in_(data.batch_ids)))})
    unknown: list[str] = []
    if data.emails:
        by_email = {u.email: u for u in db.scalars(q.where(User.email.in_(data.emails)))}
        unknown = [e for e in data.emails if e not in by_email]
        students.update({u.id: u for u in by_email.values()})

    inactive = [u for u in students.values() if not u.is_active]
    targets = [u for u in students.values() if u.is_active]
    existing = {a.user_id: a for a in db.scalars(select(ExamAssignment).where(ExamAssignment.exam_id == exam.id))}
    started = set(db.scalars(select(Attempt.user_id).where(Attempt.exam_id == exam.id)))
    new = already = 0
    for u in targets:
        a = existing.get(u.id)
        if a is None:
            db.add(ExamAssignment(exam_id=exam.id, user_id=u.id, available_from=data.available_from, available_until=data.available_until))
            new += 1
        else:
            already += 1
            if u.id not in started:  # let the admin fix a window until the student has begun
                a.available_from, a.available_until = data.available_from, data.available_until
    db.commit()
    return AssignOut(assigned=new, already_assigned=already, inactive_skipped=len(inactive), unknown_emails=unknown)


@router.get("/assignments", response_model=list[AssignmentRow])
def list_assignments(exam_id: int, db: Session = Depends(get_db)):
    exam = _exam(db, exam_id)
    svc.expire_overdue(db)
    attempts = {a.user_id: a for a in db.scalars(select(Attempt).where(Attempt.exam_id == exam.id))}
    snap_counts = dict(
        db.execute(
            select(ProctorSnapshot.attempt_id, func.count()).where(ProctorSnapshot.attempt_id.in_([a.id for a in attempts.values()])).group_by(ProctorSnapshot.attempt_id)
        ).all()
    ) if attempts else {}
    rows = db.execute(
        select(ExamAssignment, User).join(User, User.id == ExamAssignment.user_id).where(ExamAssignment.exam_id == exam.id).order_by(User.full_name)
    ).all()
    out = []
    for asg, user in rows:
        a = attempts.get(user.id)
        out.append(
            AssignmentRow(
                user_id=user.id,
                full_name=user.full_name,
                email=user.email,
                batch_name=user.batch.name if user.batch else None,
                available_from=asg.available_from,
                available_until=asg.available_until,
                attempt_status=a.status if a else "not_started",
                started_at=a.started_at if a else None,
                submitted_at=a.submitted_at if a else None,
                submit_reason=a.submit_reason if a else None,
                violation_count=a.violation_count if a else 0,
                snapshot_count=snap_counts.get(a.id, 0) if a else 0,
            )
        )
    return out


@router.delete("/assignments/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def unassign(exam_id: int, user_id: int, db: Session = Depends(get_db)):
    _exam(db, exam_id)
    asg = db.scalar(select(ExamAssignment).where(ExamAssignment.exam_id == exam_id, ExamAssignment.user_id == user_id))
    if asg is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Assignment not found")
    if db.scalar(select(Attempt.id).where(Attempt.exam_id == exam_id, Attempt.user_id == user_id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "This student has already started the exam; it cannot be unassigned.")
    db.delete(asg)
    db.commit()
