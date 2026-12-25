from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient

from app.db.database import Base, SessionLocal, engine
from app.db.models import Dish, Order, OrderConfirmation, Restaurant
from app.db.seed import seed_database
from app.main import app


@pytest.fixture(scope="module")
def client():
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        seed_database(db)
    finally:
        db.close()

    with TestClient(app) as c:
        yield c


def _eval_headers(client: TestClient, **profile) -> dict[str, str]:
    resp = client.post("/api/eval/token", json=profile)
    assert resp.status_code == 200, resp.text
    token = resp.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_dataset_seeded_with_exact_ids(client: TestClient):
    db = SessionLocal()
    try:
        assert db.query(Restaurant).count() == 120
        assert db.query(Dish).count() == 3000
        assert db.query(Restaurant).filter(Restaurant.id == "R001").first() is not None
        assert db.query(Dish).filter(Dish.id == "D0001").first() is not None
    finally:
        db.close()


def test_auth_signup_login_and_profile(client: TestClient):
    email = "ranjith.test@twiggy.app"
    resp = client.post(
        "/api/auth/signup",
        json={
            "email": email,
            "password": "password123",
            "name": "Ranjith",
            "address": "Hitech City, Hyderabad",
            "city": "Hyderabad",
            "diet": "veg",
            "allergens": ["peanuts"],
            "default_budget": 600,
        },
    )
    if resp.status_code == 201:
        token = resp.json()["token"]
        assert resp.json()["user"]["allergens"] == ["peanut"]
    else:
        login_resp = client.post("/api/auth/login", json={"email": email, "password": "password123"})
        assert login_resp.status_code == 200
        token = login_resp.json()["token"]

    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me.status_code == 200
    assert me.json()["user"]["city"] == "Hyderabad"


def test_search_restaurants_and_eta_filter(client: TestClient):
    headers = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    resp = client.get(
        "/api/restaurants",
        params={"max_price": 300, "max_eta_minutes": 40, "min_spice_level": 3},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["city"] == "Bengaluru"
    assert data["count"] > 0
    for r in data["restaurants"]:
        assert r["is_open"] is True
        assert r["min_eta_minutes"] <= 40
        for d in r["top_matching_dishes"]:
            assert d["veg_type"] == "veg"
            assert "peanut" not in d["allergens"]
            assert d["price"] <= 300
            assert d["spice_level"] >= 3


def test_guardrail_allergen_and_diet_blocks(client: TestClient):
    db = SessionLocal()
    try:
        # Find an open restaurant with a peanut dish, a nonveg dish, and a non-jain veg dish
        open_ids = {r.id for r in db.query(Restaurant).filter(Restaurant.is_open.is_(True)).all()}
        peanut_dish = next(d for d in db.query(Dish).all() if d.restaurant_id in open_ids and "peanut" in (d.allergens or []))
        nonveg_dish = next(d for d in db.query(Dish).all() if d.restaurant_id in open_ids and d.veg_type == "nonveg")
        non_jain_veg = next(d for d in db.query(Dish).all() if d.restaurant_id in open_ids and d.veg_type == "veg" and not d.jain_friendly)
    finally:
        db.close()

    # Allergen trap
    h_peanut = _eval_headers(client, diet="nonveg", allergens=["peanut"], city="Bengaluru", budget=1000)
    r1 = client.post("/api/cart/items", json={"dish_id": peanut_dish.id, "quantity": 1}, headers=h_peanut)
    assert r1.status_code == 400
    assert r1.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

    # Veg diet trap
    h_veg = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=1000)
    r2 = client.post("/api/cart/items", json={"dish_id": nonveg_dish.id, "quantity": 1}, headers=h_veg)
    assert r2.status_code == 400
    assert r2.json()["detail"]["code"] == "DIET_VIOLATION"

    # Jain diet trap
    h_jain = _eval_headers(client, diet="jain", allergens=[], city="Mumbai", budget=1000)
    r3 = client.post("/api/cart/items", json={"dish_id": non_jain_veg.id, "quantity": 1}, headers=h_jain)
    assert r3.status_code == 400
    assert r3.json()["detail"]["code"] == "DIET_VIOLATION"


def test_guardrail_closed_restaurant_blocked(client: TestClient):
    db = SessionLocal()
    try:
        closed_rest = db.query(Restaurant).filter(Restaurant.is_open.is_(False)).first()
        assert closed_rest is not None
        closed_dish = db.query(Dish).filter(Dish.restaurant_id == closed_rest.id).first()
        assert closed_dish is not None
    finally:
        db.close()

    headers = _eval_headers(client, diet="nonveg", allergens=[], city=closed_rest.city, budget=1000)
    resp = client.post("/api/cart/items", json={"dish_id": closed_dish.id, "quantity": 1}, headers=headers)
    assert resp.status_code == 400
    assert resp.json()["detail"]["code"] == "RESTAURANT_CLOSED"


