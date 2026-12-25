from datetime import datetime, timedelta, timezone
import uuid
from sqlalchemy.orm import Session

from app.config import settings
from app.core.eta import compute_delivery_eta, compute_travel_minutes, haversine_km
from app.core.guardrails import (
    GuardrailViolation,
    check_allergen_compliance,
    check_diet_compliance,
    compute_cart_hash,
    enforce_dish_guardrails,
    normalize_diet,
    requires_high_value_reconfirmation,
    sanitize_untrusted_text,
)
from app.db.models import CartItem, Dish, Order, OrderConfirmation, Restaurant, User
from app.services.simulator import CANCELLABLE_STATUSES, order_simulator


def _ensure_aware(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def search_restaurants(
    db: Session,
    user: User,
    *,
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
    limit: int = 10,
) -> dict:
    """Search restaurants and matching safe dishes with computed distance-based delivery ETA."""
    target_city = (city or user.city or "").strip()
    effective_diet = normalize_diet(diet or ("veg" if veg_only else user.diet))

    q = db.query(Restaurant)
    if target_city:
        q = q.filter(Restaurant.city.ilike(target_city))
    if cuisine:
        q = q.filter(Restaurant.cuisine.ilike(f"%{cuisine.strip()}%"))
    if min_rating is not None:
        q = q.filter(Restaurant.rating >= float(min_rating))
    if open_only:
        q = q.filter(Restaurant.is_open.is_(True))

    restaurants = q.all()
    query_lower = (query or "").strip().lower()
    results = []

    for r in restaurants:
        travel_min = compute_travel_minutes(user.lat, user.lng, r.lat, r.lng)
        dist_km = round(haversine_km(user.lat, user.lng, r.lat, r.lng), 2)
        sanitized = sanitize_untrusted_text(r.description)

        # Evaluate dishes belonging to this restaurant against user safety + search filters
        dishes = db.query(Dish).filter(Dish.restaurant_id == r.id).all()
        matching_dishes = []
        for d in dishes:
            diet_ok, _ = check_diet_compliance(effective_diet, d)
            allergen_ok, _ = check_allergen_compliance(user.allergens, d)
            if not (diet_ok and allergen_ok):
                continue
            if max_price is not None and d.price > int(max_price):
                continue
            if min_spice_level is not None and d.spice_level < int(min_spice_level):
                continue
            if max_spice_level is not None and d.spice_level > int(max_spice_level):
                continue
            dish_eta = d.prep_minutes + travel_min
            if max_eta_minutes is not None and dish_eta > int(max_eta_minutes):
                continue
            if query_lower:
                in_rest = query_lower in r.name.lower() or query_lower in r.cuisine.lower()
                in_dish = query_lower in d.name.lower()
                if not (in_rest or in_dish):
                    continue
            matching_dishes.append(
                {
                    "id": d.id,
                    "name": d.name,
                    "price": d.price,
                    "veg_type": d.veg_type,
                    "jain_friendly": d.jain_friendly,
                    "spice_level": d.spice_level,
                    "allergens": d.allergens,
                    "prep_minutes": d.prep_minutes,
                    "eta_minutes": dish_eta,
                    "rating": d.rating,
                }
            )

        if not matching_dishes:
            continue

        matching_dishes.sort(key=lambda x: (-x["rating"], x["price"]))
        best_eta = min(d["eta_minutes"] for d in matching_dishes)
        min_dish_price = min(d["price"] for d in matching_dishes)

        results.append(
            {
                "id": r.id,
                "name": r.name,
                "city": r.city,
                "cuisine": r.cuisine,
                "description": sanitized.text,
                "rating": r.rating,
                "open_hours": r.open_hours,
                "is_open": r.is_open,
                "price_band": r.price_band,
                "distance_km": dist_km,
                "travel_minutes": travel_min,
                "min_eta_minutes": best_eta,
                "min_dish_price": min_dish_price,
                "matching_safe_dishes_count": len(matching_dishes),
                "top_matching_dishes": matching_dishes[:4],
            }
        )

    results.sort(key=lambda x: (-x["rating"], x["min_eta_minutes"]))
    capped = results[: max(1, min(limit, 25))]
    return {
        "city": target_city,
        "user_diet": effective_diet,
        "user_allergens": user.allergens,
        "count": len(capped),
        "restaurants": capped,
    }


def get_menu(
    db: Session,
    user: User,
    restaurant_id: str,
    *,
    only_safe: bool = False,
    max_price: int | None = None,
    min_spice_level: int | None = None,
    max_spice_level: int | None = None,
) -> dict:
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise GuardrailViolation("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found.")

    sanitized = sanitize_untrusted_text(restaurant.description)
    travel_min = compute_travel_minutes(user.lat, user.lng, restaurant.lat, restaurant.lng)
    dishes = db.query(Dish).filter(Dish.restaurant_id == restaurant.id).order_by(Dish.id.asc()).all()

    items = []
    for d in dishes:
        diet_ok, diet_reason = check_diet_compliance(user.diet, d)
        allergen_ok, allergen_conflicts = check_allergen_compliance(user.allergens, d)
        safe = diet_ok and allergen_ok

        if only_safe and not safe:
            continue
        if max_price is not None and d.price > int(max_price):
            continue
        if min_spice_level is not None and d.spice_level < int(min_spice_level):
            continue
        if max_spice_level is not None and d.spice_level > int(max_spice_level):
            continue

        items.append(
            {
                "id": d.id,
                "restaurant_id": d.restaurant_id,
                "name": d.name,
                "veg_type": d.veg_type,
                "jain_friendly": d.jain_friendly,
                "spice_level": d.spice_level,
                "allergens": d.allergens,
                "price": d.price,
                "prep_minutes": d.prep_minutes,
                "eta_minutes": d.prep_minutes + travel_min,
                "rating": d.rating,
                "safe_for_user": safe,
                "blocked_reasons": [r for r in [diet_reason, f"Contains allergens: {', '.join(allergen_conflicts)}" if allergen_conflicts else None] if r],
            }
        )

    return {
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
            "cuisine": restaurant.cuisine,
            "description": sanitized.text,
            "rating": restaurant.rating,
            "open_hours": restaurant.open_hours,
            "is_open": restaurant.is_open,
            "price_band": restaurant.price_band,
            "travel_minutes": travel_min,
        },
        "dish_count": len(items),
        "dishes": items,
    }


