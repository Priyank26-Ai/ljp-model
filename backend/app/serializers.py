from app.models import User
from app.schemas import UserOut


def user_out(u: User) -> UserOut:
    out = UserOut.model_validate(u)
    out.batch_name = u.batch.name if u.batch else None
    return out
