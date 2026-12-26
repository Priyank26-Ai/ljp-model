from celery import Celery

from app.config import get_settings

s = get_settings()
celery_app = Celery("ljp", broker=s.redis_url)
celery_app.conf.update(
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=1800,
    broker_connection_retry_on_startup=True,
    task_serializer="json",
    accept_content=["json"],
    beat_schedule={
        "purge-snapshots": {"task": "purge_snapshots", "schedule": 6 * 3600.0},"expire-attempts": {"task": "expire_attempts", "schedule": 60.0}},
)


@celery_app.task(name="process_material")
def process_material_task(material_id: int):
    from app.services.materials import process_material

    process_material(material_id)


@celery_app.task(name="generate_exam")
def generate_exam_task(exam_id: int, mode: str = "all"):
    from app.services.generation import run_generation

    run_generation(exam_id, mode)


@celery_app.task(name="grade_viva")
def grade_viva_task(attempt_id: int):
    from app.services.viva import grade_attempt

    grade_attempt(attempt_id)


@celery_app.task(name="expire_attempts")
def expire_attempts_task():
    """Submit attempts whose students vanished after the deadline."""
    from app.database import SessionLocal
    from app.services.attempts import expire_overdue

    with SessionLocal() as db:
        return expire_overdue(db)


@celery_app.task(name="purge_snapshots")
def purge_snapshots_task():
    """Delete webcam snapshots older than the retention period."""
    from app.database import SessionLocal
    from app.services.proctoring import purge_old_snapshots

    with SessionLocal() as db:
        return purge_old_snapshots(db)
