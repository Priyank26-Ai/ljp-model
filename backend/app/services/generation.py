"""Exam question generation: context selection, batching, validation, grounding check."""
import logging
import math
import random
import re

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.ai import get_ai_provider
from app.ai.base import AIError, AIProvider, GenerationRequest, RawQuestion
from app.config import get_settings
from app.database import SessionLocal
from app.exam_schemas import ExamConfig
from app.models import Exam, ExamStatus, GenStatus, Material, MaterialChunk, MaterialStatus, Question, QuestionType
from app.questions import DIFFICULTIES, QuestionInvalid, normalize_difficulty, normalize_fields

log = logging.getLogger(__name__)

TYPE_ORDER = list(QuestionType.ALL)
TYPE_LABEL = {"mcq": "MCQ", "true_false": "True/False", "short": "short-answer", "long": "long-answer"}


class GenerationError(Exception):
    """Safe-to-display message."""


# ---------------------------------------------------------------- helpers
def allocate(total: int, pct: dict[str, int]) -> dict[str, int]:
    """Split `total` across difficulties by percentage using largest-remainder rounding."""
    raw = {d: total * pct.get(d, 0) / 100 for d in DIFFICULTIES}
    out = {d: math.floor(v) for d, v in raw.items()}
    left = total - sum(out.values())
    for d in sorted(DIFFICULTIES, key=lambda d: raw[d] - out[d], reverse=True)[:left]:
        out[d] += 1
    return out


def difficulty_sequence(n: int, pct: dict[str, int], seed: int) -> list[str]:
    alloc = allocate(n, pct)
    seq = [d for d in DIFFICULTIES for _ in range(alloc[d])]
    random.Random(seed).shuffle(seq)
    return seq


def _norm(s: str) -> str:
    s = s.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


def is_grounded(excerpt: str | None, norm_context: str) -> bool:
    if not excerpt:
        return False
    e = _norm(excerpt).rstrip(". ").removesuffix("…").removesuffix("...").strip()
    return len(e) >= 8 and e in norm_context


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(y * y for y in b)) or 1.0
    return dot / (na * nb)


# ---------------------------------------------------------------- context
def build_context(db: Session, material_ids: list[int], topics: str | None, provider: AIProvider) -> str:
    s = get_settings()
    found = {m.id: m for m in db.scalars(select(Material).where(Material.id.in_(material_ids), Material.status == MaterialStatus.READY))}
    mats = [found[i] for i in material_ids if i in found]
    if not mats:
        raise GenerationError("None of the selected materials are available any more. Choose materials again.")
    total = sum(len(m.text or "") for m in mats)
    if total <= s.context_char_budget:
        return "\n\n".join(f"=== {m.title} ===\n{m.text}" for m in mats)

    chunks = list(
        db.scalars(
            select(MaterialChunk)
            .where(MaterialChunk.material_id.in_([m.id for m in mats]))
            .order_by(MaterialChunk.material_id, MaterialChunk.idx)
        )
    )
    order = {m.id: i for i, m in enumerate(mats)}
    chunks.sort(key=lambda c: (order[c.material_id], c.idx))
    budget = s.context_char_budget

    if topics:
        missing = [c for c in chunks if not c.embedding]
        if missing:
            vectors = provider.embed([c.text for c in missing])
            for c, v in zip(missing, vectors):
                c.embedding = v
            db.commit()
        qvec = provider.embed([topics], is_query=True)[0]
        ranked = sorted(chunks, key=lambda c: _cosine(qvec, c.embedding), reverse=True)
        picked, used = [], 0
        for c in ranked:
            if used + len(c.text) > budget:
                continue
            picked.append(c)
            used += len(c.text)
    else:
        step = math.ceil(sum(len(c.text) for c in chunks) / budget)
        picked, used = [], 0
        for c in chunks[::step]:
            if used + len(c.text) > budget:
                break
            picked.append(c)
            used += len(c.text)

    picked.sort(key=lambda c: (order[c.material_id], c.idx))
    parts: list[str] = []
    current = None
    for c in picked:
        if c.material_id != current:
            current = c.material_id
            parts.append(f"=== {mats[order[current]].title} (excerpts) ===")
        parts.append(c.text)
    return "\n\n".join(parts)


# ---------------------------------------------------------------- generation
def _to_question_fields(raw: RawQuestion, qtype: str, norm_context: str, marks: float, default_diff: str) -> dict | None:
    try:
        f = normalize_fields(
            qtype,
            text=raw.text,
            options=raw.options,
            correct_option=raw.correct_option,
            model_answer=raw.model_answer,
            strict_mcq=True,
        )
    except QuestionInvalid:
        return None
    excerpt = (raw.source_excerpt or "").strip()[:300] or None
    f.update(
        type=qtype,
        explanation=(raw.explanation or "").strip()[:4000] or None,
        difficulty=normalize_difficulty(raw.difficulty, default_diff),
        marks=marks,
        topic=(raw.topic or "").strip()[:200] or None,
        source_excerpt=excerpt,
        grounded=is_grounded(excerpt, norm_context),
    )
    return f


def _existing_counts(db: Session, exam_id: int) -> dict[str, int]:
    rows = db.execute(select(Question.type, func.count()).where(Question.exam_id == exam_id).group_by(Question.type)).all()
    return {t: n for t, n in rows}


def _resequence(db: Session, exam_id: int) -> None:
    qs = list(db.scalars(select(Question).where(Question.exam_id == exam_id)))
    qs.sort(key=lambda q: (TYPE_ORDER.index(q.type) if q.type in TYPE_ORDER else 99, q.position, q.id))
    for i, q in enumerate(qs, start=1):
        q.position = i


