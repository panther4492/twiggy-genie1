from datetime import datetime, timedelta, timezone
import uuid
from typing import Optional

import bcrypt
from fastapi import Depends, HTTPException, Header, status
from jose import JWTError, jwt
from sqlalchemy.orm import Session

from app.config import CITY_CENTERS, JWT_ALGORITHM, JWT_SECRET, TOKEN_EXPIRE_HOURS
from app.database import get_db
from app.models import User


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("utf-8"))
    except Exception:
        return False


def create_access_token(user_id: str, extra: Optional[dict] = None) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=TOKEN_EXPIRE_HOURS)).timestamp()),
    }
    if extra:
        payload.update(extra)
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGORITHM)


def decode_token(token: str) -> Optional[str]:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGORITHM])
        return payload.get("sub")
    except JWTError:
        return None


def get_user_from_token(token: str, db: Session) -> Optional[User]:
    user_id = decode_token(token)
    if not user_id:
        return None
    return db.query(User).filter(User.id == user_id).first()


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or invalid Authorization Bearer token",
        )
    token = authorization.split(" ", 1)[1].strip()
    user = get_user_from_token(token, db)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired bearer token",
        )
    return user


def create_ephemeral_eval_user(
    db: Session,
    diet: str,
    allergens: list[str],
    city: str,
    budget: int,
    address: Optional[str] = None,
) -> tuple[User, str]:
    """Create a fresh isolated user for automated tests and return (user, bearer_token)."""
    user_id = f"eval_{uuid.uuid4().hex[:12]}"
    norm_city = city.strip() if city else "Bengaluru"
    lat, lng = CITY_CENTERS.get(norm_city, CITY_CENTERS["Bengaluru"])
    user = User(
        id=user_id,
        email=f"{user_id}@eval.twiggy.local",
        name=f"Eval User ({norm_city})",
        password_hash=hash_password(uuid.uuid4().hex),
        city=norm_city,
        address=address or f"Central {norm_city}, India",
        lat=lat,
        lng=lng,
        diet=diet.lower().strip(),
        allergens=[a.lower().strip() for a in allergens],
        budget=budget,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    token = create_access_token(user.id)
    return user, token

