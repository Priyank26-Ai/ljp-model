"""Validation/normalisation of a question, shared by AI generation and manual editing."""
import re

from app.models import QuestionType

DIFFICULTIES = ("easy", "medium", "hard")
_PREFIX = re.compile(r"^\s*(?:[A-Fa-f][\).:]|\d{1,2}[\).:])\s+")


class QuestionInvalid(ValueError):
    pass


def _clean(s: str | None) -> str:
    return (s or "").strip()


def _strip_prefixes(options: list[str]) -> list[str]:
    if options and all(_PREFIX.match(o) for o in options):
        return [_PREFIX.sub("", o, count=1).strip() for o in options]
    return options


def normalize_fields(
    qtype: str,
    *,
    text: str | None,
    options: list[str] | None,
    correct_option: int | None,
    model_answer: str | None,
    strict_mcq: bool = False,
) -> dict:
    """Return clean {text, options, correct_option, model_answer} or raise QuestionInvalid."""
    if qtype not in QuestionType.ALL:
        raise QuestionInvalid("Unknown question type")
    text = _clean(text)
    if not text:
        raise QuestionInvalid("Question text is empty")
    if len(text) > 2000:
        raise QuestionInvalid("Question text is too long (max 2000 characters)")

    if qtype == QuestionType.MCQ:
        opts = [_clean(o) for o in (options or [])]
        if any(not o for o in opts):
            raise QuestionInvalid("Options must not be empty")
        opts = _strip_prefixes(opts)
        lo, hi = (4, 4) if strict_mcq else (2, 6)
        if not lo <= len(opts) <= hi:
            raise QuestionInvalid(f"MCQ needs {'exactly 4' if strict_mcq else '2 to 6'} options")
        if len({o.lower() for o in opts}) != len(opts):
            raise QuestionInvalid("Options must be distinct")
        if any(len(o) > 500 for o in opts):
            raise QuestionInvalid("An option is too long (max 500 characters)")
        if correct_option is None or not 0 <= correct_option < len(opts):
            raise QuestionInvalid("Correct option is missing or out of range")
        return {"text": text, "options": opts, "correct_option": correct_option, "model_answer": None}

    if qtype == QuestionType.TRUE_FALSE:
        if correct_option not in (0, 1):
            raise QuestionInvalid("True/False needs correct_option 0 (True) or 1 (False)")
        return {"text": text, "options": ["True", "False"], "correct_option": correct_option, "model_answer": None}

    answer = _clean(model_answer)
    if not answer:
        raise QuestionInvalid("A model answer is required for short/long questions")
    if len(answer) > 8000:
        raise QuestionInvalid("Model answer is too long")
    return {"text": text, "options": None, "correct_option": None, "model_answer": answer}


def normalize_difficulty(value: str | None, default: str = "medium") -> str:
    v = (value or "").strip().lower()
    return v if v in DIFFICULTIES else default
