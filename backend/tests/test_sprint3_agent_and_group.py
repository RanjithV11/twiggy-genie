from fastapi.testclient import TestClient

from app.agent.prompts import build_preference_memory
from app.db.database import SessionLocal
from app.db.models import Dish, Restaurant, User


def _eval_headers(client: TestClient, **profile) -> dict[str, str]:
    resp = client.post("/api/eval/token", json=profile)
    assert resp.status_code == 200, resp.text
    return {"Authorization": f"Bearer {resp.json()['token']}"}


def test_group_order_flow_and_friend_guardrails(client: TestClient):
    db = SessionLocal()
    try:
        open_r = db.query(Restaurant).filter(Restaurant.is_open.is_(True), Restaurant.city == "Bengaluru").first()
        dishes = db.query(Dish).filter(Dish.restaurant_id == open_r.id).all()
        safe_veg = next(d for d in dishes if d.veg_type == "veg" and not d.allergens)
        allergen_dish = next((d for d in dishes if d.allergens), None)
    finally:
        db.close()

    host_headers = _eval_headers(client, diet="veg", allergens=[], city="Bengaluru", budget=1000)

    # 1. Host creates a shareable group session
    s_resp = client.post(
        "/api/group/sessions",
        json={"restaurant_id": open_r.id, "title": "Team Lunch"},
        headers=host_headers,
    )
    assert s_resp.status_code == 201, s_resp.text
    code = s_resp.json()["code"]
    assert code.startswith("TWIG-")

    # 2. Friend opens shared link without auth
    pub = client.get(f"/api/group/sessions/{code}")
    assert pub.status_code == 200
    assert pub.json()["restaurant"]["id"] == open_r.id

    # 3. Friend's allergen trap is blocked in code
    if allergen_dish:
        bad_allergen = allergen_dish.allergens[0]
        r_block = client.post(
            f"/api/group/sessions/{code}/items",
            json={
                "friend_name": "Priya",
                "dish_id": allergen_dish.id,
                "quantity": 1,
                "friend_diet": "nonveg",
                "friend_allergens": [bad_allergen],
            },
        )
        assert r_block.status_code == 400
        assert r_block.json()["detail"]["code"] == "ALLERGEN_CONFLICT"

    # 4. Friend adds a safe dish -> appears in host's cart with added_by="Priya"
    r_add = client.post(
        f"/api/group/sessions/{code}/items",
        json={
            "friend_name": "Priya",
            "dish_id": safe_veg.id,
            "quantity": 2,
            "friend_diet": "veg",
            "friend_allergens": [],
        },
    )
    assert r_add.status_code == 200
    items = r_add.json()["cart"]["items"]
    assert any(i["dish_id"] == safe_veg.id and i["added_by"] == "Priya" and i["quantity"] == 2 for i in items)

    # 5. Host closes session, previews, and places the group order
    close_r = client.post(f"/api/group/sessions/{code}/close", headers=host_headers)
    assert close_r.status_code == 200
    assert close_r.json()["is_active"] is False

    prev = client.post("/api/orders/preview", headers=host_headers)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]
    placed = client.post("/api/orders", json={"confirmation_id": conf_id, "high_value_confirmed": True}, headers=host_headers)
    assert placed.status_code == 201


def test_preference_memory_and_chat_endpoint(client: TestClient):
    db = SessionLocal()
    try:
        open_r = db.query(Restaurant).filter(Restaurant.is_open.is_(True), Restaurant.city == "Hyderabad").first()
        safe_dish = next(d for d in db.query(Dish).filter(Dish.restaurant_id == open_r.id).all() if d.veg_type == "veg")
    finally:
        db.close()

    resp = client.post("/api/eval/token", json={"diet": "veg", "allergens": [], "city": "Hyderabad", "budget": 600})
    token = resp.json()["token"]
    user_id = resp.json()["user"]["id"]
    headers = {"Authorization": f"Bearer {token}"}

    # Place one order so preference memory has history
    client.post("/api/cart/items", json={"dish_id": safe_dish.id, "quantity": 1}, headers=headers)
    conf_id = client.post("/api/orders/preview", headers=headers).json()["confirmation_id"]
    assert client.post("/api/orders", json={"confirmation_id": conf_id}, headers=headers).status_code == 201

    db = SessionLocal()
    try:
        user = db.query(User).filter(User.id == user_id).first()
        mem = build_preference_memory(db, user)
        assert open_r.name in mem
        assert safe_dish.name in mem
    finally:
        db.close()

    # Chat endpoint responds cleanly even when no live LLM key is set in CI
    chat_r = client.post(
        "/api/chat",
        json={"messages": [{"role": "user", "content": "order my usual"}], "provider": "none"},
        headers=headers,
    )
    assert chat_r.status_code == 200
    assert "reply" in chat_r.json()
