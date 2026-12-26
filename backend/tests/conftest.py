import os

# Default: in-memory SQLite. Set TEST_DATABASE_URL to run the whole suite against PostgreSQL.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ["SECRET_KEY"] = "test-secret-key-that-is-definitely-longer-than-32-chars"
os.environ["BCRYPT_ROUNDS"] = "4"
os.environ["ADMIN_EMAIL"] = "admin@test.com"
os.environ["ADMIN_PASSWORD"] = "AdminPass123"
os.environ["JOB_MODE"] = "manual"
os.environ["AI_PROVIDER"] = "fake"
os.environ["UPLOAD_DIR"] = "/tmp/ljp-test-uploads"

import pytest
from fastapi.testclient import TestClient

from app.database import Base, SessionLocal, engine
from app.main import app
from app.models import Role, User
from app import jobs
from app.ai import set_ai_provider
from app.ai.fake import FakeProvider
from app.security import hash_password, login_throttle

ADMIN_EMAIL = "admin@test.com"
ADMIN_PASSWORD = "AdminPass123"


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    login_throttle.clear_all()
    jobs.PENDING.clear()
    set_ai_provider(None)
    yield
    set_ai_provider(None)


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture
def make_user(db):
    def _make(email, password="Password123", role=Role.STUDENT, active=True, name="Test User", batch_id=None):
        u = User(
            email=email,
            full_name=name,
            role=role,
            password_hash=hash_password(password),
            is_active=active,
            batch_id=batch_id,
        )
        db.add(u)
        db.commit()
        return u

    return _make


@pytest.fixture
def anon():
    return TestClient(app)


@pytest.fixture
def admin(make_user):
    make_user(ADMIN_EMAIL, ADMIN_PASSWORD, role=Role.ADMIN, name="Admin")
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": ADMIN_EMAIL, "password": ADMIN_PASSWORD})
    assert r.status_code == 200
    return c


@pytest.fixture
def student_client(make_user):
    make_user("stud@test.com", "StudentPass1")
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"email": "stud@test.com", "password": "StudentPass1"})
    assert r.status_code == 200
    return c


@pytest.fixture
def fake_ai():
    p = FakeProvider()
    set_ai_provider(p)
    return p
