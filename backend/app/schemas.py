from datetime import datetime

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

PASSWORD_MIN, PASSWORD_MAX = 8, 72


def _norm_email(v: str) -> str:
    return v.strip().lower()


class LoginIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=PASSWORD_MAX)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return _norm_email(v)


class ChangePasswordIn(BaseModel):
    current_password: str = Field(min_length=1, max_length=PASSWORD_MAX)
    new_password: str = Field(min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    role: str
    is_active: bool
    must_change_password: bool
    batch_id: int | None
    batch_name: str | None = None
    created_at: datetime


class LoginOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class StudentCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    batch_id: int | None = None
    password: str | None = Field(default=None, min_length=PASSWORD_MIN, max_length=PASSWORD_MAX)

    @field_validator("email")
    @classmethod
    def _lower(cls, v: str) -> str:
        return _norm_email(v)

    @field_validator("full_name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("full_name must not be blank")
        return v


class StudentUpdate(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=200)
    batch_id: int | None = None
    clear_batch: bool = False
    is_active: bool | None = None


class StudentCreated(BaseModel):
    student: UserOut
    temp_password: str | None = None


class PasswordReset(BaseModel):
    temp_password: str


class StudentList(BaseModel):
    items: list[UserOut]
    total: int
    page: int
    page_size: int


class BatchIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)

    @field_validator("name")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("name must not be blank")
        return v


class BatchOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    student_count: int = 0


class ImportCreatedRow(BaseModel):
    row: int
    email: str
    full_name: str
    temp_password: str | None = None


class ImportSkippedRow(BaseModel):
    row: int
    email: str
    reason: str


class ImportResult(BaseModel):
    created: list[ImportCreatedRow]
    skipped: list[ImportSkippedRow]
