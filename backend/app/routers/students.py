import csv
import io

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status
from pydantic import EmailStr, TypeAdapter, ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, joinedload

from app.config import get_settings
from app.database import get_db
from app.deps import require_admin
from app.models import Batch, Role, User
from app.schemas import (
    PASSWORD_MAX,
    PASSWORD_MIN,
    ImportCreatedRow,
    ImportResult,
    ImportSkippedRow,
    PasswordReset,
    StudentCreate,
    StudentCreated,
    StudentList,
    StudentUpdate,
    UserOut,
)
from app.security import generate_temp_password, hash_password, hash_passwords
from app.serializers import user_out

router = APIRouter(prefix="/api/admin/students", tags=["admin: students"], dependencies=[Depends(require_admin)])

_email_adapter = TypeAdapter(EmailStr)


def _get_student(db: Session, student_id: int) -> User:
    user = db.scalar(
        select(User)
        .options(joinedload(User.batch))
        .where(User.id == student_id, User.role == Role.STUDENT)
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Student not found")
    return user


@router.get("", response_model=StudentList)
def list_students(
    search: str | None = Query(default=None, max_length=100),
    batch_id: int | None = None,
    is_active: bool | None = None,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
):
    conditions = [User.role == Role.STUDENT]
    if search:
        like = f"%{search.strip().lower()}%"
        conditions.append(or_(func.lower(User.email).like(like), func.lower(User.full_name).like(like)))
    if batch_id is not None:
        conditions.append(User.batch_id == batch_id)
    if is_active is not None:
        conditions.append(User.is_active == is_active)
    total = db.scalar(select(func.count()).select_from(User).where(*conditions)) or 0
    rows = db.scalars(
        select(User)
        .options(joinedload(User.batch))
        .where(*conditions)
        .order_by(User.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return StudentList(items=[user_out(u) for u in rows], total=total, page=page, page_size=page_size)


@router.post("", response_model=StudentCreated, status_code=status.HTTP_201_CREATED)
def create_student(data: StudentCreate, db: Session = Depends(get_db)):
    if data.batch_id is not None and db.get(Batch, data.batch_id) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Batch does not exist")
    if db.scalar(select(User.id).where(User.email == data.email)):
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    temp = None
    password = data.password
    if password is None:
        password = temp = generate_temp_password()
    user = User(
        email=data.email,
        full_name=data.full_name,
        role=Role.STUDENT,
        password_hash=hash_password(password),
        must_change_password=True,
        batch_id=data.batch_id,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "A user with this email already exists")
    return StudentCreated(student=user_out(_get_student(db, user.id)), temp_password=temp)


@router.post("/import", response_model=ImportResult)
async def import_students(file: UploadFile = File(...), db: Session = Depends(get_db)):
    """CSV columns: email, full_name (required); batch, password (optional)."""
    s = get_settings()
    raw = await file.read(s.max_import_bytes + 1)
    if len(raw) > s.max_import_bytes:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "CSV file is too large")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "CSV must be UTF-8 encoded")
    reader = csv.DictReader(io.StringIO(text))
    fields = {(f or "").strip().lower() for f in (reader.fieldnames or [])}
    if not {"email", "full_name"} <= fields:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "CSV must have 'email' and 'full_name' columns")
    rows = []
    for i, r in enumerate(reader, start=2):
        rows.append((i, {(k or "").strip().lower(): (v or "").strip() for k, v in r.items() if k}))
    if len(rows) > s.max_import_rows:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"Too many rows (max {s.max_import_rows} per import)"
        )

    existing = set(db.scalars(select(User.email)).all())
    batches = {b.name.lower(): b for b in db.scalars(select(Batch)).all()}
    seen: set[str] = set()
    skipped: list[ImportSkippedRow] = []
    pending: list[dict] = []

    for line, r in rows:
        raw_email = r.get("email", "")
        try:
            email = _email_adapter.validate_python(raw_email).lower()
        except ValidationError:
            skipped.append(ImportSkippedRow(row=line, email=raw_email, reason="Invalid email"))
            continue
        name = r.get("full_name", "")
        if not name or len(name) > 200:
            skipped.append(ImportSkippedRow(row=line, email=email, reason="Missing or too long full_name"))
            continue
        if email in existing or email in seen:
            skipped.append(ImportSkippedRow(row=line, email=email, reason="Email already exists"))
            continue
        pw = r.get("password") or ""
        generated = False
        if pw and not (PASSWORD_MIN <= len(pw) <= PASSWORD_MAX):
            skipped.append(
                ImportSkippedRow(row=line, email=email, reason=f"Password must be {PASSWORD_MIN}-{PASSWORD_MAX} characters")
            )
            continue
        if not pw:
            pw, generated = generate_temp_password(), True
        batch_name = r.get("batch", "")
        if len(batch_name) > 100:
            skipped.append(ImportSkippedRow(row=line, email=email, reason="Batch name too long"))
            continue
        seen.add(email)
        pending.append(
            {"row": line, "email": email, "name": name, "password": pw, "generated": generated, "batch": batch_name}
        )

    hashes = hash_passwords([p["password"] for p in pending])
    created: list[ImportCreatedRow] = []
    for p, h in zip(pending, hashes):
        batch = None
        if p["batch"]:
            batch = batches.get(p["batch"].lower())
            if batch is None:
                batch = Batch(name=p["batch"])
                db.add(batch)
                db.flush()
                batches[p["batch"].lower()] = batch
        db.add(
            User(
                email=p["email"],
                full_name=p["name"],
                role=Role.STUDENT,
                password_hash=h,
                must_change_password=True,
                batch_id=batch.id if batch else None,
            )
        )
        created.append(
            ImportCreatedRow(
                row=p["row"],
                email=p["email"],
                full_name=p["name"],
                temp_password=p["password"] if p["generated"] else None,
            )
        )
    db.commit()
    return ImportResult(created=created, skipped=skipped)


@router.get("/{student_id}", response_model=UserOut)
def get_student(student_id: int, db: Session = Depends(get_db)):
    return user_out(_get_student(db, student_id))


@router.patch("/{student_id}", response_model=UserOut)
def update_student(student_id: int, data: StudentUpdate, db: Session = Depends(get_db)):
    user = _get_student(db, student_id)
    if data.full_name is not None:
        name = data.full_name.strip()
        if not name:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "full_name must not be blank")
        user.full_name = name
    if data.clear_batch:
        user.batch_id = None
    elif data.batch_id is not None:
        if db.get(Batch, data.batch_id) is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, "Batch does not exist")
        user.batch_id = data.batch_id
    if data.is_active is not None:
        user.is_active = data.is_active
    db.commit()
    return user_out(_get_student(db, student_id))


@router.delete("/{student_id}", status_code=status.HTTP_204_NO_CONTENT)
def deactivate_student(student_id: int, db: Session = Depends(get_db)):
    """Soft delete: deactivates the account so past exam results stay intact."""
    user = _get_student(db, student_id)
    user.is_active = False
    db.commit()


@router.post("/{student_id}/reset-password", response_model=PasswordReset)
def reset_password(student_id: int, db: Session = Depends(get_db)):
    user = _get_student(db, student_id)
    temp = generate_temp_password()
    user.password_hash = hash_password(temp)
    user.must_change_password = True
    db.commit()
    return PasswordReset(temp_password=temp)
