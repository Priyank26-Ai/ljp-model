"""Automatic objective grading and score aggregation for submitted attempts."""
from sqlalchemy.orm import Session

from app.models import Answer, Attempt, AttemptStatus, Exam, QuestionType, utcnow

OBJECTIVE_TYPES = (QuestionType.MCQ, QuestionType.TRUE_FALSE)


def recompute_attempt_score(attempt: Attempt, exam: Exam) -> None:
    """Recompute attempt total score, max_score, and grading_status from its answers."""
    questions = exam.questions
    attempt.max_score = round(sum(q.marks for q in questions), 2)
    by_qid = {a.question_id: a for a in attempt.answers}

    total = 0.0
    all_graded = True
    for q in questions:
        ans = by_qid.get(q.id)
        if ans is None or ans.score is None:
            if q.type in OBJECTIVE_TYPES:
                # Unanswered objective question = 0 marks (no negative marking).
                continue
            if ans is None or not (ans.text_answer or "").strip():
                # Unanswered subjective question = 0 marks.
                continue
            all_graded = False
        else:
            total += ans.score

    attempt.score = round(total, 2)
    attempt.grading_status = "graded" if all_graded else "partial"
    if all_graded and attempt.graded_at is None:
        attempt.graded_at = utcnow()


def auto_grade_attempt(db: Session, attempt: Attempt) -> None:
    """Auto-grade objective questions (MCQ / True-False) on a submitted attempt."""
    exam = attempt.exam or db.get(Exam, attempt.exam_id)
    if exam is None:
        return
    at = utcnow()
    by_qid = {a.question_id: a for a in attempt.answers}

    for q in exam.questions:
        ans = by_qid.get(q.id)
        if q.type in OBJECTIVE_TYPES:
            if ans is None:
                ans = Answer(attempt_id=attempt.id, question_id=q.id)
                db.add(ans)
                by_qid[q.id] = ans
            if ans.selected_option is None:
                ans.score = 0.0
                ans.is_correct = False
            elif ans.selected_option == q.correct_option:
                ans.score = round(q.marks, 2)
                ans.is_correct = True
            else:
                penalty = round(q.marks * (exam.negative_marking or 0.0), 4)
                ans.score = -penalty if penalty else 0.0
                ans.is_correct = False
            ans.graded_at = at
        elif ans is not None and not (ans.text_answer or "").strip() and ans.score is None:
            ans.score = 0.0
            ans.is_correct = False
            ans.graded_at = at

    recompute_attempt_score(attempt, exam)


def ensure_graded(db: Session, attempt: Attempt) -> bool:
    """Backfill auto-grading for attempts submitted before Phase 5."""
    if attempt.status == AttemptStatus.SUBMITTED and attempt.max_score is None:
        auto_grade_attempt(db, attempt)
        return True
    return False
