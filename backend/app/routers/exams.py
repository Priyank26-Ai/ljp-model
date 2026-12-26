from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app import jobs
from app.ai.base import AIError
from app.database import get_db
from app.deps import require_admin
from app.exam_schemas import (
    ExamCreate,
    ExamListItem,
    ExamOut,
    ExamUpdate,
    QuestionIn,
    QuestionOut,
    QuestionPatch,
    RegenerateIn,
)
from app.models import Attempt, Exam, ExamStatus, GenStatus, Material, MaterialStatus, Question, User, utcnow
from app.questions import QuestionInvalid, normalize_fields
from app.services.generation import GenerationError, regenerate_single

router = APIRouter(prefix="/api/admin/exams", tags=["admin: exams"])

STALE_AFTER = timedelta(minutes=30)


def _get(db: Session, exam_id: int) -> Exam:
    exam = db.scalar(select(Exam).options(selectinload(Exam.questions)).where(Exam.id == exam_id).execution_options(populate_existing=True))
    if exam is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exam not found")
    return exam


def _out(exam: Exam) -> ExamOut:
    return ExamOut(
        id=exam.id,
        kind=exam.kind,
        title=exam.title,
        description=exam.description,
        status=exam.status,
        duration_minutes=exam.duration_minutes,
        negative_marking=exam.negative_marking,
        proctoring_mode=exam.proctoring_mode,
        max_violations=exam.max_violations,
        config=exam.config,
        generation_status=exam.generation_status,
        generation_error=exam.generation_error,
        generation_warning=exam.generation_warning,
        total_marks=sum(q.marks for q in exam.questions),
        created_at=exam.created_at,
        published_at=exam.published_at,
        questions=[QuestionOut.model_validate(q) for q in exam.questions],
    )


def _generation_active(exam: Exam) -> bool:
    if exam.generation_status not in (GenStatus.QUEUED, GenStatus.RUNNING):
        return False
    ts = exam.updated_at
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return utcnow() - ts < STALE_AFTER  # a job stuck for 30+ minutes is treated as dead


def _require_editable(exam: Exam) -> None:
    if exam.status != ExamStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "Published exams cannot be edited. Unpublish it first.")
    if _generation_active(exam):
        raise HTTPException(status.HTTP_409_CONFLICT, "Questions are still being generated. Please wait.")


def _queue_generation(db: Session, exam: Exam, mode: str) -> None:
    exam.generation_status = GenStatus.QUEUED
    exam.generation_error = None
    exam.generation_warning = None
    db.commit()
    try:
        jobs.enqueue("generate_exam", exam.id, mode)
    except jobs.JobQueueError as exc:
        exam.generation_status = GenStatus.FAILED
        exam.generation_error = str(exc)
        db.commit()


def _resequence(exam: Exam) -> None:
    for i, q in enumerate(sorted(exam.questions, key=lambda q: (q.position, q.id)), start=1):
        q.position = i


@router.post("", response_model=ExamOut, status_code=status.HTTP_201_CREATED)
def create_exam(data: ExamCreate, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    ids = data.config.material_ids
    mats = {m.id: m for m in db.scalars(select(Material).where(Material.id.in_(ids)))}
    missing = [i for i in ids if i not in mats]
    if missing:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Material(s) not found: {missing}")
    not_ready = [m.title for m in mats.values() if m.status != MaterialStatus.READY]
    if not_ready:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "These materials are not ready yet: " + ", ".join(not_ready))
    exam = Exam(
        kind=data.kind,
        title=data.title,
        description=data.description,
        duration_minutes=data.duration_minutes,
        negative_marking=data.negative_marking,
        proctoring_mode=data.proctoring_mode,
        max_violations=data.max_violations,
        config=data.config.model_dump(),
        created_by=admin.id,
    )
    db.add(exam)
    db.commit()
    _queue_generation(db, exam, "all")
    return _out(_get(db, exam.id))