def run_generation(exam_id: int, mode: str = "all") -> None:
    s = get_settings()
    with SessionLocal() as db:
        exam = db.get(Exam, exam_id)
        if exam is None or exam.status != ExamStatus.DRAFT:
            return
        exam.generation_status = GenStatus.RUNNING
        exam.generation_error = None
        exam.generation_warning = None
        if mode == "all":
            db.execute(delete(Question).where(Question.exam_id == exam.id))
        db.commit()
        try:
            cfg = ExamConfig.model_validate(exam.config)
            provider = get_ai_provider()
            context = build_context(db, cfg.material_ids, cfg.topics, provider)
            norm_context = _norm(context)
            existing = _existing_counts(db, exam.id)
            next_pos = (db.scalar(select(func.max(Question.position)).where(Question.exam_id == exam.id)) or 0) + 1
            asked_stems = [q.text[:100] for q in db.scalars(select(Question).where(Question.exam_id == exam.id))]
            seen = {_norm(q.text) for q in db.scalars(select(Question).where(Question.exam_id == exam.id))}
            shortfalls: list[str] = []
            ungrounded = 0

            for qtype in TYPE_ORDER:
                target = getattr(cfg.counts, qtype)
                need = target - existing.get(qtype, 0)
                if need <= 0:
                    continue
                diffs = difficulty_sequence(need, cfg.difficulty.model_dump(), seed=exam.id * 100 + TYPE_ORDER.index(qtype))
                marks = getattr(cfg.marks, qtype)
                calls_left = math.ceil(need / s.gen_batch_size) + 2
                made = 0
                while made < need and calls_left > 0:
                    calls_left -= 1
                    batch_n = min(need - made, s.gen_batch_size)
                    plan: dict[str, int] = {}
                    for d in diffs[made : made + batch_n]:
                        plan[d] = plan.get(d, 0) + 1
                    raws = provider.generate_questions(
                        GenerationRequest(
                            context=context,
                            qtype=qtype,
                            count=batch_n,
                            difficulty_plan=plan,
                            topics=cfg.topics,
                            avoid=asked_stems[-40:],
                            viva=exam.kind == "viva",
                        )
                    )
                    for raw in raws:
                        if made >= need:
                            break
                        default_diff = diffs[made] if made < len(diffs) else "medium"
                        f = _to_question_fields(raw, qtype, norm_context, marks, default_diff)
                        if f is None or _norm(f["text"]) in seen:
                            continue
                        seen.add(_norm(f["text"]))
                        asked_stems.append(f["text"][:100])
                        db.add(Question(exam_id=exam.id, position=next_pos, **f))
                        next_pos += 1
                        made += 1
                        ungrounded += 0 if f["grounded"] else 1
                    db.commit()  # keep progress if a later batch fails
                if made < need:
                    shortfalls.append(f"{made} of {need} {TYPE_LABEL[qtype]}")

            _resequence(db, exam.id)
            warnings = []
            if shortfalls:
                warnings.append("Could not generate all questions: only " + ", ".join(shortfalls) + ". Add or regenerate the rest.")
            total_ungrounded = db.scalar(
                select(func.count()).select_from(Question).where(Question.exam_id == exam.id, Question.grounded.is_(False))
            )
            if total_ungrounded:
                warnings.append(f"{total_ungrounded} question(s) could not be matched to the source text. Review them carefully.")
            exam.generation_warning = " ".join(warnings) or None
            exam.generation_status = GenStatus.DONE
            db.commit()
        except (AIError, GenerationError) as exc:
            db.rollback()
            exam = db.get(Exam, exam_id)
            done = db.scalar(select(func.count()).select_from(Question).where(Question.exam_id == exam_id)) or 0
            exam.generation_status = GenStatus.FAILED
            exam.generation_error = str(exc) + (f" ({done} question(s) were saved; use 'Generate missing' to continue.)" if done else "")
            db.commit()
        except Exception:
            log.exception("Unexpected error generating exam %s", exam_id)
            db.rollback()
            exam = db.get(Exam, exam_id)
            exam.generation_status = GenStatus.FAILED
            exam.generation_error = "Unexpected error during generation. Check the server logs."
            db.commit()


def regenerate_single(db: Session, exam: Exam, question: Question) -> None:
    """Replace one question with a fresh AI-generated one of the same type. Raises GenerationError/AIError."""
    cfg = ExamConfig.model_validate(exam.config)
    provider = get_ai_provider()
    context = build_context(db, cfg.material_ids, cfg.topics, provider)
    norm_context = _norm(context)
    others = [q for q in exam.questions if q.id != question.id]
    seen = {_norm(q.text) for q in others}
    for _ in range(2):
        raws = provider.generate_questions(
            GenerationRequest(
                context=context,
                qtype=question.type,
                count=1,
                difficulty_plan={question.difficulty: 1},
                topics=cfg.topics,
                avoid=[q.text[:100] for q in others[-40:]] + [question.text[:100]],
                viva=exam.kind == "viva",
            )
        )
        for raw in raws:
            f = _to_question_fields(raw, question.type, norm_context, question.marks, question.difficulty)
            if f and _norm(f["text"]) not in seen and _norm(f["text"]) != _norm(question.text):
                f.pop("type")
                f["marks"] = question.marks
                for k, v in f.items():
                    setattr(question, k, v)
                db.commit()
                return
    raise GenerationError("The AI did not return a usable replacement. Try again.")
