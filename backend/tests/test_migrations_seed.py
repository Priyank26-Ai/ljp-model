import os
import tempfile

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from sqlalchemy import create_engine, select

from app.database import Base
from app.models import Role, User
from app.seed import seed_admin
from app.security import verify_password

BACKEND = os.path.dirname(os.path.dirname(__file__))


def test_migrations_match_models():
    with tempfile.TemporaryDirectory() as d:
        url = f"sqlite:///{d}/m.db"
        cfg = Config(os.path.join(BACKEND, "alembic.ini"))
        cfg.set_main_option("script_location", os.path.join(BACKEND, "alembic"))
        cfg.set_main_option("sqlalchemy.url", url)
        command.upgrade(cfg, "head")
        engine = create_engine(url)
        with engine.connect() as conn:
            diff = compare_metadata(MigrationContext.configure(conn), Base.metadata)
        assert diff == [], f"models and migrations differ: {diff}"
        command.downgrade(cfg, "base")


def test_seed_admin_creates_once(db):
    assert seed_admin(db) is True
    assert seed_admin(db) is False
    admin = db.scalar(select(User).where(User.email == "admin@test.com"))
    assert admin.role == Role.ADMIN and verify_password("AdminPass123", admin.password_hash)


def test_seed_rejects_placeholder_password(db, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "admin_password", "change_me_admin_password")
    with pytest.raises(RuntimeError):
        seed_admin(db)


def test_secret_key_validation():
    from pydantic import ValidationError

    from app.config import Settings

    with pytest.raises(ValidationError):
        Settings(secret_key="short")
    with pytest.raises(ValidationError):
        Settings(secret_key="change_me_to_a_long_random_string_at_least_32_chars")


def test_seed_admin_survives_a_concurrent_worker_creating_it_first(db, monkeypatch):
    from app.seed import seed_admin
    from app.models import User
    from sqlalchemy import select

    assert seed_admin(db) is True
    # simulate losing the race: the existence check says "missing" but the insert collides
    real_scalar = db.scalar
    monkeypatch.setattr(db, "scalar", lambda *a, **k: None)
    assert seed_admin(db) is False
    monkeypatch.setattr(db, "scalar", real_scalar)
    assert len(db.scalars(select(User).where(User.role == "admin")).all()) == 1
