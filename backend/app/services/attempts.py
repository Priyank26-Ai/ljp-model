"""Exam attempts: server-side timer, per-student shuffling, autosave, submission and expiry."""
import random
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.config import get_settings
from app.models import Answer, Attempt, AttemptStatus, Exam, ExamAssignment, ExamStatus, Question, QuestionType
from app.student_schemas import AttemptView, SavedAnswer, StudentOption, StudentQuestion

GRACE_SECONDS = 15  # accepts the final autosave that was in flight when the timer hit zero


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime | None) -> datetime | None:
    if dt is not None and dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def window_state(a: ExamAssignment, at: datetime) -> str:
    start, end = aware(a.available_from), aware(a.available_until)
    if start and at < start:
        return "upcoming"
    if end and at > end:
        return "closed"
    return "open"


def seconds_left(attempt: Attempt, at: datetime | None = None) -> int:
    return max(0, int((aware(attempt.deadline_at) - (at or now())).total_seconds()))


def finalize(db: Session, attempt: Attempt, reason: str) -> None:
    if attempt.status == AttemptStatus.SUBMITTED:
        return
    at = now()
    deadline = aware(attempt.deadline_at)
    attempt.status = AttemptStatus.SUBMITTED
    attempt.submit_reason = reason
    attempt.submitted_at = min(at, deadline) if reason == "timeout" else at
    from app.services.grading import auto_grade_attempt

    exam = attempt.exam or db.get(Exam, attempt.exam_id)
    if exam is not None and exam.kind == "viva":
        from app.services import viva

        viva.on_submit(db, attempt)
        db.commit()
        viva.enqueue_grading(attempt.id)
        return
    auto_grade_attempt(db, attempt)
    db.commit()


def expire_if_overdue(db: Session, attempt: Attempt) -> None:
    if attempt.status == AttemptStatus.IN_PROGRESS and now() > aware(attempt.deadline_at) + timedelta(seconds=GRACE_SECONDS):
        finalize(db, attempt, "timeout")


def expire_overdue(db: Session) -> int:
    """Finalize every abandoned attempt past its deadline. Run periodically and before admin reports."""
    cutoff = now() - timedelta(seconds=GRACE_SECONDS)
    rows = db.scalars(select(Attempt).where(Attempt.status == AttemptStatus.IN_PROGRESS)).all()
    count = 0
    for a in rows:
        if aware(a.deadline_at) < cutoff:
            finalize(db, a, "timeout")
            count += 1
    return count


def get_attempt(db: Session, exam_id: int, user_id: int, *, lock: bool = False) -> Attempt | None:
    q = select(Attempt).options(selectinload(Attempt.answers)).where(Attempt.exam_id == exam_id, Attempt.user_id == user_id)
    if lock:
        q = q.with_for_update()  # serialises concurrent saves/submits on PostgreSQL; no-op on SQLite
    return db.scalar(q.execution_options(populate_existing=True))


def _build_orders(questions: list[Question]) -> tuple[list[int], dict[str, list[int]]]:
    rng = random.Random()
    order: list[int] = []
    for qtype in QuestionType.ALL:  # keep the exam's section layout; shuffle inside each section
        group = [q.id for q in questions if q.type == qtype]
        rng.shuffle(group)
        order.extend(group)
    option_orders: dict[str, list[int]] = {}
    for q in questions:
        if q.type == QuestionType.MCQ and q.options:
            perm = list(range(len(q.options)))
            rng.shuffle(perm)
            option_orders[str(q.id)] = perm
        elif q.type == QuestionType.TRUE_FALSE:
            option_orders[str(q.id)] = [0, 1]
    return order, option_orders


