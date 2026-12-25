from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.guardrails import GuardrailViolation
from app.db.database import get_db
from app.db.models import User
from app.services import group_orders

router = APIRouter(prefix="/api/group", tags=["group-orders"])


class CreateGroupRequest(BaseModel):
    restaurant_id: str
    title: str | None = None


class AddGroupItemRequest(BaseModel):
    friend_name: str = Field(min_length=1, max_length=60)
    dish_id: str
    quantity: int = Field(default=1)
    friend_diet: str = "nonveg"
    friend_allergens: list[str] = Field(default_factory=list)


def _to_http(exc: GuardrailViolation) -> HTTPException:
    code_map = {
        "GROUP_SESSION_NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "RESTAURANT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "DISH_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    }
    return HTTPException(
        status_code=code_map.get(exc.code, status.HTTP_400_BAD_REQUEST),
        detail={"code": exc.code, "message": exc.message, "details": exc.details},
    )


@router.post("/sessions", status_code=status.HTTP_201_CREATED)
def create_session(req: CreateGroupRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return group_orders.create_group_session(db, user, req.restaurant_id, req.title)
    except GuardrailViolation as exc:
        raise _to_http(exc)


@router.get("/sessions/{code}")
def get_session(code: str, db: Session = Depends(get_db)):
    """Public endpoint so friends can open the shared group link without signing up."""
    try:
        return group_orders.get_group_session(db, code)
    except GuardrailViolation as exc:
        raise _to_http(exc)


@router.post("/sessions/{code}/items")
def add_item(code: str, req: AddGroupItemRequest, db: Session = Depends(get_db)):
    try:
        return group_orders.add_group_item(
            db,
            code,
            friend_name=req.friend_name,
            dish_id=req.dish_id,
            quantity=req.quantity,
            friend_diet=req.friend_diet,
            friend_allergens=req.friend_allergens,
        )
    except GuardrailViolation as exc:
        raise _to_http(exc)


@router.post("/sessions/{code}/close")
def close_session(code: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return group_orders.close_group_session(db, user, code)
    except GuardrailViolation as exc:
        raise _to_http(exc)
