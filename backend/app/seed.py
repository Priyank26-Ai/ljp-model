import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Role, User
from app.security import hash_password

log = logging.getLogger(__name__)


def seed_admin(db: Session) -> bool:
    """Create the first admin from ADMIN_EMAIL / ADMIN_PASSWORD if it doesn't exist."""
    s = get_settings()
    if not s.admin_email or not s.admin_password:
        log.warning("ADMIN_EMAIL / ADMIN_PASSWORD not set; skipping admin seed")
        return False
    if len(s.admin_password) < 8 or s.admin_password.startswith("change_me"):
        raise RuntimeError("ADMIN_PASSWORD is too weak or still the placeholder; set a real one in .env")
    email = s.admin_email.strip().lower()
    if db.scalar(select(User.id).where(User.email == email)):
        return False
    db.add(
        User(
            email=email,
            full_name="Administrator",
            role=Role.ADMIN,
            password_hash=hash_password(s.admin_password),
            must_change_password=False,
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # Several API workers start at once and race to create the first admin; the loser just continues.
        db.rollback()
        return False
    log.info("Created admin user %s", email)
    return True