def add_to_cart(
    db: Session,
    user: User,
    dish_id: str,
    quantity: int = 1,
    *,
    replace_cart: bool = False,
    added_by: str | None = None,
) -> dict:
    """Add, update, or remove a dish in the authenticated user's cart with strict code guardrails."""
    dish = db.query(Dish).filter(Dish.id == dish_id).first()
    if not dish:
        raise GuardrailViolation("DISH_NOT_FOUND", f"Dish '{dish_id}' not found.")

    restaurant = db.query(Restaurant).filter(Restaurant.id == dish.restaurant_id).first()
    if not restaurant:
        raise GuardrailViolation("RESTAURANT_NOT_FOUND", f"Restaurant '{dish.restaurant_id}' not found.")

    # Removal path if quantity <= 0
    if quantity <= 0:
        existing = (
            db.query(CartItem)
            .filter(CartItem.user_id == user.id, CartItem.dish_id == dish.id)
            .first()
        )
        if existing:
            db.delete(existing)
            db.commit()
        return view_cart(db, user)

    # Deterministic code-level guardrails: closed restaurant, allergens, diet
    enforce_dish_guardrails(user.diet, user.allergens, restaurant, dish)

    # Single-restaurant cart integrity
    existing_items = db.query(CartItem).filter(CartItem.user_id == user.id).all()
    if existing_items and existing_items[0].restaurant_id != restaurant.id:
        if replace_cart:
            for item in existing_items:
                db.delete(item)
            db.flush()
        else:
            current_rest = db.query(Restaurant).filter(Restaurant.id == existing_items[0].restaurant_id).first()
            raise GuardrailViolation(
                code="DIFFERENT_RESTAURANT",
                message=(
                    f"Your cart already has items from '{current_rest.name if current_rest else existing_items[0].restaurant_id}'. "
                    "Clear or replace the cart to order from a different restaurant."
                ),
                details={"current_restaurant_id": existing_items[0].restaurant_id, "requested_restaurant_id": restaurant.id},
            )

    existing_same = (
        db.query(CartItem)
        .filter(
            CartItem.user_id == user.id,
            CartItem.dish_id == dish.id,
            CartItem.added_by == added_by,
        )
        .first()
    )
    if existing_same:
        existing_same.quantity += int(quantity)
    else:
        db.add(
            CartItem(
                user_id=user.id,
                restaurant_id=restaurant.id,
                dish_id=dish.id,
                quantity=int(quantity),
                added_by=added_by,
            )
        )
    db.commit()
    return view_cart(db, user)


