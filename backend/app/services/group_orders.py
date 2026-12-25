import secrets
from sqlalchemy.orm import Session

from app.core.guardrails import GuardrailViolation, enforce_dish_guardrails, normalize_allergens, normalize_diet
from app.db.models import Dish, GroupSession, Restaurant, User
from app.services import commerce


def create_group_session(
    db: Session,
    host: User,
    restaurant_id: str,
    title: str | None = None,
) -> dict:
    restaurant = db.query(Restaurant).filter(Restaurant.id == restaurant_id).first()
    if not restaurant:
        raise GuardrailViolation("RESTAURANT_NOT_FOUND", f"Restaurant '{restaurant_id}' not found.")
    if not restaurant.is_open:
        raise GuardrailViolation("RESTAURANT_CLOSED", f"'{restaurant.name}' is currently closed.")

    code = f"TWIG-{secrets.token_hex(2).upper()}"
    session = GroupSession(
        code=code,
        host_user_id=host.id,
        restaurant_id=restaurant.id,
        title=(title or f"{host.name}'s Group Order").strip(),
        is_active=True,
    )
    db.add(session)
    db.commit()
    db.refresh(session)
    return get_group_session(db, code)


def get_group_session(db: Session, code: str) -> dict:
    session = db.query(GroupSession).filter(GroupSession.code == code.strip().upper()).first()
    if not session:
        raise GuardrailViolation("GROUP_SESSION_NOT_FOUND", f"Group order '{code}' not found.")

    host = db.query(User).filter(User.id == session.host_user_id).first()
    if not host:
        raise GuardrailViolation("HOST_NOT_FOUND", "Group session host no longer exists.")

    menu = commerce.get_menu(db, host, session.restaurant_id, only_safe=False)
    cart = commerce.view_cart(db, host)

    return {
        "code": session.code,
        "title": session.title,
        "host_name": host.name,
        "is_active": session.is_active,
        "share_path": f"/group/{session.code}",
        "restaurant": menu["restaurant"],
        "dishes": menu["dishes"],
        "cart": cart,
    }


def add_group_item(
    db: Session,
    code: str,
    *,
    friend_name: str,
    dish_id: str,
    quantity: int = 1,
    friend_diet: str = "nonveg",
    friend_allergens: list[str] | None = None,
) -> dict:
    """Allow a friend with the shared link to add dishes to the host's cart with safety guardrails."""
    session = db.query(GroupSession).filter(GroupSession.code == code.strip().upper()).first()
    if not session:
        raise GuardrailViolation("GROUP_SESSION_NOT_FOUND", f"Group order '{code}' not found.")
    if not session.is_active:
        raise GuardrailViolation("GROUP_SESSION_CLOSED", "This group order session is already locked.")

    host = db.query(User).filter(User.id == session.host_user_id).first()
    dish = db.query(Dish).filter(Dish.id == dish_id).first()
    restaurant = db.query(Restaurant).filter(Restaurant.id == session.restaurant_id).first()
    if not host or not dish or not restaurant:
        raise GuardrailViolation("DISH_NOT_FOUND", "Invalid dish or restaurant for this group session.")
    if dish.restaurant_id != session.restaurant_id:
        raise GuardrailViolation(
            "WRONG_RESTAURANT",
            f"Dish '{dish.name}' does not belong to {restaurant.name}.",
        )

    # Enforce the friend's own dietary & allergen guardrails deterministically in code
    enforce_dish_guardrails(
        normalize_diet(friend_diet),
        normalize_allergens(friend_allergens or []),
        restaurant,
        dish,
    )

    # Add into the host's shared cart tagged with added_by=friend_name
    # Note: we allow friends with different diets (e.g. nonveg friend in veg host's group order)
    # while still enforcing closed-restaurant & the friend's own allergen/diet checks.
    from app.db.models import CartItem

    clean_friend = (friend_name or "Guest").strip()[:60]
    existing = (
        db.query(CartItem)
        .filter(
            CartItem.user_id == host.id,
            CartItem.dish_id == dish.id,
            CartItem.added_by == clean_friend,
        )
        .first()
    )
    if quantity <= 0:
        if existing:
            db.delete(existing)
    elif existing:
        existing.quantity += int(quantity)
    else:
        db.add(
            CartItem(
                user_id=host.id,
                restaurant_id=restaurant.id,
                dish_id=dish.id,
                quantity=int(quantity),
                added_by=clean_friend,
            )
        )
    db.commit()
    return get_group_session(db, session.code)


def close_group_session(db: Session, host: User, code: str) -> dict:
    session = (
        db.query(GroupSession)
        .filter(GroupSession.code == code.strip().upper(), GroupSession.host_user_id == host.id)
        .first()
    )
    if not session:
        raise GuardrailViolation("GROUP_SESSION_NOT_FOUND", f"Group order '{code}' not found for your account.")
    session.is_active = False
    db.commit()
    return get_group_session(db, session.code)
