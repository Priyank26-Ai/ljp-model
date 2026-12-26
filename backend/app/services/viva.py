"""AI viva: the conversation (one question at a time + bounded follow-ups) and AI grading."""
import logging

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import jobs
from app.ai import get_ai_provider
from app.ai.base import AIError, VivaGradeRequest, VivaFollowupRequest, VivaTurnView
from app.database import SessionLocal
from app.exam_schemas import ExamConfig
from app.models import Answer, Attempt, AttemptStatus, Exam, Question, QuestionType, VivaTurn, utcnow
from app.services import attempts as svc
from app.services.grading import recompute_attempt_score

log = logging.getLogger(__name__)

MAX_ANSWER_CHARS = 4000
MAX_FOLLOWUP_CHARS = 300


def voice_allowed(exam: Exam) -> bool:
    return bool(((exam.config or {}).get("viva") or {}).get("allow_voice", True))


def max_followups(exam: Exam) -> int:
    try:
        v = (exam.config or {}).get("viva") or {}
        return max(0, min(3, int(v.get("max_followups", 1))))
    except (TypeError, ValueError):
        return 1


def is_practical(q: Question) -> bool:
    return q.type == QuestionType.LONG


def load_turns(db: Session, attempt_id: int) -> list[VivaTurn]:
    return list(db.scalars(select(VivaTurn).where(VivaTurn.attempt_id == attempt_id).order_by(VivaTurn.seq)))


def _add_turn(db: Session, attempt: Attempt, turns: list[VivaTurn], question_id: int, role: str, kind: str, text: str, via: str = "text") -> VivaTurn:
    t = VivaTurn(attempt_id=attempt.id, seq=len(turns) + 1, question_id=question_id, role=role, kind=kind, text=text, via=via)
    db.add(t)
    turns.append(t)
    return t


def ensure_first_question(db: Session, exam: Exam, attempt: Attempt) -> None:
    """Called when the viva starts: the AI asks the first question."""
    turns = load_turns(db, attempt.id)
    if turns or not attempt.question_order:
        return
    by_id = {q.id: q for q in exam.questions}
    q = by_id.get(attempt.question_order[0])
    if q is None:
        return
    _add_turn(db, attempt, turns, q.id, "ai", "question", q.text)
    db.commit()


def _question_ids_asked(turns: list[VivaTurn]) -> list[int]:
    seen: list[int] = []
    for t in turns:
        if t.kind == "question" and t.question_id not in seen:
            seen.append(t.question_id)
    return seen


def _followups_used(turns: list[VivaTurn], question_id: int) -> int:
    return sum(1 for t in turns if t.question_id == question_id and t.kind == "followup")


def _views(turns: list[VivaTurn], question_id: int) -> list[VivaTurnView]:
    return [VivaTurnView(role=t.role, text=t.text) for t in turns if t.question_id == question_id]


def _next_question(exam: Exam, attempt: Attempt, turns: list[VivaTurn]) -> Question | None:
    asked = set(_question_ids_asked(turns))
    by_id = {q.id: q for q in exam.questions}
    for qid in attempt.question_order:
        if qid not in asked and qid in by_id:
            return by_id[qid]
    return None


def current_state(exam: Exam, attempt: Attempt, turns: list[VivaTurn]) -> dict:
    """What the student may see. Never includes key points, scores or feedback."""
    asked = _question_ids_asked(turns)
    awaiting = bool(turns) and turns[-1].role == "ai" and attempt.status == AttemptStatus.IN_PROGRESS
    by_id = {q.id: q for q in exam.questions}
    cur = by_id.get(turns[-1].question_id) if turns else None
    return {
        "question_number": len(asked),
        "total_questions": len(attempt.question_order),
        "question_kind": ("practical" if cur is not None and is_practical(cur) else "conceptual") if cur else None,
        "awaiting_answer": awaiting,
        "allow_voice": voice_allowed(exam),
        "messages": [{"role": t.role, "kind": t.kind, "text": t.text} for t in turns],
    }


def submit_answer(db: Session, exam: Exam, attempt_id: int, user_id: int, text: str, via: str = "text") -> None:
    """Store the student's answer, let the AI decide on a follow-up, and ask the next question or finish."""
    text = (text or "").strip()
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Answer must not be empty.")
    if len(text) > MAX_ANSWER_CHARS:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, f"Answer is too long (max {MAX_ANSWER_CHARS} characters).")

    # 1) store the answer (short transaction, row-locked so double-submits cannot duplicate)
    attempt = _locked_active(db, exam.id, user_id)
    turns = load_turns(db, attempt.id)
    if not turns or turns[-1].role != "ai":
        raise HTTPException(status.HTTP_409_CONFLICT, "There is no open question to answer.")
    qid = turns[-1].question_id
    _add_turn(db, attempt, turns, qid, "student", "answer", text, via if via in ("text", "voice") else "text")
    db.commit()
    by_id = {q.id: q for q in exam.questions}
    q = by_id[qid]
    left = max_followups(exam) - _followups_used(turns, qid)
    exam_id = exam.id
    req = VivaFollowupRequest(
        question=q.text, key_points=q.model_answer or "", practical=is_practical(q), transcript=_views(turns, qid), followups_left=left
    )
    db.rollback()  # release the connection while the (slow) AI call runs

    # 2) the AI decides on a follow-up; any AI failure simply moves on (the viva must never get stuck)
    followup: str | None = None
    if left > 0:
        try:
            d = get_ai_provider().viva_followup(req)
            f = (d.followup or "").strip()
            if d.ask_followup and f:
                followup = f[:MAX_FOLLOWUP_CHARS]
        except AIError as exc:
            log.warning("Viva follow-up failed, moving on: %s", exc)
        except Exception:  # noqa: BLE001
            log.exception("Unexpected viva follow-up failure, moving on")

    # 3) append the next AI turn, but only if nothing changed meanwhile
    attempt = svc.get_attempt(db, exam_id, user_id, lock=True)
    turns = load_turns(db, attempt.id)
    if attempt.status != AttemptStatus.IN_PROGRESS or turns[-1].role != "student" or turns[-1].question_id != qid:
        return
    if followup:
        _add_turn(db, attempt, turns, qid, "ai", "followup", followup)
        db.commit()
        return
    exam = db.get(Exam, exam_id)
    nxt = _next_question(exam, attempt, turns)
    if nxt is None:
        svc.finalize(db, attempt, "student")
    else:
        _add_turn(db, attempt, turns, nxt.id, "ai", "question", nxt.text)
        db.commit()