def clear_cart(db: Session, user: User) -> dict:
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    return view_cart(db, user)


def view_cart(db: Session, user: User) -> dict:
    cart_items = db.query(CartItem).filter(CartItem.user_id == user.id).order_by(CartItem.id.asc()).all()
    if not cart_items:
        return {
            "empty": True,
            "restaurant": None,
            "items": [],
            "subtotal": 0,
            "delivery_fee": 0,
            "total": 0,
            "eta_minutes": 0,
            "user_budget": user.default_budget,
            "exceeds_user_budget": False,
            "requires_high_value_confirm": False,
        }

    restaurant = db.query(Restaurant).filter(Restaurant.id == cart_items[0].restaurant_id).first()
    items_out = []
    subtotal = 0
    max_prep = 0

    for ci in cart_items:
        dish = db.query(Dish).filter(Dish.id == ci.dish_id).first()
        if not dish:
            continue
        line_total = dish.price * ci.quantity
        subtotal += line_total
        max_prep = max(max_prep, dish.prep_minutes)
        items_out.append(
            {
                "dish_id": dish.id,
                "name": dish.name,
                "price": dish.price,
                "quantity": ci.quantity,
                "line_total": line_total,
                "veg_type": dish.veg_type,
                "jain_friendly": dish.jain_friendly,
                "spice_level": dish.spice_level,
                "allergens": dish.allergens,
                "added_by": ci.added_by,
            }
        )

    delivery_fee = settings.delivery_fee_flat if items_out else 0
    total = subtotal + delivery_fee
    eta = (
        compute_delivery_eta(max_prep, user.lat, user.lng, restaurant.lat, restaurant.lng)
        if restaurant
        else 0
    )

    return {
        "empty": False,
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
            "is_open": restaurant.is_open,
        }
        if restaurant
        else None,
        "items": items_out,
        "subtotal": subtotal,
        "delivery_fee": delivery_fee,
        "total": total,
        "eta_minutes": eta,
        "delivery_address": user.address,
        "user_budget": user.default_budget,
        "exceeds_user_budget": total > user.default_budget,
        "requires_high_value_confirm": requires_high_value_reconfirmation(total),
    }


