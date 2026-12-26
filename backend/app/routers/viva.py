"""Student side of the AI viva. Students only ever see their own conversation: no key points, scores or feedback."""
import time

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import require_student
from app.models import AttemptStatus, Exam, User
from app.routers.student import _assigned
from app.services import attempts as svc
from app.services import viva
from app.ai import get_ai_provider
from app.ai.base import AIError
from app.student_schemas import StartIn, TranscribeOut, VivaAnswerIn, VivaState

router = APIRouter(prefix="/api/student/viva", tags=["student: viva"])


def _viva_exam(db: Session, exam_id: int, user: User):
    exam, asg = _assigned(db, exam_id, user)
    if exam.kind != "viva":
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Exam not found")
    return exam, asg


def _state(db: Session, exam: Exam, attempt) -> VivaState:
    at = svc.now()
    turns = viva.load_turns(db, attempt.id)
    cur = viva.current_state(exam, attempt, turns)
    submitted = attempt.status == AttemptStatus.SUBMITTED
    return VivaState(
        exam_id=exam.id,
        title=exam.title,
        description=exam.description,
        status=attempt.status,
        submit_reason=attempt.submit_reason,
        duration_minutes=exam.duration_minutes,
        seconds_remaining=0 if submitted else svc.seconds_left(attempt, at),
        server_time=at,
        max_answer_chars=viva.MAX_ANSWER_CHARS,
        voice_engine="server" if getattr(get_ai_provider(), "supports_audio", True) else "browser",
        proctoring_mode=exam.proctoring_mode,
        max_violations=exam.max_violations,
        violation_count=attempt.violation_count,
        snapshot_interval_seconds=get_settings().snapshot_interval_seconds,
        **cur,
    )


@router.post("/{exam_id}/start", response_model=VivaState)
def start(exam_id: int, data: StartIn | None = None, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, asg = _viva_exam(db, exam_id, user)
    attempt = svc.start_attempt(db, exam, user.id, asg, camera_consent=bool(data and data.camera_consent))
    if attempt.status == AttemptStatus.IN_PROGRESS:
        viva.ensure_first_question(db, exam, attempt)
    return _state(db, exam, attempt)


@router.get("/{exam_id}", response_model=VivaState)
def state(exam_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _viva_exam(db, exam_id, user)
    attempt = svc.get_attempt(db, exam.id, user.id)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this viva")
    svc.expire_if_overdue(db, attempt)
    return _state(db, exam, attempt)


@router.post("/{exam_id}/answer", response_model=VivaState)
def answer(exam_id: int, data: VivaAnswerIn, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _viva_exam(db, exam_id, user)
    attempt = svc.get_attempt(db, exam.id, user.id)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this viva")
    viva.submit_answer(db, exam, attempt.id, user.id, data.text, data.via)
    attempt = svc.get_attempt(db, exam.id, user.id)
    return _state(db, exam, attempt)


@router.post("/{exam_id}/finish", response_model=VivaState)
def finish(exam_id: int, user: User = Depends(require_student), db: Session = Depends(get_db)):
    exam, _ = _viva_exam(db, exam_id, user)
    attempt = svc.get_attempt(db, exam.id, user.id, lock=True)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this viva")
    if attempt.status == AttemptStatus.IN_PROGRESS:
        late = svc.now() > svc.aware(attempt.deadline_at)
        svc.finalize(db, attempt, "timeout" if late else "student")
    return _state(db, exam, attempt)


# ------------------------------------------------------------------ voice answers
_LAST_TRANSCRIBE: dict[int, float] = {}  # attempt id -> monotonic time of the last request (per worker)


def sniff_audio(data: bytes) -> str | None:
    """Return a mime type if the bytes really look like webm/ogg/mp4/wav/mp3 audio, else None."""
    if data[:4] == b"\x1a\x45\xdf\xa3":
        return "audio/webm"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[4:8] == b"ftyp":
        return "audio/mp4"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"):
        return "audio/mpeg"
    return None


@router.post("/{exam_id}/transcribe", response_model=TranscribeOut)
def transcribe(exam_id: int, audio: UploadFile = File(...), user: User = Depends(require_student), db: Session = Depends(get_db)):
    """Turn a recorded spoken answer into text. Nothing is stored: the student reviews the text and sends it as their answer."""
    exam, _ = _viva_exam(db, exam_id, user)
    if not viva.voice_allowed(exam):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Voice answers are turned off for this viva. Please type your answer.")
    attempt = svc.get_attempt(db, exam.id, user.id)
    if attempt is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You have not started this viva")
    svc.expire_if_overdue(db, attempt)
    if attempt.status != "in_progress":
        raise HTTPException(status.HTTP_409_CONFLICT, "This viva has already finished.")
    limit = get_settings().audio_max_bytes
    data = audio.file.read(limit + 1)  # sync endpoint: keeps the slow AI call off the event loop
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "That recording is too long. Keep each answer under about two minutes.")
    if len(data) < 500:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "The recording was empty. Please try again.")
    mime = sniff_audio(data)
    if mime is None:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Unsupported audio format.")
    now = time.monotonic()
    last = _LAST_TRANSCRIBE.get(attempt.id)
    if last is not None and now - last < get_settings().audio_min_interval_seconds:
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Please wait a moment before recording again.")
    _LAST_TRANSCRIBE[attempt.id] = now
    db.rollback()  # release the DB connection during the AI call
    try:
        text = get_ai_provider().transcribe_audio(data, mime)
    except AIError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"{exc} You can type your answer instead.") from exc
    text = (text or "").strip()[: viva.MAX_ANSWER_CHARS]
    if not text:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "We could not hear any speech. Please try again or type your answer.")
    if len(_LAST_TRANSCRIBE) > 5000:  # keep the per-worker map bounded
        _LAST_TRANSCRIBE.clear()
    return TranscribeOut(text=text)
