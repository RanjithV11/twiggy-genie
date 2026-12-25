from datetime import datetime, timedelta, timezone
import uuid
import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.core.eta import get_city_coordinates
from app.core.guardrails import normalize_allergens, normalize_diet
from app.db.database import get_db
from app.db.models import User

bearer_scheme = HTTPBearer(auto_error=False)


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))


def create_access_token(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.jwt_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def decode_token_to_user(token: str, db: Session) -> User | None:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
        user_id = payload.get("sub")
        if not user_id:
            return None
    except jwt.PyJWTError:
        return None
    return db.query(User).filter(User.id == user_id).first()


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if not credentials or not credentials.credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token")
    user = decode_token_to_user(credentials.credentials, db)
    if not user:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or expired bearer token")
    return user


def create_eval_user_and_token(
    db: Session,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int = 500,
    address: str | None = None,
) -> tuple[User, str]:
    """Required eval contract: create a fresh isolated user with the requested profile and return a bearer token."""
    uid = f"eval_{uuid.uuid4().hex[:12]}"
    lat, lng = get_city_coordinates(city)
    user = User(
        id=uid,
        email=f"{uid}@eval.twiggy.local",
        name=f"Eval User ({city})",
        password_hash=hash_password(uuid.uuid4().hex),
        address=address or f"Central {city}",
        city=city.strip(),
        lat=lat,
        lng=lng,
        diet=normalize_diet(diet),
        allergens=normalize_allergens(allergens or []),
        default_budget=int(budget) if budget else 500,
        is_eval_user=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, create_access_token(user.id)
