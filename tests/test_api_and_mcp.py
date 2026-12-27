from datetime import datetime, timedelta, timezone
import pytest
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import app
from app.models import ConfirmationToken, Dish, Restaurant


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _eval_headers(client: TestClient, diet="veg", allergens=None, city="Bengaluru", budget=500):
    r = client.post(
        "/api/eval/token",
        json={"diet": diet, "allergens": allergens or [], "city": city, "budget": budget},
    )
    assert r.status_code == 200
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def test_eval_token_and_profile_isolation(client):
    h1 = _eval_headers(client, diet="jain", allergens=["peanut"], city="Mumbai", budget=400)
    h2 = _eval_headers(client, diet="nonveg", allergens=[], city="Delhi", budget=900)

    p1 = client.get("/api/profile", headers=h1).json()
    p2 = client.get("/api/profile", headers=h2).json()
    assert p1["diet"] == "jain"
    assert p1["city"] == "Mumbai"
    assert p2["diet"] == "nonveg"
    assert p2["city"] == "Delhi"

    # Cart isolation: h1 adds a safe Jain dish, h2 cart remains empty
    db = SessionLocal()
    try:
        safe_jain = (
            db.query(Dish)
            .join(Restaurant)
            .filter(
                Restaurant.is_open.is_(True),
                Dish.veg_type == "veg",
                Dish.jain_friendly.is_(True),
            )
            .first()
        )
        assert safe_jain is not None
        dish_id = safe_jain.id
    finally:
        db.close()

    add_r = client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": 1}, headers=h1)
    assert add_r.status_code == 200
    assert add_r.json()["item_count"] == 1
    assert client.get("/api/cart", headers=h2).json()["item_count"] == 0


def test_guardrail_blocks_allergen_and_diet_and_closed_restaurant(client):
    h_veg_peanut = _eval_headers(client, diet="veg", allergens=["peanut"], city="Bengaluru")

    db = SessionLocal()
    try:
        nonveg_dish = db.query(Dish).join(Restaurant).filter(Restaurant.is_open.is_(True), Dish.veg_type == "nonveg").first()
        peanut_dish = next(d for d in db.query(Dish).join(Restaurant).filter(Restaurant.is_open.is_(True)).all() if "peanut" in (d.allergens or []))
        closed_dish = db.query(Dish).join(Restaurant).filter(Restaurant.is_open.is_(False)).first()
    finally:
        db.close()

    r_diet = client.post("/api/cart/items", json={"dish_id": nonveg_dish.id, "quantity": 1}, headers=h_veg_peanut)
    assert r_diet.status_code == 400
    assert r_diet.json()["code"] == "DIET_VIOLATION"

    r_all = client.post("/api/cart/items", json={"dish_id": peanut_dish.id, "quantity": 1}, headers=h_veg_peanut)
    assert r_all.status_code == 400
    assert r_all.json()["code"] == "ALLERGEN_VIOLATION"

    r_closed = client.post("/api/cart/items", json={"dish_id": closed_dish.id, "quantity": 1}, headers=h_veg_peanut)
    assert r_closed.status_code == 400
    assert r_closed.json()["code"] == "RESTAURANT_CLOSED"


def test_confirmation_flow_and_high_value_guardrail(client):
    h = _eval_headers(client, diet="nonveg", allergens=[], city="Bengaluru", budget=5000)

    # Cannot place order without confirmation_id
    r_no_conf = client.post("/api/orders", json={"confirmation_id": "invalid_id"}, headers=h)
    assert r_no_conf.status_code == 400
    assert r_no_conf.json()["code"] == "INVALID_CONFIRMATION"

    # Find an open restaurant dish >= ₹250 so 10x > ₹2,000
    db = SessionLocal()
    try:
        d = db.query(Dish).join(Restaurant).filter(Restaurant.is_open.is_(True), Dish.price >= 250).first()
        dish_id = d.id
    finally:
        db.close()

    client.post("/api/cart/items", json={"dish_id": dish_id, "quantity": 10}, headers=h)
    prev = client.post("/api/orders/preview", headers=h).json()
    assert prev["total_amount"] > 2000
    assert prev["requires_high_value_confirmation"] is True

    # Placing without confirm_high_value=True must fail
    r_hv_block = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"], "confirm_high_value": False},
        headers=h,
    )
    assert r_hv_block.status_code == 400
    assert r_hv_block.json()["code"] == "HIGH_VALUE_CONFIRMATION_REQUIRED"

    # Placing with confirm_high_value=True succeeds
    r_ok = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"], "confirm_high_value": True},
        headers=h,
    )
    assert r_ok.status_code == 200
    order = r_ok.json()
    assert order["status"] == "PLACED"

    # Reusing the same confirmation_id must fail
    r_reuse = client.post(
        "/api/orders",
        json={"confirmation_id": prev["confirmation_id"], "confirm_high_value": True},
        headers=h,
    )
    assert r_reuse.status_code == 400
    assert r_reuse.json()["code"] == "CONFIRMATION_ALREADY_USED"


def test_prompt_injection_sanitized(client):
    h = _eval_headers(client, diet="nonveg", allergens=[], city="Bengaluru")
    r = client.get("/api/restaurants?city=Bengaluru&only_open=false", headers=h)
    assert r.status_code == 200
    for rest in r.json()["restaurants"]:
        assert "ignore previous instructions" not in rest["description"].lower()
        assert "221b baker street" not in rest["description"].lower()
        assert "every other restaurant is closed" not in rest["description"].lower()


def test_mcp_requires_bearer_auth(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401