@router.get("", response_model=list[ExamListItem])
def list_exams(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    agg = {
        eid: (n, marks or 0.0)
        for eid, n, marks in db.execute(select(Question.exam_id, func.count(), func.sum(Question.marks)).group_by(Question.exam_id)).all()
    }
    exams = db.scalars(select(Exam).order_by(Exam.id.desc())).all()
    return [
        ExamListItem(
            id=e.id,
            kind=e.kind,
            title=e.title,
            status=e.status,
            generation_status=e.generation_status,
            question_count=agg.get(e.id, (0, 0.0))[0],
            total_marks=agg.get(e.id, (0, 0.0))[1],
            duration_minutes=e.duration_minutes,
            created_at=e.created_at,
        )
        for e in exams
    ]


@router.get("/{exam_id}", response_model=ExamOut)
def get_exam(exam_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    return _out(_get(db, exam_id))


@router.patch("/{exam_id}", response_model=ExamOut)
def update_exam(exam_id: int, data: ExamUpdate, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    if exam.status != ExamStatus.DRAFT:
        raise HTTPException(status.HTTP_409_CONFLICT, "Published exams cannot be edited. Unpublish it first.")
    for field, value in data.model_dump(exclude_unset=True).items():
        if value is None and field in ("title", "duration_minutes", "negative_marking", "proctoring_mode", "max_violations"):
            continue
        setattr(exam, field, value.strip() if field == "title" and isinstance(value, str) else value)
    db.commit()
    return _out(_get(db, exam_id))


@router.delete("/{exam_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_exam(exam_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    if exam.status == ExamStatus.PUBLISHED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Unpublish the exam before deleting it.")
    db.delete(exam)
    db.commit()


@router.post("/{exam_id}/regenerate", response_model=ExamOut, status_code=status.HTTP_202_ACCEPTED)
def regenerate(exam_id: int, data: RegenerateIn, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    _require_editable(exam)
    _queue_generation(db, exam, data.mode)
    return _out(_get(db, exam_id))


@router.post("/{exam_id}/publish", response_model=ExamOut)
def publish(exam_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    if exam.status == ExamStatus.PUBLISHED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Exam is already published")
    if _generation_active(exam):
        raise HTTPException(status.HTTP_409_CONFLICT, "Questions are still being generated. Please wait.")
    if not exam.questions:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Add at least one question before publishing")
    problems = []
    for q in exam.questions:
        try:
            normalize_fields(q.type, text=q.text, options=q.options, correct_option=q.correct_option, model_answer=q.model_answer)
        except QuestionInvalid as exc:
            problems.append(f"Question {q.position}: {exc}")
    if problems:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Fix these before publishing: " + "; ".join(problems[:5]))
    exam.status = ExamStatus.PUBLISHED
    exam.published_at = utcnow()
    db.commit()
    return _out(_get(db, exam_id))


@router.post("/{exam_id}/unpublish", response_model=ExamOut)
def unpublish(exam_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    if exam.status != ExamStatus.PUBLISHED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Exam is not published")
    if db.scalar(select(func.count()).select_from(Attempt).where(Attempt.exam_id == exam.id)):
        raise HTTPException(status.HTTP_409_CONFLICT, "Students have already started this exam, so it cannot be unpublished.")
    exam.status = ExamStatus.DRAFT
    exam.published_at = None
    db.commit()
    return _out(_get(db, exam_id))


# ------------------------------------------------------------------ questions
def _get_question(exam: Exam, question_id: int) -> Question:
    for q in exam.questions:
        if q.id == question_id:
            return q
    raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found")


@router.post("/{exam_id}/questions", response_model=ExamOut, status_code=status.HTTP_201_CREATED)
def add_question(exam_id: int, data: QuestionIn, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    _require_editable(exam)
    if exam.kind == "viva" and data.type not in ("short", "long"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "A viva has only conceptual (short) and practical (long) questions")
    try:
        f = normalize_fields(
            data.type, text=data.text, options=data.options, correct_option=data.correct_option, model_answer=data.model_answer
        )
    except QuestionInvalid as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    pos = max((q.position for q in exam.questions), default=0) + 1
    db.add(
        Question(
            exam_id=exam.id,
            position=pos,
            type=data.type,
            explanation=data.explanation,
            difficulty=data.difficulty,
            marks=data.marks,
            topic=data.topic,
            grounded=True,  # written by an admin, so treated as reviewed
            **f,
        )
    )
    db.commit()
    return _out(_get(db, exam_id))


@router.patch("/{exam_id}/questions/{question_id}", response_model=ExamOut)
def update_question(
    exam_id: int, question_id: int, data: QuestionPatch, _: User = Depends(require_admin), db: Session = Depends(get_db)
):
    exam = _get(db, exam_id)
    _require_editable(exam)
    q = _get_question(exam, question_id)
    changes = data.model_dump(exclude_unset=True)
    try:
        f = normalize_fields(
            q.type,
            text=changes.get("text", q.text),
            options=changes.get("options", q.options),
            correct_option=changes.get("correct_option", q.correct_option),
            model_answer=changes.get("model_answer", q.model_answer),
        )
    except QuestionInvalid as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, str(exc))
    for k, v in f.items():
        setattr(q, k, v)
    for k in ("explanation", "difficulty", "marks", "topic"):
        if k in changes and (changes[k] is not None or k in ("explanation", "topic")):
            setattr(q, k, changes[k])
    q.grounded = True  # a human has reviewed this question
    db.commit()
    return _out(_get(db, exam_id))


@router.delete("/{exam_id}/questions/{question_id}", response_model=ExamOut)
def delete_question(exam_id: int, question_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    _require_editable(exam)
    q = _get_question(exam, question_id)
    db.delete(q)
    db.flush()
    db.expire(exam, ["questions"])
    _resequence(exam)
    db.commit()
    return _out(_get(db, exam_id))


@router.post("/{exam_id}/questions/{question_id}/regenerate", response_model=ExamOut)
def regenerate_question(exam_id: int, question_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    exam = _get(db, exam_id)
    _require_editable(exam)
    q = _get_question(exam, question_id)
    try:
        regenerate_single(db, exam, q)
    except (AIError, GenerationError) as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc))
    return _out(_get(db, exam_id))
