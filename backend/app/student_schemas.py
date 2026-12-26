"""What students may see. Deliberately has NO fields for correct answers, explanations or scores."""
from datetime import datetime

from pydantic import BaseModel, Field


class StudentOption(BaseModel):
    id: int  # original option index; the order in the list is this student's shuffled order
    text: str


class StudentQuestion(BaseModel):
    id: int
    number: int
    type: str
    text: str
    marks: float
    options: list[StudentOption] | None


class SavedAnswer(BaseModel):
    question_id: int
    selected_option: int | None = None
    text_answer: str | None = None


class AttemptView(BaseModel):
    exam_id: int
    title: str
    description: str | None
    duration_minutes: int
    negative_marking: float
    proctoring_mode: str
    max_violations: int
    violation_count: int
    snapshot_interval_seconds: int
    status: str
    started_at: datetime
    deadline_at: datetime
    server_time: datetime
    seconds_remaining: int
    total_questions: int
    questions: list[StudentQuestion]
    answers: list[SavedAnswer]


class StudentExamItem(BaseModel):
    id: int
    kind: str = "written"
    title: str
    description: str | None
    duration_minutes: int
    question_count: int
    total_marks: float
    proctoring_mode: str
    max_violations: int
    state: str  # upcoming | available | in_progress | submitted | missed
    available_from: datetime | None
    available_until: datetime | None
    seconds_remaining: int | None


class AnswerIn(BaseModel):
    question_id: int
    selected_option: int | None = None
    text_answer: str | None = Field(default=None, max_length=10000)


class SaveAnswersIn(BaseModel):
    answers: list[AnswerIn] = Field(max_length=300)


class SaveAnswersOut(BaseModel):
    saved: int
    status: str
    seconds_remaining: int
    server_time: datetime


class SubmitOut(BaseModel):
    status: str


class StartIn(BaseModel):
    camera_consent: bool = False  # required for exams with strict (webcam) proctoring


class ViolationIn(BaseModel):
    type: str = Field(max_length=30)
    detail: str | None = Field(default=None, max_length=200)


class ViolationOut(BaseModel):
    counted: bool
    violation_count: int
    max_violations: int
    status: str  # in_progress | submitted (auto-submitted when the limit is reached)


class SnapshotOut(BaseModel):
    stored: bool


class VivaAnswerIn(BaseModel):
    text: str = Field(max_length=10000)
    via: str = "text"  # text | voice


class VivaMessage(BaseModel):
    role: str  # ai | student
    kind: str  # question | followup | answer
    text: str


class TranscribeOut(BaseModel):
    text: str


class VivaState(BaseModel):
    exam_id: int
    title: str
    description: str | None
    status: str  # in_progress | submitted
    submit_reason: str | None
    duration_minutes: int
    seconds_remaining: int
    server_time: datetime
    question_number: int
    total_questions: int
    question_kind: str | None  # conceptual | practical
    awaiting_answer: bool
    allow_voice: bool
    voice_engine: str  # server (AI transcribes the recording) | browser (the browser's own speech recognition)
    max_answer_chars: int
    messages: list[VivaMessage]
    proctoring_mode: str
    max_violations: int
    violation_count: int
    snapshot_interval_seconds: int
