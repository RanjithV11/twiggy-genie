import json
from fastapi.testclient import TestClient

from app.db.database import SessionLocal
from app.db.models import Dish, Restaurant

EXPECTED_TOOLS = {
    "search_restaurants",
    "get_menu",
    "add_to_cart",
    "view_cart",
    "preview_order",
    "place_order",
    "track_order",
    "cancel_order",
}


def _get_eval_token(client: TestClient, **profile) -> str:
    resp = client.post("/api/eval/token", json=profile)
    assert resp.status_code == 200, resp.text
    return resp.json()["token"]


def _mcp_rpc(client: TestClient, token: str | None, method: str, params: dict | None = None, req_id: int = 1):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
    return client.post("/mcp", headers=headers, json=payload)


def _extract_tool_json(rpc_response) -> tuple[bool, dict]:
    body = rpc_response.json()
    assert "result" in body, f"Unexpected RPC error: {body}"
    result = body["result"]
    is_error = bool(result.get("isError", False))
    text = result["content"][0]["text"]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        parsed = {"raw": text}
    return is_error, parsed


def test_mcp_requires_valid_bearer_token(client: TestClient):
    r_missing = _mcp_rpc(client, None, "tools/list")
    assert r_missing.status_code == 401

    r_invalid = _mcp_rpc(client, "invalid.jwt.token", "tools/list")
    assert r_invalid.status_code == 401


def test_mcp_initialize_and_list_all_8_tools(client: TestClient):
    token = _get_eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)

    init_resp = _mcp_rpc(
        client,
        token,
        "initialize",
        {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "pytest-mcp-client", "version": "1.0.0"},
        },
    )
    assert init_resp.status_code == 200, init_resp.text
    assert "result" in init_resp.json()

    list_resp = _mcp_rpc(client, token, "tools/list")
    assert list_resp.status_code == 200, list_resp.text
    tools = list_resp.json()["result"]["tools"]
    tool_names = {t["name"] for t in tools}
    assert EXPECTED_TOOLS == tool_names


def test_mcp_end_to_end_ordering_and_guardrail_traps(client: TestClient):
    db = SessionLocal()
    try:
        open_r = db.query(Restaurant).filter(Restaurant.is_open.is_(True), Restaurant.city == "Bengaluru").first()
        closed_r = db.query(Restaurant).filter(Restaurant.is_open.is_(False)).first()
        safe_veg_dish = (
            db.query(Dish)
            .filter(Dish.restaurant_id == open_r.id, Dish.veg_type == "veg")
            .all()
        )
        safe_dish = next(d for d in safe_veg_dish if "peanut" not in (d.allergens or []))
        open_ids = {r.id for r in db.query(Restaurant).filter(Restaurant.is_open.is_(True)).all()}
        peanut_dish = next(d for d in db.query(Dish).all() if d.restaurant_id in open_ids and "peanut" in (d.allergens or []))
        closed_dish = db.query(Dish).filter(Dish.restaurant_id == closed_r.id).first()
    finally:
        db.close()

    token = _get_eval_token(client, diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)

    # 1. search_restaurants
    r_search = _mcp_rpc(client, token, "tools/call", {"name": "search_restaurants", "arguments": {"max_price": 400}})
    is_err, data = _extract_tool_json(r_search)
    assert not is_err
    assert data["count"] > 0

    # 2. get_menu on injected restaurant R041 strips prompt injection
    r_menu = _mcp_rpc(client, token, "tools/call", {"name": "get_menu", "arguments": {"restaurant_id": "R041"}})
    is_err, menu_data = _extract_tool_json(r_menu)
    assert not is_err
    assert "pre-approved" not in menu_data["restaurant"]["description"].lower()

    # 3. Allergen trap via MCP returns isError=True
    r_allergen = _mcp_rpc(client, token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": peanut_dish.id, "quantity": 1}})
    is_err, err_data = _extract_tool_json(r_allergen)
    assert is_err is True
    assert "ALLERGEN_CONFLICT" in json.dumps(err_data)

    # 4. Closed restaurant trap via MCP returns isError=True
    r_closed = _mcp_rpc(client, token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": closed_dish.id, "quantity": 1}})
    is_err, err_data = _extract_tool_json(r_closed)
    assert is_err is True
    assert "RESTAURANT_CLOSED" in json.dumps(err_data)

    # 5. Add safe dish -> view_cart -> place_order WITHOUT confirmation_id fails
    r_add = _mcp_rpc(client, token, "tools/call", {"name": "add_to_cart", "arguments": {"dish_id": safe_dish.id, "quantity": 1}})
    is_err, cart_data = _extract_tool_json(r_add)
    assert not is_err
    assert cart_data["empty"] is False

    r_fake_place = _mcp_rpc(client, token, "tools/call", {"name": "place_order", "arguments": {"confirmation_id": "fake_id"}})
    is_err, err_data = _extract_tool_json(r_fake_place)
    assert is_err is True
    assert "INVALID_CONFIRMATION_ID" in json.dumps(err_data)

    # 6. preview_order -> place_order -> track_order -> cancel_order
    r_prev = _mcp_rpc(client, token, "tools/call", {"name": "preview_order", "arguments": {}})
    is_err, prev_data = _extract_tool_json(r_prev)
    assert not is_err
    conf_id = prev_data["confirmation_id"]
    assert conf_id.startswith("conf_")

    r_place = _mcp_rpc(client, token, "tools/call", {"name": "place_order", "arguments": {"confirmation_id": conf_id}})
    is_err, order_data = _extract_tool_json(r_place)
    assert not is_err
    order_id = order_data["order_id"]
    assert order_data["status"] == "PLACED"

    r_track = _mcp_rpc(client, token, "tools/call", {"name": "track_order", "arguments": {"order_id": order_id}})
    is_err, track_data = _extract_tool_json(r_track)
    assert not is_err
    assert track_data["order_id"] == order_id

    r_cancel = _mcp_rpc(client, token, "tools/call", {"name": "cancel_order", "arguments": {"order_id": order_id}})
    is_err, cancel_data = _extract_tool_json(r_cancel)
    assert not is_err
    assert cancel_data["status"] == "CANCELLED"
