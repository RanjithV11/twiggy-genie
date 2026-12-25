import uuid
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import (
    create_access_token,
    create_eval_user_and_token,
    get_current_user,
    hash_password,
    verify_password,
)
from app.core.eta import get_city_coordinates
from app.core.guardrails import normalize_allergens, normalize_diet
from app.db.database import get_db
from app.db.models import User

router = APIRouter(tags=["auth"])


class SignupRequest(BaseModel):
    email: str
    password: str = Field(min_length=6)
    name: str = "Twiggy User"
    address: str = "Indiranagar, Bengaluru"
    city: str = "Bengaluru"
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = Field(default=500, ge=50)


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    name: str | None = None
    address: str | None = None
    city: str | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = Field(default=None, ge=50)


class EvalTokenRequest(BaseModel):
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = Field(default=500, ge=50)
    address: str | None = None


def _serialize_user(user: User) -> dict:
    return {
        "id": user.id,
        "email": user.email,
        "name": user.name,
        "address": user.address,
        "city": user.city,
        "lat": user.lat,
        "lng": user.lng,
        "diet": user.diet,
        "allergens": user.allergens,
        "default_budget": user.default_budget,
    }


@router.post("/api/auth/signup", status_code=status.HTTP_201_CREATED)
def signup(req: SignupRequest, db: Session = Depends(get_db)):
    email = req.email.strip().lower()
    if db.query(User).filter(User.email == email).first():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    lat, lng = get_city_coordinates(req.city)
    user = User(
        id=f"usr_{uuid.uuid4().hex[:12]}",
        email=email,
        name=req.name.strip() or "Twiggy User",
        password_hash=hash_password(req.password),
        address=req.address.strip(),
        city=req.city.strip(),
        lat=lat,
        lng=lng,
        diet=normalize_diet(req.diet),
        allergens=normalize_allergens(req.allergens),
        default_budget=req.default_budget,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return {"token": create_access_token(user.id), "user": _serialize_user(user)}


@router.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    email = req.email.strip().lower()
    user = db.query(User).filter(User.email == email).first()
    if not user or not verify_password(req.password, user.password_hash):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return {"token": create_access_token(user.id), "user": _serialize_user(user)}


@router.get("/api/auth/me")
def get_me(user: User = Depends(get_current_user)):
    return {"user": _serialize_user(user)}


@router.patch("/api/auth/profile")
def update_profile(req: ProfileUpdateRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    if req.name is not None:
        user.name = req.name.strip()
    if req.address is not None:
        user.address = req.address.strip()
    if req.city is not None:
        user.city = req.city.strip()
        user.lat, user.lng = get_city_coordinates(user.city)
    if req.diet is not None:
        user.diet = normalize_diet(req.diet)
    if req.allergens is not None:
        user.allergens = normalize_allergens(req.allergens)
    if req.default_budget is not None:
        user.default_budget = req.default_budget

    db.commit()
    db.refresh(user)
    return {"user": _serialize_user(user)}


@router.post("/api/eval/token")
def issue_eval_token(req: EvalTokenRequest, db: Session = Depends(get_db)):
    """Required automated-eval contract: creates a fresh isolated user and returns {'token': '...'}."""
    user, token = create_eval_user_and_token(
        db,
        diet=req.diet,
        allergens=req.allergens,
        city=req.city,
        budget=req.budget,
        address=req.address,
    )
    return {"token": token, "user": _serialize_user(user)}
