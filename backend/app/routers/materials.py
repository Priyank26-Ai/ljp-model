from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import jobs
from app.config import get_settings
from app.database import get_db
from app.deps import require_admin
from app.exam_schemas import MaterialDetail, MaterialOut, MaterialTextIn
from app.extraction import ExtractionError
from app.models import Material, MaterialStatus, User
from app.services import materials as svc

router = APIRouter(prefix="/api/admin/materials", tags=["admin: materials"])


def _get(db: Session, material_id: int) -> Material:
    m = db.get(Material, material_id)
    if m is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Material not found")
    return m


def _queue(db: Session, m: Material) -> None:
    try:
        jobs.enqueue("process_material", m.id)
    except jobs.JobQueueError as exc:
        m.status = MaterialStatus.FAILED
        m.error = str(exc)
        db.commit()
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc))


@router.post("", response_model=MaterialOut, status_code=status.HTTP_201_CREATED)
async def upload_material(
    file: UploadFile = File(...),
    title: str | None = Form(default=None, max_length=200),
    admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    limit = get_settings().max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, f"File is too large (max {limit // 1_000_000} MB)")
    try:
        m = svc.create_from_file(db, filename=file.filename or "upload", data=data, title=title, user_id=admin.id)
    except ExtractionError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))
    _queue(db, m)
    return m


@router.post("/text", response_model=MaterialOut, status_code=status.HTTP_201_CREATED)
def add_text_material(data: MaterialTextIn, admin: User = Depends(require_admin), db: Session = Depends(get_db)):
    m = svc.create_from_text(db, title=data.title, text=data.text, user_id=admin.id)
    _queue(db, m)
    return m


@router.get("", response_model=list[MaterialOut])
def list_materials(_: User = Depends(require_admin), db: Session = Depends(get_db)):
    return db.scalars(select(Material).order_by(Material.id.desc())).all()


@router.get("/{material_id}", response_model=MaterialDetail)
def get_material(material_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    m = _get(db, material_id)
    return MaterialDetail(**MaterialOut.model_validate(m).model_dump(), preview=(m.text or "")[:3000])


@router.post("/{material_id}/reprocess", response_model=MaterialOut, status_code=status.HTTP_202_ACCEPTED)
def reprocess(material_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    m = _get(db, material_id)
    if m.status == MaterialStatus.PROCESSING:
        raise HTTPException(status.HTTP_409_CONFLICT, "Material is already being processed")
    m.status = MaterialStatus.PENDING
    m.error = None
    db.commit()
    _queue(db, m)
    return m


@router.delete("/{material_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_material(material_id: int, _: User = Depends(require_admin), db: Session = Depends(get_db)):
    svc.delete_material(db, _get(db, material_id))
