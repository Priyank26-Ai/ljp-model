from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.config import get_settings
from app.database import SessionLocal
from app.routers import proctoring as proctoring_router
from app.routers import assignments, auth, batches, exams, materials, results, student, students, viva
from app.seed import seed_admin


@asynccontextmanager
async def lifespan(app: FastAPI):
    with SessionLocal() as db:
        seed_admin(db)
    yield


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="LJP Exam Platform API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=s.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(auth.router)
    app.include_router(students.router)
    app.include_router(batches.router)
    app.include_router(materials.router)
    app.include_router(exams.router)
    app.include_router(assignments.router)
    app.include_router(proctoring_router.router)
    app.include_router(results.router)
    app.include_router(viva.router)
    app.include_router(student.router)

    @app.get("/api/health", tags=["health"])
    def health():
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        return {"status": "ok"}

    return app


app = create_app()