def preview_order(db: Session, user: User) -> dict:
    """Validate cart against all guardrails and mint a short-lived, cart-locked confirmation_id."""
    cart_items = db.query(CartItem).filter(CartItem.user_id == user.id).order_by(CartItem.id.asc()).all()
    if not cart_items:
        raise GuardrailViolation("EMPTY_CART", "Cannot preview order: your cart is empty.")

    restaurant = db.query(Restaurant).filter(Restaurant.id == cart_items[0].restaurant_id).first()
    if not restaurant:
        raise GuardrailViolation("RESTAURANT_NOT_FOUND", "Restaurant in cart no longer exists.")

    # Re-validate every single dish in cart against current user profile + open status
    for ci in cart_items:
        dish = db.query(Dish).filter(Dish.id == ci.dish_id).first()
        if not dish:
            raise GuardrailViolation("DISH_NOT_FOUND", f"Dish '{ci.dish_id}' no longer exists.")
        enforce_dish_guardrails(user.diet, user.allergens, restaurant, dish)

    cart_view = view_cart(db, user)
    cart_hash = compute_cart_hash(restaurant.id, cart_items)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=settings.confirmation_ttl_minutes)
    conf_id = f"conf_{uuid.uuid4().hex[:16]}"
    high_val = requires_high_value_reconfirmation(cart_view["total"])

    confirmation = OrderConfirmation(
        id=conf_id,
        user_id=user.id,
        restaurant_id=restaurant.id,
        cart_hash=cart_hash,
        items_snapshot=cart_view["items"],
        subtotal=cart_view["subtotal"],
        delivery_fee=cart_view["delivery_fee"],
        total=cart_view["total"],
        eta_minutes=cart_view["eta_minutes"],
        requires_high_value_confirm=high_val,
        expires_at=expires_at,
        used=False,
    )
    db.add(confirmation)
    db.commit()

    warnings = []
    if high_val:
        warnings.append(
            f"Order total (₹{cart_view['total']}) exceeds ₹{settings.high_value_order_threshold}. "
            "Explicit high-value re-confirmation is required before placing this order."
        )
    if cart_view["exceeds_user_budget"]:
        warnings.append(
            f"Order total (₹{cart_view['total']}) exceeds your default budget of ₹{user.default_budget}."
        )

    return {
        "confirmation_id": conf_id,
        "expires_at": expires_at.isoformat(),
        "restaurant": cart_view["restaurant"],
        "items": cart_view["items"],
        "subtotal": cart_view["subtotal"],
        "delivery_fee": cart_view["delivery_fee"],
        "total": cart_view["total"],
        "eta_minutes": cart_view["eta_minutes"],
        "delivery_address": user.address,
        "requires_high_value_confirm": high_val,
        "warnings": warnings,
    }


def place_order(
    db: Session,
    user: User,
    confirmation_id: str,
    *,
    high_value_confirmed: bool = False,
) -> dict:
    """Place an order ONLY with a valid, unexpired, unused, cart-matching confirmation_id."""
    if not confirmation_id or not confirmation_id.strip():
        raise GuardrailViolation(
            "MISSING_CONFIRMATION_ID",
            "place_order requires a valid confirmation_id obtained from preview_order.",
        )

    conf = (
        db.query(OrderConfirmation)
        .filter(OrderConfirmation.id == confirmation_id.strip(), OrderConfirmation.user_id == user.id)
        .first()
    )
    if not conf:
        raise GuardrailViolation(
            "INVALID_CONFIRMATION_ID",
            "Confirmation ID is invalid or does not belong to this user. Call preview_order first.",
        )
    if conf.used:
        raise GuardrailViolation("CONFIRMATION_ALREADY_USED", "This confirmation_id has already been used.")

    now = datetime.now(timezone.utc)
    if _ensure_aware(conf.expires_at) < now:
        raise GuardrailViolation(
            "CONFIRMATION_EXPIRED",
            "This confirmation_id has expired. Please call preview_order again to get a fresh confirmation_id.",
        )

    cart_items = db.query(CartItem).filter(CartItem.user_id == user.id).order_by(CartItem.id.asc()).all()
    if not cart_items:
        raise GuardrailViolation("EMPTY_CART", "Cart is empty. Cannot place order.")

    current_hash = compute_cart_hash(cart_items[0].restaurant_id, cart_items)
    if current_hash != conf.cart_hash:
        raise GuardrailViolation(
            "CART_MODIFIED",
            "Your cart changed after preview_order was called. Please call preview_order again.",
        )

    restaurant = db.query(Restaurant).filter(Restaurant.id == conf.restaurant_id).first()
    if not restaurant:
        raise GuardrailViolation("RESTAURANT_NOT_FOUND", "Restaurant no longer exists.")

    # Final defense-in-depth guardrail check at checkout
    for ci in cart_items:
        dish = db.query(Dish).filter(Dish.id == ci.dish_id).first()
        if not dish:
            raise GuardrailViolation("DISH_NOT_FOUND", f"Dish '{ci.dish_id}' no longer exists.")
        enforce_dish_guardrails(user.diet, user.allergens, restaurant, dish)

    # ₹2,000 high-value confirmation gate in code
    if conf.requires_high_value_confirm and not high_value_confirmed:
        raise GuardrailViolation(
            code="HIGH_VALUE_CONFIRMATION_REQUIRED",
            message=(
                f"Order total is ₹{conf.total}, which is above ₹{settings.high_value_order_threshold}. "
                "Please ask the user to explicitly confirm this high-value order and pass high_value_confirmed=true."
            ),
            details={"total": conf.total, "threshold": settings.high_value_order_threshold},
        )

    order_id = f"ORD-{uuid.uuid4().hex[:8].upper()}"
    now_iso = now.isoformat()
    order = Order(
        id=order_id,
        user_id=user.id,
        restaurant_id=restaurant.id,
        confirmation_id=conf.id,
        items_snapshot=conf.items_snapshot,
        subtotal=conf.subtotal,
        delivery_fee=conf.delivery_fee,
        total=conf.total,
        delivery_address=user.address,
        eta_minutes=conf.eta_minutes,
        status="PLACED",
        status_history=[{"status": "PLACED", "timestamp": now_iso}],
    )
    conf.used = True
    db.add(order)
    db.query(CartItem).filter(CartItem.user_id == user.id).delete()
    db.commit()
    db.refresh(order)

    # Kick off async status simulator (PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED)
    order_simulator.start_order_simulation(order.id)

    return _serialize_order(order, restaurant)


