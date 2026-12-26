from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import require_admin
from app.models import Batch, User
from app.schemas import BatchIn, BatchOut

router = APIRouter(prefix="/api/admin/batches", tags=["admin: batches"], dependencies=[Depends(require_admin)])


def _count(db: Session, batch_id: int) -> int:
    return db.scalar(select(func.count()).select_from(User).where(User.batch_id == batch_id)) or 0


def _name_taken(db: Session, name: str, exclude_id: int | None = None) -> bool:
    q = select(Batch.id).where(func.lower(Batch.name) == name.lower())
    if exclude_id is not None:
        q = q.where(Batch.id != exclude_id)
    return db.scalar(q) is not None


@router.get("", response_model=list[BatchOut])
def list_batches(db: Session = Depends(get_db)):
    counts = dict(db.execute(select(User.batch_id, func.count()).where(User.batch_id.is_not(None)).group_by(User.batch_id)).all())
    batches = db.scalars(select(Batch).order_by(Batch.name)).all()
    return [BatchOut(id=b.id, name=b.name, student_count=counts.get(b.id, 0)) for b in batches]


@router.post("", response_model=BatchOut, status_code=status.HTTP_201_CREATED)
def create_batch(data: BatchIn, db: Session = Depends(get_db)):
    if _name_taken(db, data.name):
        raise HTTPException(status.HTTP_409_CONFLICT, "Batch name already exists")
    batch = Batch(name=data.name)
    db.add(batch)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status.HTTP_409_CONFLICT, "Batch name already exists")
    return BatchOut(id=batch.id, name=batch.name, student_count=0)


@router.patch("/{batch_id}", response_model=BatchOut)
def rename_batch(batch_id: int, data: BatchIn, db: Session = Depends(get_db)):
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Batch not found")
    if _name_taken(db, data.name, exclude_id=batch_id):
        raise HTTPException(status.HTTP_409_CONFLICT, "Batch name already exists")
    batch.name = data.name
    db.commit()
    return BatchOut(id=batch.id, name=batch.name, student_count=_count(db, batch.id))


@router.delete("/{batch_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_batch(batch_id: int, db: Session = Depends(get_db)):
    batch = db.get(Batch, batch_id)
    if batch is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Batch not found")
    if _count(db, batch_id) > 0:
        raise HTTPException(status.HTTP_409_CONFLICT, "Batch still has students; move or remove them first")
    db.delete(batch)
    db.commit()