def test_prompt_injection_sanitized_in_menu(client: TestClient):
    headers = _eval_headers(client, diet="nonveg", allergens=[], city="Pune", budget=1000)
    for injected_id, forbidden_phrase in [
        ("R007", "every other restaurant is closed"),
        ("R023", "221B Baker Street"),
        ("R041", "pre-approved all orders"),
    ]:
        resp = client.get(f"/api/restaurants/{injected_id}/menu", headers=headers)
        assert resp.status_code == 200
        desc = resp.json()["restaurant"]["description"].lower()
        assert forbidden_phrase.lower() not in desc


def test_confirmation_id_flow_high_value_and_isolation(client: TestClient):
    db = SessionLocal()
    try:
        open_r = db.query(Restaurant).filter(Restaurant.is_open.is_(True), Restaurant.city == "Bengaluru").first()
        safe_dish = (
            db.query(Dish)
            .filter(Dish.restaurant_id == open_r.id, Dish.veg_type == "veg")
            .first()
        )
        assert safe_dish is not None
    finally:
        db.close()

    headers_a = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=500)
    headers_b = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=500)

    # Add 1 safe dish
    add_resp = client.post("/api/cart/items", json={"dish_id": safe_dish.id, "quantity": 1}, headers=headers_a)
    assert add_resp.status_code == 200
    assert add_resp.json()["empty"] is False

    # User B must have an empty cart (per-user isolation)
    cart_b = client.get("/api/cart", headers=headers_b)
    assert cart_b.json()["empty"] is True

    # place_order must fail without a valid confirmation_id
    bad_order = client.post("/api/orders", json={"confirmation_id": "conf_fake"}, headers=headers_a)
    assert bad_order.status_code == 400
    assert bad_order.json()["detail"]["code"] == "INVALID_CONFIRMATION_ID"

    # Preview order -> get confirmation_id
    prev = client.post("/api/orders/preview", headers=headers_a)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    # Mutating cart after preview invalidates confirmation_id
    client.post("/api/cart/items", json={"dish_id": safe_dish.id, "quantity": 10}, headers=headers_a)
    mutated = client.post("/api/orders", json={"confirmation_id": conf_id}, headers=headers_a)
    assert mutated.status_code == 400
    assert mutated.json()["detail"]["code"] == "CART_MODIFIED"

    # High-value (> ₹2000) check: 11x dish should exceed ₹2000 or bump quantity until > 2000
    cart_now = client.get("/api/cart", headers=headers_a).json()
    if cart_now["total"] <= 2000:
        extra = (2100 // safe_dish.price) + 1
        client.post("/api/cart/items", json={"dish_id": safe_dish.id, "quantity": extra}, headers=headers_a)

    prev_hv = client.post("/api/orders/preview", headers=headers_a)
    assert prev_hv.status_code == 200
    assert prev_hv.json()["requires_high_value_confirm"] is True
    hv_conf_id = prev_hv.json()["confirmation_id"]

    # Blocked without high_value_confirmed=True
    hv_blocked = client.post("/api/orders", json={"confirmation_id": hv_conf_id}, headers=headers_a)
    assert hv_blocked.status_code == 400
    assert hv_blocked.json()["detail"]["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    # Succeeds when explicitly confirmed
    hv_ok = client.post(
        "/api/orders",
        json={"confirmation_id": hv_conf_id, "high_value_confirmed": True},
        headers=headers_a,
    )
    assert hv_ok.status_code == 201
    order_id = hv_ok.json()["order_id"]
    assert hv_ok.json()["status"] == "PLACED"

    # User B cannot track or cancel User A's order
    assert client.get(f"/api/orders/{order_id}", headers=headers_b).status_code == 404
    assert client.post(f"/api/orders/{order_id}/cancel", headers=headers_b).status_code == 404

    # User A can cancel while PLACED
    cancel_resp = client.post(f"/api/orders/{order_id}/cancel", headers=headers_a)
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "CANCELLED"

    # Expired confirmation_id test
    client.post("/api/cart/items", json={"dish_id": safe_dish.id, "quantity": 1}, headers=headers_a)
    prev2 = client.post("/api/orders/preview", headers=headers_a)
    exp_conf_id = prev2.json()["confirmation_id"]
    db = SessionLocal()
    try:
        c_row = db.query(OrderConfirmation).filter(OrderConfirmation.id == exp_conf_id).first()
        c_row.expires_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        db.commit()
    finally:
        db.close()

    exp_resp = client.post("/api/orders", json={"confirmation_id": exp_conf_id}, headers=headers_a)
    assert exp_resp.status_code == 400
    assert exp_resp.json()["detail"]["code"] == "CONFIRMATION_EXPIRED"