def start_attempt(db: Session, exam: Exam, user_id: int, assignment: ExamAssignment, camera_consent: bool = False) -> Attempt:
    existing = get_attempt(db, exam.id, user_id)
    if existing:
        expire_if_overdue(db, existing)
        return existing
    at = now()
    state = window_state(assignment, at)
    if state == "upcoming":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This exam is not open yet.")
    if state == "closed":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This exam is closed.")
    questions = sorted(exam.questions, key=lambda q: q.position)
    if not questions:
        raise HTTPException(status.HTTP_409_CONFLICT, "This exam has no questions.")
    if exam.proctoring_mode == "strict" and not camera_consent:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "This exam uses webcam monitoring. You must allow camera access to start.")
    deadline = at + timedelta(minutes=exam.duration_minutes)
    if assignment.available_until:
        deadline = min(deadline, aware(assignment.available_until))
    order, option_orders = _build_orders(questions)
    attempt = Attempt(
        exam_id=exam.id, user_id=user_id, started_at=at, deadline_at=deadline, question_order=order, option_orders=option_orders,
        proctoring_consent_at=at if exam.proctoring_mode == "strict" else None,
    )
    db.add(attempt)
    try:
        db.commit()
    except IntegrityError:  # double-click / two tabs: someone else just created it
        db.rollback()
        existing = get_attempt(db, exam.id, user_id)
        if existing:
            return existing
        raise
    return get_attempt(db, exam.id, user_id)  # type: ignore[return-value]


def build_view(exam: Exam, attempt: Attempt) -> AttemptView:
    at = now()
    base = dict(
        exam_id=exam.id,
        title=exam.title,
        description=exam.description,
        duration_minutes=exam.duration_minutes,
        negative_marking=exam.negative_marking,
        proctoring_mode=exam.proctoring_mode,
        max_violations=exam.max_violations,
        violation_count=attempt.violation_count,
        snapshot_interval_seconds=get_settings().snapshot_interval_seconds,
        status=attempt.status,
        started_at=attempt.started_at,
        deadline_at=attempt.deadline_at,
        server_time=at,
        total_questions=len(attempt.question_order),
    )
    if attempt.status == AttemptStatus.SUBMITTED:
        # After submission nothing about the questions is returned.
        return AttemptView(**base, seconds_remaining=0, questions=[], answers=[])
    by_id = {q.id: q for q in exam.questions}
    questions: list[StudentQuestion] = []
    for n, qid in enumerate(attempt.question_order, start=1):
        q = by_id.get(qid)
        if q is None:
            continue
        opts = None
        if q.options:
            perm = attempt.option_orders.get(str(q.id)) or list(range(len(q.options)))
            opts = [StudentOption(id=i, text=q.options[i]) for i in perm if 0 <= i < len(q.options)]
        questions.append(StudentQuestion(id=q.id, number=n, type=q.type, text=q.text, marks=q.marks, options=opts))
    answers = [
        SavedAnswer(question_id=a.question_id, selected_option=a.selected_option, text_answer=a.text_answer)
        for a in attempt.answers
        if a.selected_option is not None or a.text_answer
    ]
    return AttemptView(**base, seconds_remaining=seconds_left(attempt, at), questions=questions, answers=answers)


def save_answers(db: Session, exam: Exam, attempt: Attempt, items) -> int:
    by_id = {q.id: q for q in exam.questions}
    clean: list[tuple[int, int | None, str | None]] = []
    for it in items:
        q = by_id.get(it.question_id)
        if q is None or it.question_id not in set(attempt.question_order):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Unknown question {it.question_id}")
        if q.type in (QuestionType.MCQ, QuestionType.TRUE_FALSE):
            n = len(q.options or [])
            if it.selected_option is not None and not 0 <= it.selected_option < n:
                raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Invalid option for question {q.id}")
            clean.append((q.id, it.selected_option, None))
        else:
            clean.append((q.id, None, (it.text_answer or "").strip() or None))
    existing = {a.question_id: a for a in attempt.answers}
    for qid, sel, text in clean:
        a = existing.get(qid)
        if a is None:
            a = Answer(attempt_id=attempt.id, question_id=qid)
            db.add(a)
            existing[qid] = a
        a.selected_option, a.text_answer, a.updated_at = sel, text, now()
    db.commit()
    return len(clean)
