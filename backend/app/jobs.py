"""Tiny job dispatcher. Production: Celery via Redis. Dev without Redis: 'thread'. Tests: 'manual' (queue until drain())."""
import logging
import threading
from typing import Callable

from app.config import get_settings

log = logging.getLogger(__name__)

PENDING: list[tuple[str, tuple]] = []


class JobQueueError(Exception):
    pass


def _registry() -> dict[str, Callable]:
    from app.services import generation, materials, viva

    return {
        "process_material": materials.process_material,
        "generate_exam": generation.run_generation,
        "grade_viva": viva.grade_attempt,
    }


def enqueue(task: str, *args) -> None:
    if get_settings().job_mode == "manual":
        PENDING.append((task, args))
        return
    if get_settings().job_mode == "thread":
        fn = _registry()[task]
        threading.Thread(target=fn, args=args, daemon=True).start()
        return
    try:
        from app.worker import celery_app

        celery_app.send_task(task, args=list(args))
    except Exception as exc:
        log.exception("Failed to enqueue %s", task)
        raise JobQueueError("Could not queue the background job. Is Redis running?") from exc


def drain() -> int:
    """Run all queued jobs synchronously (manual mode only). Returns how many ran."""
    ran = 0
    registry = _registry()
    while PENDING:
        task, args = PENDING.pop(0)
        registry[task](*args)
        ran += 1
    return ran
