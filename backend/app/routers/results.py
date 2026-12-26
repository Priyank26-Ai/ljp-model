import math
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app import jobs
from app.database import get_db
from app.config import get_settings
from app.deps import require_admin
from app.models import Answer, Attempt, AttemptStatus, Batch, Exam, ExamAssignment, User, utcnow
from app.services import attempts as attempt_svc
from app.services.grading import ensure_graded, recompute_attempt_score

router = APIRouter(
    prefix="/api/admin/exams/{exam_id}/results",
    tags=["admin: results"],
    dependencies=[Depends(require_admin)],
)


class AttemptResultRow(BaseModel):
    attempt_id: int | None
    user_id: int
    full_name: str
    email: str
    batch_name: str | None
    attempt_status: str  # not_started | in_progress | submitted
    grading_status: str  # pending | partial | graded
    score: float | None
    max_score: float | None
    percentage: float | None
    started_at: datetime | None
    submitted_at: datetime | None
    submit_reason: str | None
    violation_count: int


class ExamResultsOut(BaseModel):
    exam_id: int
    title: str
    total_marks: float
    negative_marking: float
    assigned_count: int
    submitted_count: int
    graded_count: int
    average_score: float | None
    highest_score: float | None
    lowest_score: float | None
    attempts: list[AttemptResultRow]


class GradedQuestionOut(BaseModel):
    question_id: int
    position: int
    type: str
    text: str
    marks: float
    options: list[str] | None
    correct_option: int | None
    model_answer: str | None
    explanation: str | None
    selected_option: int | None
    text_answer: str | None
    score: float | None
    is_correct: bool | None
    feedback: str | None


class AttemptResultDetail(BaseModel):
    attempt_id: int
    exam_id: int
    exam_title: str
    exam_kind: str = "written"
    user_id: int
    full_name: str
    email: str
    batch_name: str | None
    status: str
    grading_status: str
    score: float | None
    max_score: float | None
    percentage: float | None
    started_at: datetime
    submitted_at: datetime | None
    submit_reason: str | None
    violation_count: int
    questions: list[GradedQuestionOut]


class GradeAnswerIn(BaseModel):
    score: float
    feedback: str | None = None


def _get_exam(db: Session, exam_id: int) -> Exam:
    exam = db.scalar(select(Exam).where(Exam.id == exam_id).options(selectinload(Exam.questions)))
    if not exam:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exam not found")
    return exam


def _pct(score: float | None, max_score: float | None) -> float | None:
    if score is None or not max_score:
        return None
    return round((score / max_score) * 100.0, 1)


def _build_detail(db: Session, exam: Exam, attempt: Attempt) -> AttemptResultDetail:
    student = db.get(User, attempt.user_id)
    batch_name = db.scalar(select(Batch.name).where(Batch.id == student.batch_id)) if student and student.batch_id else None
    by_qid = {a.question_id: a for a in attempt.answers}
    questions_out = []
    for q in sorted(exam.questions, key=lambda x: x.position):
        ans = by_qid.get(q.id)
        questions_out.append(
            GradedQuestionOut(
                question_id=q.id,
                position=q.position,
                type=q.type,
                text=q.text,
                marks=q.marks,
                options=q.options,
                correct_option=q.correct_option,
                model_answer=q.model_answer,
                explanation=q.explanation,
                selected_option=ans.selected_option if ans else None,
                text_answer=ans.text_answer if ans else None,
                score=ans.score if ans else None,
                is_correct=ans.is_correct if ans else None,
                feedback=ans.feedback if ans else None,
            )
        )
    return AttemptResultDetail(
        attempt_id=attempt.id,
        exam_id=exam.id,
        exam_title=exam.title,
        exam_kind=exam.kind,
        user_id=attempt.user_id,
        full_name=student.full_name if student else "Unknown",
        email=student.email if student else "",
        batch_name=batch_name,
        status=attempt.status,
        grading_status=attempt.grading_status,
        score=attempt.score,
        max_score=attempt.max_score,
        percentage=_pct(attempt.score, attempt.max_score),
        started_at=attempt.started_at,
        submitted_at=attempt.submitted_at,
        submit_reason=attempt.submit_reason,
        violation_count=attempt.violation_count,
        questions=questions_out,
    )