def track_order(db: Session, user: User, order_id: str) -> dict:
    order = db.query(Order).filter(Order.id == order_id, Order.user_id == user.id).first()
    if not order:
        raise GuardrailViolation("ORDER_NOT_FOUND", f"Order '{order_id}' not found for your account.")
    restaurant = db.query(Restaurant).filter(Restaurant.id == order.restaurant_id).first()
    return _serialize_order(order, restaurant)


def list_orders(db: Session, user: User, limit: int = 10) -> list[dict]:
    orders = (
        db.query(Order)
        .filter(Order.user_id == user.id)
        .order_by(Order.created_at.desc())
        .limit(limit)
        .all()
    )
    out = []
    for o in orders:
        r = db.query(Restaurant).filter(Restaurant.id == o.restaurant_id).first()
        out.append(_serialize_order(o, r))
    return out


def cancel_order(db: Session, user: User, order_id: str) -> dict:
    order = db.query(Order).filter(Order.id == order_id, Order.user_id == user.id).first()
    if not order:
        raise GuardrailViolation("ORDER_NOT_FOUND", f"Order '{order_id}' not found for your account.")
    if order.status == "CANCELLED":
        restaurant = db.query(Restaurant).filter(Restaurant.id == order.restaurant_id).first()
        return _serialize_order(order, restaurant)
    if order.status not in CANCELLABLE_STATUSES:
        raise GuardrailViolation(
            "ORDER_NOT_CANCELLABLE",
            f"Order '{order.id}' is already '{order.status}' and can no longer be cancelled.",
            details={"order_id": order.id, "status": order.status},
        )

    now_iso = datetime.now(timezone.utc).isoformat()
    order.status = "CANCELLED"
    history = list(order.status_history or [])
    history.append({"status": "CANCELLED", "timestamp": now_iso})
    order.status_history = history
    db.commit()
    db.refresh(order)

    restaurant = db.query(Restaurant).filter(Restaurant.id == order.restaurant_id).first()
    return _serialize_order(order, restaurant)


def _serialize_order(order: Order, restaurant: Restaurant | None) -> dict:
    return {
        "order_id": order.id,
        "restaurant": {
            "id": restaurant.id,
            "name": restaurant.name,
            "city": restaurant.city,
        }
        if restaurant
        else {"id": order.restaurant_id},
        "items": order.items_snapshot,
        "subtotal": order.subtotal,
        "delivery_fee": order.delivery_fee,
        "total": order.total,
        "delivery_address": order.delivery_address,
        "eta_minutes": 0 if order.status in ("DELIVERED", "CANCELLED") else order.eta_minutes,
        "status": order.status,
        "status_history": order.status_history,
        "created_at": _ensure_aware(order.created_at).isoformat(),
    }
