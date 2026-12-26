from datetime import datetime, timedelta, timezone

import jwt

from app.config import get_settings
from app.models import Role


def login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


def test_login_success_sets_httponly_cookie(anon, make_user):
    make_user("a@x.com", "Password123")
    r = login(anon, "A@X.com", "Password123")  # email is case-insensitive
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["user"]["email"] == "a@x.com"
    assert "password" not in str(body).lower().replace("must_change_password", "")
    set_cookie = r.headers["set-cookie"].lower()
    assert "httponly" in set_cookie and "samesite=lax" in set_cookie


def test_login_wrong_password_and_unknown_user_same_error(anon, make_user):
    make_user("a@x.com", "Password123")
    r1 = login(anon, "a@x.com", "wrong")
    r2 = login(anon, "nobody@x.com", "whatever")
    assert r1.status_code == r2.status_code == 401
    assert r1.json() == r2.json()


def test_inactive_user_cannot_login(anon, make_user):
    make_user("a@x.com", "Password123", active=False)
    assert login(anon, "a@x.com", "Password123").status_code == 401


def test_lockout_after_repeated_failures(anon, make_user):
    make_user("a@x.com", "Password123")
    for _ in range(get_settings().login_max_attempts):
        assert login(anon, "a@x.com", "bad").status_code == 401
    assert login(anon, "a@x.com", "Password123").status_code == 429


def test_successful_login_resets_failures(anon, make_user):
    make_user("a@x.com", "Password123")
    for _ in range(get_settings().login_max_attempts - 1):
        login(anon, "a@x.com", "bad")
    assert login(anon, "a@x.com", "Password123").status_code == 200
    for _ in range(get_settings().login_max_attempts - 1):
        assert login(anon, "a@x.com", "bad").status_code == 401


def test_me_requires_auth(anon):
    assert anon.get("/api/auth/me").status_code == 401


def test_me_with_cookie_and_bearer(anon, make_user):
    make_user("a@x.com", "Password123")
    token = login(anon, "a@x.com", "Password123").json()["access_token"]
    assert anon.get("/api/auth/me").json()["email"] == "a@x.com"  # cookie
    anon.cookies.clear()
    assert anon.get("/api/auth/me").status_code == 401
    r = anon.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 200


def test_tampered_and_expired_tokens_rejected(anon, make_user):
    u = make_user("a@x.com", "Password123")
    s = get_settings()
    bad = jwt.encode({"sub": str(u.id), "role": "admin"}, "another-secret-key-another-secret-key", algorithm="HS256")
    assert anon.get("/api/auth/me", headers={"Authorization": f"Bearer {bad}"}).status_code == 401
    expired = jwt.encode(
        {"sub": str(u.id), "role": "student", "exp": datetime.now(timezone.utc) - timedelta(minutes=1)},
        s.secret_key,
        algorithm="HS256",
    )
    assert anon.get("/api/auth/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401
    assert anon.get("/api/auth/me", headers={"Authorization": "Bearer garbage"}).status_code == 401


def test_token_role_claim_is_not_trusted(anon, make_user):
    """A student token with a forged role claim must not grant admin access."""
    u = make_user("s@x.com", "Password123", role=Role.STUDENT)
    forged = jwt.encode({"sub": str(u.id), "role": "admin"}, get_settings().secret_key, algorithm="HS256")
    r = anon.get("/api/admin/students", headers={"Authorization": f"Bearer {forged}"})
    assert r.status_code == 403


def test_deactivated_user_token_stops_working(anon, make_user, db):
    u = make_user("a@x.com", "Password123")
    login(anon, "a@x.com", "Password123")
    assert anon.get("/api/auth/me").status_code == 200
    u.is_active = False
    db.commit()
    assert anon.get("/api/auth/me").status_code == 401


def test_logout_clears_cookie(anon, make_user):
    make_user("a@x.com", "Password123")
    login(anon, "a@x.com", "Password123")
    assert anon.post("/api/auth/logout").status_code == 204
    assert anon.get("/api/auth/me").status_code == 401


def test_change_password_flow(anon, make_user):
    make_user("a@x.com", "Password123")
    login(anon, "a@x.com", "Password123")
    assert anon.post("/api/auth/change-password", json={"current_password": "nope", "new_password": "NewPassword1"}).status_code == 400
    assert anon.post("/api/auth/change-password", json={"current_password": "Password123", "new_password": "Password123"}).status_code == 400
    assert anon.post("/api/auth/change-password", json={"current_password": "Password123", "new_password": "short"}).status_code == 422
    assert anon.post("/api/auth/change-password", json={"current_password": "Password123", "new_password": "NewPassword1"}).status_code == 204
    assert login(anon, "a@x.com", "Password123").status_code == 401
    assert login(anon, "a@x.com", "NewPassword1").status_code == 200


def test_change_password_clears_must_change_flag(anon, make_user, db):
    u = make_user("a@x.com", "Password123")
    u.must_change_password = True
    db.commit()
    assert login(anon, "a@x.com", "Password123").json()["user"]["must_change_password"] is True
    anon.post("/api/auth/change-password", json={"current_password": "Password123", "new_password": "NewPassword1"})
    assert anon.get("/api/auth/me").json()["must_change_password"] is False


def test_health(anon):
    assert anon.get("/api/health").json() == {"status": "ok"}


class _FakeRedis:
    def __init__(self):
        self.d, self.ttl = {}, {}

    def get(self, k):
        return self.d.get(k)

    def incr(self, k):
        self.d[k] = int(self.d.get(k, 0)) + 1
        return self.d[k]

    def expire(self, k, s):
        self.ttl[k] = s

    def delete(self, k):
        self.d.pop(k, None)


class _BrokenRedis:
    def __getattr__(self, name):
        def boom(*a, **k):
            raise ConnectionError("redis down")
        return boom


def test_lockout_shared_through_redis_and_expires(anon, make_user):
    from app.config import get_settings
    from app.security import login_throttle

    make_user("r@x.com")
    fake = _FakeRedis()
    login_throttle.use_client(fake)
    n = get_settings().login_max_attempts
    for _ in range(n):
        assert anon.post("/api/auth/login", json={"email": "r@x.com", "password": "wrong-pass-1"}).status_code == 401
    assert fake.ttl["loginfail:r@x.com"] == get_settings().login_lock_minutes * 60
    assert anon.post("/api/auth/login", json={"email": "r@x.com", "password": "Password123"}).status_code == 429
    # a second process sharing the same Redis sees the lock; emptying it (TTL expiry) unlocks
    assert login_throttle.is_locked("R@x.com")
    fake.d.clear()
    assert anon.post("/api/auth/login", json={"email": "r@x.com", "password": "Password123"}).status_code == 200


def test_login_still_works_when_redis_is_down(anon, make_user):
    from app.config import get_settings
    from app.security import login_throttle

    make_user("d@x.com")
    login_throttle.use_client(_BrokenRedis())
    assert anon.post("/api/auth/login", json={"email": "d@x.com", "password": "Password123"}).status_code == 200
    for _ in range(get_settings().login_max_attempts):
        anon.post("/api/auth/login", json={"email": "d@x.com", "password": "bad-password-1"})
    assert anon.post("/api/auth/login", json={"email": "d@x.com", "password": "Password123"}).status_code == 429  # in-memory fallback