def _locked_active(db: Session, exam_id: int, user_id: int) -> Attempt:
    from datetime import timedelta

    attempt = svc.get_attempt(db, exam_id, user_id, lock=True)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this viva.")
    if attempt.status == AttemptStatus.SUBMITTED:
        raise HTTPException(status.HTTP_409_CONFLICT, "This viva has already finished.")
    if svc.now() > svc.aware(attempt.deadline_at) + timedelta(seconds=svc.GRACE_SECONDS):
        svc.finalize(db, attempt, "timeout")
        raise HTTPException(status.HTTP_409_CONFLICT, "Time is up. Your viva was submitted automatically.")
    return attempt


# --------------------------------------------------------------------------- submit + grading
def _transcript_text(turns: list[VivaTurn], question_id: int) -> str:
    lines = []
    for t in turns:
        if t.question_id != question_id:
            continue
        who = "Examiner: " if t.role == "ai" else ("Student (voice): " if t.via == "voice" else "Student: ")
        lines.append(who + t.text)
    return "\n".join(lines)


def on_submit(db: Session, attempt: Attempt) -> None:
    """Called by finalize() for a viva: save each question's transcript as the answer and queue AI grading."""
    turns = load_turns(db, attempt.id)
    existing = {a.question_id: a for a in attempt.answers}
    for qid in _question_ids_asked(turns):
        a = existing.get(qid)
        if a is None:
            a = Answer(attempt_id=attempt.id, question_id=qid)
            db.add(a)
            attempt.answers.append(a)
        a.text_answer = _transcript_text(turns, qid)
        answered = any(t.question_id == qid and t.role == "student" for t in turns)
        if not answered:  # asked but never answered: nothing to grade
            a.score, a.is_correct, a.feedback, a.graded_at = 0.0, False, "No answer given.", utcnow()
    from app.services.grading import recompute_attempt_score

    exam = attempt.exam or db.get(Exam, attempt.exam_id)
    recompute_attempt_score(attempt, exam)


def enqueue_grading(attempt_id: int) -> None:
    try:
        jobs.enqueue("grade_viva", attempt_id)
    except jobs.JobQueueError:
        log.exception("Could not queue viva grading for attempt %s; admin can re-run it", attempt_id)


def grade_attempt(attempt_id: int) -> None:
    """AI-grade every answered question that has no score yet. Failures leave the attempt 'partial'."""
    with SessionLocal() as db:
        attempt = svc.get_attempt(db, *_ids(db, attempt_id))
        if attempt is None or attempt.status != AttemptStatus.SUBMITTED:
            return
        exam = db.scalar(select(Exam).where(Exam.id == attempt.exam_id).execution_options(populate_existing=True))
        by_id = {q.id: q for q in exam.questions}
        turns = load_turns(db, attempt.id)
        todo = [a for a in attempt.answers if a.score is None and a.question_id in by_id]
        provider = get_ai_provider()
        for a in todo:
            q = by_id[a.question_id]
            try:
                g = provider.grade_viva(
                    VivaGradeRequest(question=q.text, key_points=q.model_answer or "", practical=is_practical(q), marks=q.marks, transcript=_views(turns, q.id))
                )
            except AIError as exc:
                log.warning("Viva grading failed for attempt %s question %s: %s", attempt_id, q.id, exc)
                break
            except Exception:  # noqa: BLE001
                log.exception("Unexpected viva grading failure")
                break
            score = g.score if g.score == g.score else 0.0  # NaN -> 0
            score = round(min(max(score, 0.0), q.marks), 2)
            a.score, a.is_correct = score, score >= q.marks * 0.5
            a.feedback = (g.feedback or "").strip()[:2000] or None
            a.graded_at = utcnow()
            db.commit()
        db.refresh(attempt)
        recompute_attempt_score(attempt, exam)
        db.commit()


def _ids(db: Session, attempt_id: int) -> tuple[int, int]:
    row = db.execute(select(Attempt.exam_id, Attempt.user_id).where(Attempt.id == attempt_id)).first()
    return (row[0], row[1]) if row else (0, 0)
