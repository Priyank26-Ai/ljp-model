from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.database import get_db
from app.deps import COOKIE_NAME, get_current_user
from app.models import User
from app.schemas import ChangePasswordIn, LoginIn, LoginOut, UserOut
from app.security import create_access_token, hash_password, login_throttle, verify_password
from app.serializers import user_out

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _set_cookie(response: Response, token: str) -> None:
    s = get_settings()
    response.set_cookie(
        COOKIE_NAME,
        token,
        max_age=s.access_token_expire_minutes * 60,
        httponly=True,
        secure=s.cookie_secure,
        samesite="lax",
        path="/",
    )


@router.post("/login", response_model=LoginOut)
def login(data: LoginIn, response: Response, db: Session = Depends(get_db)):
    if login_throttle.is_locked(data.email):
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "Too many failed attempts. Try again later.")
    user = db.scalar(select(User).where(User.email == data.email))
    pw_hash, active = (user.password_hash, user.is_active) if user else (None, False)
    db.rollback()  # give the DB connection back to the pool: bcrypt is slow and must not hold one
    ok = verify_password(data.password, pw_hash)
    if not ok or user is None or not active:
        login_throttle.record_failure(data.email)
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    login_throttle.reset(data.email)
    token = create_access_token(user.id, user.role)
    _set_cookie(response, token)
    return LoginOut(access_token=token, user=user_out(user))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
def logout(response: Response):
    response.delete_cookie(COOKIE_NAME, path="/")


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user_out(user)


@router.post("/change-password", status_code=status.HTTP_204_NO_CONTENT)
def change_password(
    data: ChangePasswordIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if not verify_password(data.current_password, user.password_hash):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Current password is incorrect")
    if data.current_password == data.new_password:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "New password must be different")
    user.password_hash = hash_password(data.new_password)
    user.must_change_password = False
    db.commit()
