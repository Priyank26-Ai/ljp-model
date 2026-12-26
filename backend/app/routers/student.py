from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.database import get_db
from app.deps import require_student
from app.models import Attempt, AttemptStatus, Exam, ExamAssignment, ExamStatus, User
from app.config import get_settings
from app.services import attempts as svc
from app.services import proctoring
from app.student_schemas import (
    AttemptView,
    SaveAnswersIn,
    SaveAnswersOut,
    SnapshotOut,
    StartIn,
    StudentExamItem,
    SubmitOut,
    ViolationIn,
    ViolationOut,
)

router = APIRouter(prefix="/api/student", tags=["student"])


def _assigned(db: Session, exam_id: int, user: User) -> tuple[Exam, ExamAssignment]:
    """Assigned + published exam, or 404 (never reveal whether an unassigned exam exists)."""
    row = db.execute(
        select(Exam, ExamAssignment)
        .join(ExamAssignment, ExamAssignment.exam_id == Exam.id)
        .options(selectinload(Exam.questions))
        .where(Exam.id == exam_id, ExamAssignment.user_id == user.id, Exam.status == ExamStatus.PUBLISHED)
        .execution_options(populate_existing=True)
    ).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exam not found")
    return row[0], row[1]


@router.get("/exams", response_model=list[StudentExamItem])
def my_exams(user: User = Depends(require_student), db: Session = Depends(get_db)):
    rows = db.execute(
        select(Exam, ExamAssignment)
        .join(ExamAssignment, ExamAssignment.exam_id == Exam.id)
        .options(selectinload(Exam.questions))
        .where(ExamAssignment.user_id == user.id, Exam.status == ExamStatus.PUBLISHED)
        .order_by(Exam.id.desc())
    ).all()
    attempts = {a.exam_id: a for a in db.scalars(select(Attempt).where(Attempt.user_id == user.id))}
    at = svc.now()
    out = []
    for exam, asg in rows:
        attempt = attempts.get(exam.id)
        remaining = None
        if attempt is not None:
            svc.expire_if_overdue(db, attempt)
            if attempt.status == AttemptStatus.SUBMITTED:
                state = "submitted"
            else:
                state, remaining = "in_progress", svc.seconds_left(attempt, at)
        else:
            w = svc.window_state(asg, at)
            state = {"upcoming": "upcoming", "closed": "missed", "open": "available"}[w]
        out.append(
            StudentExamItem(
                id=exam.id,
                kind=exam.kind,
                title=exam.title,
                description=exam.description,
                duration_minutes=exam.duration_minutes,
                question_count=len(exam.questions),
                total_marks=sum(q.marks for q in exam.questions),
                proctoring_mode=exam.proctoring_mode,
                max_violations=exam.max_violations,
                state=state,
                available_from=asg.available_from,
                available_until=asg.available_until,
                seconds_remaining=remaining,
            )
        )
    return out


@router.post("/exams/{exam_id}/start", response_model=AttemptView)
def start(exam_id: int, data: StartIn | None = None, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, asg = _assigned(db, exam_id, user)
    if exam.kind == "viva":
        raise HTTPException(status.HTTP_409_CONFLICT, "This is an AI viva. Open it from your exam list.")
    attempt = svc.start_attempt(db, exam, user.id, asg, camera_consent=bool(data and data.camera_consent))
    return svc.build_view(exam, attempt)


@router.get("/exams/{exam_id}/attempt", response_model=AttemptView)
def current_attempt(exam_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _assigned(db, exam_id, user)
    if exam.kind == "viva":
        raise HTTPException(status.HTTP_409_CONFLICT, "This is an AI viva. Open it from your exam list.")
    attempt = svc.get_attempt(db, exam.id, user.id)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this exam")
    svc.expire_if_overdue(db, attempt)
    return svc.build_view(exam, attempt)


@router.put("/exams/{exam_id}/attempt/answers", response_model=SaveAnswersOut)
def save_answers(exam_id: int, data: SaveAnswersIn, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _assigned(db, exam_id, user)
    if exam.kind == "viva":
        raise HTTPException(status.HTTP_409_CONFLICT, "This is an AI viva. Open it from your exam list.")
    attempt = svc.get_attempt(db, exam.id, user.id, lock=True)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this exam")
    if attempt.status == AttemptStatus.SUBMITTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "This exam has already been submitted.")
    from datetime import timedelta

    if svc.now() > svc.aware(attempt.deadline_at) + timedelta(seconds=svc.GRACE_SECONDS):
        svc.finalize(db, attempt, "timeout")
        raise HTTPException(status.HTTP_409_CONFLICT, "Time is up. Your exam was submitted automatically.")
    saved = svc.save_answers(db, exam, attempt, data.answers)
    at = svc.now()
    return SaveAnswersOut(saved=saved, status=attempt.status, seconds_remaining=svc.seconds_left(attempt, at), server_time=at)


@router.post("/exams/{exam_id}/attempt/submit", response_model=SubmitOut)
def submit(exam_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _assigned(db, exam_id, user)
    attempt = svc.get_attempt(db, exam.id, user.id, lock=True)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this exam")
    if attempt.status == AttemptStatus.IN_PROGRESS:
        late = svc.now() > svc.aware(attempt.deadline_at)
        svc.finalize(db, attempt, "timeout" if late else "student")
    return SubmitOut(status=attempt.status)  # idempotent; never returns marks


def _active_attempt(db: Session, exam: Exam, user: User) -> Attempt:
    """The student's in-progress attempt (locked), auto-submitting it first if the time is up."""
    from datetime import timedelta

    attempt = svc.get_attempt(db, exam.id, user.id, lock=True)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this exam")
    if attempt.status == AttemptStatus.SUBMITTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "This exam has already been submitted.")
    if svc.now() > svc.aware(attempt.deadline_at) + timedelta(seconds=svc.GRACE_SECONDS):
        svc.finalize(db, attempt, "timeout")
        raise HTTPException(status.HTTP_409_CONFLICT, "Time is up. Your exam was submitted automatically.")
    return attempt


@router.post("/exams/{exam_id}/attempt/violations", response_model=ViolationOut)
def report_violation(exam_id: int, data: ViolationIn, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _assigned(db, exam_id, user)
    attempt = _active_attempt(db, exam, user)
    counted, auto = proctoring.record_violation(db, exam, attempt, data.type, data.detail)
    return ViolationOut(counted=counted, violation_count=attempt.violation_count, max_violations=exam.max_violations, status=attempt.status)


@router.post("/exams/{exam_id}/attempt/snapshots", response_model=SnapshotOut, status_code=status.HTTP_201_CREATED)
def upload_snapshot(
    exam_id: int,
    image: UploadFile = File(...),
    faces: int | None = Form(default=None),
    user: User = Depends(require_student),
    db: Session = Depends(get_db),
):
    exam, _ = _assigned(db, exam_id, user)
    limit = get_settings().snapshot_max_bytes
    data = image.file.read(limit + 1)  # sync endpoint: DB work stays off the event loop
    attempt = _active_attempt(db, exam, user)
    proctoring.save_snapshot(db, exam, attempt, data, faces)
    return SnapshotOut(stored=True)
