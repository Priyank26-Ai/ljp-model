import secrets
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.config import get_settings

ALGORITHM = "HS256"
_DUMMY_HASH = bcrypt.hashpw(b"dummy-password", bcrypt.gensalt(rounds=4))


def hash_password(password: str) -> str:
    rounds = get_settings().bcrypt_rounds
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt(rounds=rounds)).decode()


def hash_passwords(passwords: list[str]) -> list[str]:
    """Hash many passwords in parallel (bcrypt releases the GIL)."""
    with ThreadPoolExecutor(max_workers=4) as pool:
        return list(pool.map(hash_password, passwords))


def verify_password(password: str, password_hash: str | None) -> bool:
    """Constant-ish time: always runs a bcrypt check, even for unknown users."""
    target = password_hash.encode() if password_hash else _DUMMY_HASH
    try:
        ok = bcrypt.checkpw(password.encode(), target)
    except ValueError:
        return False
    return ok and password_hash is not None


def generate_temp_password() -> str:
    return secrets.token_urlsafe(9)


def create_access_token(user_id: int, role: str) -> str:
    s = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "role": role,
        "iat": now,
        "exp": now + timedelta(minutes=s.access_token_expire_minutes),
    }
    return jwt.encode(payload, s.secret_key, algorithm=ALGORITHM)


def decode_access_token(token: str) -> dict | None:
    try:
        return jwt.decode(token, get_settings().secret_key, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        return None


class LoginThrottle:
    """Failed-login lockout per email.

    Uses Redis when JOB_MODE=celery (shared by every API worker/replica); otherwise, or if Redis is
    unreachable, falls back to a per-process in-memory counter so login never breaks because of Redis.
    """

    def __init__(self) -> None:
        self._fails: dict[str, list[float]] = {}
        self._redis = None
        self._redis_checked = False

    # ---- backend selection
    def _client(self):
        if not self._redis_checked:
            self._redis_checked = True
            s = get_settings()
            if s.job_mode == "celery":
                try:
                    import redis

                    self._redis = redis.Redis.from_url(s.redis_url, socket_timeout=0.5, socket_connect_timeout=0.5)
                except Exception:  # noqa: BLE001
                    self._redis = None
        return self._redis

    def use_client(self, client) -> None:
        """Inject a Redis-compatible client (tests)."""
        self._redis, self._redis_checked = client, True

    @staticmethod
    def _rkey(key: str) -> str:
        return f"loginfail:{key.strip().lower()}"

    # ---- in-memory fallback
    def _recent(self, key: str) -> list[float]:
        window = get_settings().login_lock_minutes * 60
        now = time.monotonic()
        recent = [t for t in self._fails.get(key, []) if now - t < window]
        self._fails[key] = recent
        return recent

    def is_locked(self, key: str) -> bool:
        r = self._client()
        if r is not None:
            try:
                return int(r.get(self._rkey(key)) or 0) >= get_settings().login_max_attempts
            except Exception:  # noqa: BLE001
                pass
        return len(self._recent(key)) >= get_settings().login_max_attempts

    def record_failure(self, key: str) -> None:
        r = self._client()
        if r is not None:
            try:
                k = self._rkey(key)
                n = r.incr(k)
                if n == 1:  # window starts at the first failure
                    r.expire(k, get_settings().login_lock_minutes * 60)
                return
            except Exception:  # noqa: BLE001
                pass
        self._recent(key).append(time.monotonic())

    def reset(self, key: str) -> None:
        r = self._client()
        if r is not None:
            try:
                r.delete(self._rkey(key))
            except Exception:  # noqa: BLE001
                pass
        self._fails.pop(key, None)

    def clear_all(self) -> None:
        self._fails.clear()
        self._redis, self._redis_checked = None, False


login_throttle = LoginThrottle()
