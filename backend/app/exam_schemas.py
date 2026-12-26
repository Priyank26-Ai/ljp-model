from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.config import get_settings
from app.models import QuestionType

PROCTORING_MODES = ("off", "basic", "strict")


class Counts(BaseModel):
    mcq: int = Field(default=0, ge=0, le=100)
    true_false: int = Field(default=0, ge=0, le=100)
    short: int = Field(default=0, ge=0, le=100)
    long: int = Field(default=0, ge=0, le=100)

    def total(self) -> int:
        return self.mcq + self.true_false + self.short + self.long


class Difficulty(BaseModel):
    easy: int = Field(default=30, ge=0, le=100)
    medium: int = Field(default=50, ge=0, le=100)
    hard: int = Field(default=20, ge=0, le=100)

    @model_validator(mode="after")
    def _sum(self):
        if self.easy + self.medium + self.hard != 100:
            raise ValueError("Difficulty percentages must add up to 100")
        return self


class Marks(BaseModel):
    mcq: float = Field(default=1, gt=0, le=100)
    true_false: float = Field(default=1, gt=0, le=100)
    short: float = Field(default=3, gt=0, le=100)
    long: float = Field(default=5, gt=0, le=100)


class VivaSettings(BaseModel):
    max_followups: int = Field(default=1, ge=0, le=3, description="Follow-up questions the AI may ask per main question")
    allow_voice: bool = True


class ExamConfig(BaseModel):
    viva: VivaSettings | None = None
    material_ids: list[int] = Field(min_length=1, max_length=20)
    topics: str | None = Field(default=None, max_length=500)
    counts: Counts
    difficulty: Difficulty = Difficulty()
    marks: Marks = Marks()

    @field_validator("material_ids")
    @classmethod
    def _unique(cls, v: list[int]) -> list[int]:
        return list(dict.fromkeys(v))

    @field_validator("topics")
    @classmethod
    def _topics(cls, v: str | None) -> str | None:
        v = (v or "").strip()
        return v or None

    @model_validator(mode="after")
    def _total(self):
        total = self.counts.total()
        if total < 1:
            raise ValueError("Choose at least one question")
        if total > get_settings().max_questions_per_exam:
            raise ValueError(f"At most {get_settings().max_questions_per_exam} questions per exam")
        return self


class ExamCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    duration_minutes: int = Field(default=60, ge=1, le=600)
    negative_marking: float = Field(default=0, ge=0, le=1, description="Fraction of a question's marks deducted for a wrong MCQ/TF answer")
    kind: str = "written"
    proctoring_mode: str = "off"
    max_violations: int = Field(default=5, ge=0, le=50, description="Auto-submit after this many counted violations (0 = never)")
    config: ExamConfig

    @field_validator("title")
    @classmethod
    def _title(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("title must not be blank")
        return v

    @field_validator("proctoring_mode")
    @classmethod
    def _proc(cls, v: str) -> str:
        if v not in PROCTORING_MODES:
            raise ValueError(f"proctoring_mode must be one of {PROCTORING_MODES}")
        return v

    @model_validator(mode="after")
    def _kind(self):
        if self.kind not in ("written", "viva"):
            raise ValueError("kind must be 'written' or 'viva'")
        if self.kind == "viva":
            c = self.config.counts
            if c.mcq or c.true_false:
                raise ValueError("A viva has only conceptual (short) and practical (long) questions")
            if self.config.viva is None:
                self.config.viva = VivaSettings()
            self.negative_marking = 0
        else:
            self.config.viva = None
        return self


class ExamUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    duration_minutes: int | None = Field(default=None, ge=1, le=600)
    negative_marking: float | None = Field(default=None, ge=0, le=1)
    proctoring_mode: str | None = None
    max_violations: int | None = Field(default=None, ge=0, le=50)

    @field_validator("proctoring_mode")
    @classmethod
    def _proc(cls, v: str | None) -> str | None:
        if v is not None and v not in PROCTORING_MODES:
            raise ValueError(f"proctoring_mode must be one of {PROCTORING_MODES}")
        return v


class RegenerateIn(BaseModel):
    mode: str = "all"  # "all" replaces every question, "missing" only fills the gap

    @field_validator("mode")
    @classmethod
    def _mode(cls, v: str) -> str:
        if v not in ("all", "missing"):
            raise ValueError("mode must be 'all' or 'missing'")
        return v


class QuestionIn(BaseModel):
    type: str
    text: str
    options: list[str] | None = None
    correct_option: int | None = None
    model_answer: str | None = None
    explanation: str | None = Field(default=None, max_length=4000)
    difficulty: str = "medium"
    marks: float = Field(default=1, gt=0, le=100)
    topic: str | None = Field(default=None, max_length=200)

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        if v not in QuestionType.ALL:
            raise ValueError(f"type must be one of {QuestionType.ALL}")
        return v

    @field_validator("difficulty")
    @classmethod
    def _diff(cls, v: str) -> str:
        if v not in ("easy", "medium", "hard"):
            raise ValueError("difficulty must be easy, medium or hard")
        return v


class QuestionPatch(BaseModel):
    text: str | None = None
    options: list[str] | None = None
    correct_option: int | None = None
    model_answer: str | None = None
    explanation: str | None = Field(default=None, max_length=4000)
    difficulty: str | None = None
    marks: float | None = Field(default=None, gt=0, le=100)
    topic: str | None = Field(default=None, max_length=200)

    @field_validator("difficulty")
    @classmethod
    def _diff(cls, v: str | None) -> str | None:
        if v is not None and v not in ("easy", "medium", "hard"):
            raise ValueError("difficulty must be easy, medium or hard")
        return v


class QuestionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    position: int
    type: str
    text: str
    options: list[str] | None
    correct_option: int | None
    model_answer: str | None
    explanation: str | None
    difficulty: str
    marks: float
    topic: str | None
    source_excerpt: str | None
    grounded: bool


class ExamListItem(BaseModel):
    id: int
    kind: str = "written"
    title: str
    status: str
    generation_status: str
    question_count: int
    total_marks: float
    duration_minutes: int
    created_at: datetime


class ExamOut(BaseModel):
    id: int
    kind: str = "written"
    title: str
    description: str | None
    status: str
    duration_minutes: int
    negative_marking: float
    proctoring_mode: str
    max_violations: int
    config: dict
    generation_status: str
    generation_error: str | None
    generation_warning: str | None
    total_marks: float
    created_at: datetime
    published_at: datetime | None
    questions: list[QuestionOut]


class MaterialOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    source_type: str
    original_filename: str | None
    kind: str | None
    size_bytes: int
    status: str
    error: str | None
    char_count: int
    chunk_count: int
    created_at: datetime


class MaterialDetail(MaterialOut):
    preview: str


class MaterialTextIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    text: str = Field(min_length=50, max_length=2_000_000)
