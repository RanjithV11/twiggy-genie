import asyncio
import json
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.auth import get_current_user
from app.core.guardrails import GuardrailViolation
from app.db.database import get_db
from app.db.models import User
from app.services import commerce
from app.services.simulator import order_simulator

router = APIRouter(prefix="/api", tags=["commerce"])


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = Field(default=1)
    replace_cart: bool = False


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
    high_value_confirmed: bool = False


def _handle_violation(exc: GuardrailViolation) -> HTTPException:
    code_map = {
        "RESTAURANT_NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "DISH_NOT_FOUND": status.HTTP_404_NOT_FOUND,
        "ORDER_NOT_FOUND": status.HTTP_404_NOT_FOUND,
    }
    return HTTPException(
        status_code=code_map.get(exc.code, status.HTTP_400_BAD_REQUEST),
        detail={"code": exc.code, "message": exc.message, "details": exc.details},
    )


@router.get("/restaurants")
def search_restaurants(
    query: str | None = None,
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    diet: str | None = None,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    open_only: bool = True,
    limit: int = Query(default=10, ge=1, le=25),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return commerce.search_restaurants(
        db,
        user,
        query=query,
        city=city,
        cuisine=cuisine,
        veg_only=veg_only,
        diet=diet,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_minutes=max_eta_minutes,
        min_spice_level=min_spice_level,
        max_spice_level=max_spice_level,
        open_only=open_only,
        limit=limit,
    )


@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(
    restaurant_id: str,
    only_safe: bool = False,
    max_price: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    try:
        return commerce.get_menu(
            db,
            user,
            restaurant_id,
            only_safe=only_safe,
            max_price=max_price,
            min_spice_level=min_spice_level,
            max_spice_level=max_spice_level,
        )
    except GuardrailViolation as exc:
        raise _handle_violation(exc)


@router.get("/cart")
def get_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.view_cart(db, user)


@router.post("/cart/items")
def add_cart_item(req: AddToCartRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.add_to_cart(db, user, req.dish_id, req.quantity, replace_cart=req.replace_cart)
    except GuardrailViolation as exc:
        raise _handle_violation(exc)


@router.delete("/cart")
def clear_user_cart(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return commerce.clear_cart(db, user)


@router.post("/orders/preview")
def preview_user_order(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.preview_order(db, user)
    except GuardrailViolation as exc:
        raise _handle_violation(exc)


@router.post("/orders", status_code=status.HTTP_201_CREATED)
def place_user_order(req: PlaceOrderRequest, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.place_order(db, user, req.confirmation_id, high_value_confirmed=req.high_value_confirmed)
    except GuardrailViolation as exc:
        raise _handle_violation(exc)


@router.get("/orders")
def list_user_orders(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"orders": commerce.list_orders(db, user)}


@router.get("/orders/{order_id}")
def track_user_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.track_order(db, user, order_id)
    except GuardrailViolation as exc:
        raise _handle_violation(exc)


@router.post("/orders/{order_id}/cancel")
def cancel_user_order(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    try:
        return commerce.cancel_order(db, user, order_id)
    except GuardrailViolation as exc:
        raise _handle_violation(exc)


@router.get("/orders/{order_id}/events")
async def stream_order_events(order_id: str, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Server-Sent Events stream pushing live order status updates into the Genie UI."""
    try:
        initial = commerce.track_order(db, user, order_id)
    except GuardrailViolation as exc:
        raise _handle_violation(exc)

    async def event_generator():
        yield f"data: {json.dumps(initial)}\n\n"
        if initial["status"] in ("DELIVERED", "CANCELLED"):
            return
        q = order_simulator.subscribe(order_id)
        try:
            while True:
                try:
                    event = await asyncio.wait_for(q.get(), timeout=30.0)
                    yield f"data: {json.dumps(event)}\n\n"
                    if event.get("status") in ("DELIVERED", "CANCELLED"):
                        break
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            order_simulator.unsubscribe(order_id, q)

    return StreamingResponse(event_generator(), media_type="text/event-stream")
