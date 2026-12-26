from dataclasses import dataclass, field
from typing import Protocol

from pydantic import BaseModel


class AIError(Exception):
    """Raised when the AI provider fails after retries. Message is safe to show to admins."""


class RawQuestion(BaseModel):
    """Shape we ask the model to return (also used as the Gemini response schema)."""

    text: str
    options: list[str] | None = None
    correct_option: int | None = None
    model_answer: str | None = None
    explanation: str | None = None
    difficulty: str | None = None
    topic: str | None = None
    source_excerpt: str | None = None


@dataclass
class GenerationRequest:
    context: str
    qtype: str  # mcq | true_false | short | long
    count: int
    difficulty_plan: dict[str, int]  # e.g. {"easy": 2, "medium": 2, "hard": 1}
    topics: str | None = None
    avoid: list[str] = field(default_factory=list)  # stems of questions already generated
    viva: bool = False  # oral-exam style: short=conceptual, long=practical/scenario


class VivaFollowup(BaseModel):
    """The examiner's decision after a student's answer."""

    ask_followup: bool = False
    followup: str | None = None


class VivaGrade(BaseModel):
    score: float  # 0..marks (the server clamps it)
    feedback: str = ""


@dataclass
class VivaTurnView:
    role: str  # "ai" | "student"
    text: str


@dataclass
class VivaFollowupRequest:
    question: str
    key_points: str  # the admin-approved model answer / marking guide (never shown to the student)
    practical: bool
    transcript: list[VivaTurnView]  # this question only, ending with the student's latest answer
    followups_left: int


@dataclass
class VivaGradeRequest:
    question: str
    key_points: str
    practical: bool
    marks: float
    transcript: list[VivaTurnView]


class AIProvider(Protocol):
    def viva_followup(self, req: VivaFollowupRequest) -> VivaFollowup: ...

    def grade_viva(self, req: VivaGradeRequest) -> VivaGrade: ...

    def generate_questions(self, req: GenerationRequest) -> list[RawQuestion]: ...

    def embed(self, texts: list[str], *, is_query: bool = False) -> list[list[float]]: ...

    def transcribe_image(self, data: bytes, mime_type: str) -> str: ...

    def transcribe_audio(self, data: bytes, mime_type: str) -> str: ...