@router.get("", response_model=ExamResultsOut)
def list_exam_results(exam_id: int, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    attempt_svc.expire_overdue(db)

    assignments = db.execute(
        select(ExamAssignment, User, Batch.name)
        .join(User, User.id == ExamAssignment.user_id)
        .outerjoin(Batch, Batch.id == User.batch_id)
        .where(ExamAssignment.exam_id == exam_id)
        .order_by(User.full_name)
    ).all()

    attempts = db.scalars(
        select(Attempt).where(Attempt.exam_id == exam_id).options(selectinload(Attempt.answers))
    ).all()
    changed = False
    for a in attempts:
        if ensure_graded(db, a):
            changed = True
    if changed:
        db.commit()

    by_user = {a.user_id: a for a in attempts}
    rows: list[AttemptResultRow] = []
    seen_users: set[int] = set()

    for _, u, bname in assignments:
        seen_users.add(u.id)
        a = by_user.get(u.id)
        rows.append(
            AttemptResultRow(
                attempt_id=a.id if a else None,
                user_id=u.id,
                full_name=u.full_name,
                email=u.email,
                batch_name=bname,
                attempt_status=a.status if a else "not_started",
                grading_status=a.grading_status if a else "pending",
                score=a.score if a else None,
                max_score=a.max_score if a else None,
                percentage=_pct(a.score, a.max_score) if a else None,
                started_at=a.started_at if a else None,
                submitted_at=a.submitted_at if a else None,
                submit_reason=a.submit_reason if a else None,
                violation_count=a.violation_count if a else 0,
            )
        )

    # Include any attempt whose assignment was later removed.
    for a in attempts:
        if a.user_id in seen_users:
            continue
        u = db.get(User, a.user_id)
        bname = db.scalar(select(Batch.name).where(Batch.id == u.batch_id)) if u and u.batch_id else None
        rows.append(
            AttemptResultRow(
                attempt_id=a.id,
                user_id=a.user_id,
                full_name=u.full_name if u else "Unknown",
                email=u.email if u else "",
                batch_name=bname,
                attempt_status=a.status,
                grading_status=a.grading_status,
                score=a.score,
                max_score=a.max_score,
                percentage=_pct(a.score, a.max_score),
                started_at=a.started_at,
                submitted_at=a.submitted_at,
                submit_reason=a.submit_reason,
                violation_count=a.violation_count,
            )
        )

    submitted_scores = [r.score for r in rows if r.attempt_status == AttemptStatus.SUBMITTED and r.score is not None]
    submitted_count = sum(1 for r in rows if r.attempt_status == AttemptStatus.SUBMITTED)
    graded_count = sum(1 for r in rows if r.attempt_status == AttemptStatus.SUBMITTED and r.grading_status == "graded")

    return ExamResultsOut(
        exam_id=exam.id,
        title=exam.title,
        total_marks=round(sum(q.marks for q in exam.questions), 2),
        negative_marking=exam.negative_marking,
        assigned_count=len(assignments),
        submitted_count=submitted_count,
        graded_count=graded_count,
        average_score=round(sum(submitted_scores) / len(submitted_scores), 2) if submitted_scores else None,
        highest_score=max(submitted_scores) if submitted_scores else None,
        lowest_score=min(submitted_scores) if submitted_scores else None,
        attempts=rows,
    )


@router.get("/{attempt_id}", response_model=AttemptResultDetail)
def get_attempt_result(exam_id: int, attempt_id: int, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    attempt = db.scalar(
        select(Attempt)
        .where(Attempt.id == attempt_id, Attempt.exam_id == exam_id)
        .options(selectinload(Attempt.answers))
    )
    if not attempt:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Attempt not found")
    attempt_svc.expire_if_overdue(db, attempt)
    if ensure_graded(db, attempt):
        db.commit()
    return _build_detail(db, exam, attempt)


@router.patch("/{attempt_id}/answers/{question_id}", response_model=AttemptResultDetail)
def grade_answer(exam_id: int, attempt_id: int, question_id: int, body: GradeAnswerIn, db: Session = Depends(get_db)):
    exam = _get_exam(db, exam_id)
    attempt = db.scalar(
        select(Attempt)
        .where(Attempt.id == attempt_id, Attempt.exam_id == exam_id)
        .options(selectinload(Attempt.answers))
    )
    if not attempt:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Attempt not found")
    if attempt.status != AttemptStatus.SUBMITTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "Cannot grade an in-progress attempt")

    question = next((q for q in exam.questions if q.id == question_id), None)
    if not question:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Question not found in this exam")

    if not math.isfinite(body.score):  # NaN/Infinity pass JSON parsing but must never be stored
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Score must be a finite number")
    min_allowed = -round(question.marks * (exam.negative_marking or 0.0), 4)
    if body.score < min_allowed or body.score > question.marks:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_ENTITY,
            f"Score must be between {min_allowed} and {question.marks}",
        )

    ans = next((a for a in attempt.answers if a.question_id == question_id), None)
    if ans is None:
        ans = Answer(attempt_id=attempt.id, question_id=question_id)
        db.add(ans)
        attempt.answers.append(ans)

    ans.score = round(body.score, 2)
    ans.is_correct = body.score > 0
    ans.feedback = body.feedback.strip() if body.feedback else None
    ans.graded_at = utcnow()

    recompute_attempt_score(attempt, exam)
    db.commit()
    db.refresh(attempt)
    return _build_detail(db, exam, attempt)


@router.post("/{attempt_id}/regrade", response_model=AttemptResultDetail)
def regrade_viva(exam_id: int, attempt_id: int, force: bool = False, db: Session = Depends(get_db)):
    """Re-run AI grading of a viva. By default only unscored answers; force=true also redoes scored ones (replaces manual marks)."""
    exam = _get_exam(db, exam_id)
    if exam.kind != "viva":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only a viva can be graded by AI")
    attempt = db.scalar(
        select(Attempt).where(Attempt.id == attempt_id, Attempt.exam_id == exam_id).options(selectinload(Attempt.answers))
    )
    if not attempt:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Attempt not found")
    if attempt.status != AttemptStatus.SUBMITTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "The viva is still in progress")
    if force:
        for a in attempt.answers:
            if a.text_answer and ("Student: " in a.text_answer or "Student (voice): " in a.text_answer):
                a.score = a.is_correct = a.feedback = a.graded_at = None
        recompute_attempt_score(attempt, exam)
        db.commit()
    from app.services import viva as viva_svc

    attempt_id_ = attempt.id
    db.close()
    if get_settings().job_mode == "manual":
        jobs.enqueue("grade_viva", attempt_id_)
    else:
        viva_svc.grade_attempt(attempt_id_)  # synchronous: the admin is waiting for the result
    attempt = db.scalar(
        select(Attempt).where(Attempt.id == attempt_id_).options(selectinload(Attempt.answers)).execution_options(populate_existing=True)
    )
    return _build_detail(db, _get_exam(db, exam_id), attempt)
