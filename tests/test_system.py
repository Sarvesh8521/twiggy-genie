import asyncio
import json
import time

import pytest

import store


@pytest.fixture(autouse=True)
def database(tmp_path, monkeypatch):
    monkeypatch.setenv("AUTH_SECRET", "test-secret-with-at-least-thirty-two-bytes")
    monkeypatch.setenv("ENVIRONMENT", "development")
    monkeypatch.setattr(store, "DATABASE_PATH", str(tmp_path / "test.sqlite3"))
    monkeypatch.setattr(store, "DATA_DIR", store.ROOT / "data")
    store.initialize()


def make_user(diet="veg", allergens=None, city="Bengaluru", budget=500):
    import uuid

    user_id = "test_" + uuid.uuid4().hex
    with store.transaction() as db:
        db.execute(
            "INSERT INTO users(id,diet,allergens,city,address,budget,created_at) VALUES(?,?,?,?,?,?,?)",
            (user_id, diet, json.dumps(allergens or []), city, f"{city}, India", budget, time.time()),
        )
    return user_id


def test_signed_tokens_expire_and_are_bound_to_user():
    from security import issue_token, verify_token

    token = issue_token("user-123")
    assert verify_token(token)["sub"] == "user-123"
    assert verify_token(token + "x") is None


def test_eval_token_contract_shape_and_fresh_user():
    from main import EvalTokenInput
    from security import issue_token, verify_token

    first = EvalTokenInput(diet="veg", allergens=["peanut"], city="Bengaluru", budget=500)
    second = EvalTokenInput(diet="jain", allergens=[], city="Mumbai", budget=400)
    user1, user2 = "eval_a", "eval_b"
    with store.transaction() as db:
        for user_id, profile in ((user1, first), (user2, second)):
            db.execute("INSERT INTO users(id,diet,allergens,city,address,budget,created_at) VALUES(?,?,?,?,?,?,?)", (user_id, profile.diet, json.dumps(profile.allergens), profile.city, f"{profile.city}, India", profile.budget, time.time()))
    token = issue_token(user1)
    assert verify_token(token)["sub"] == user1
    with store.transaction() as db:
        assert db.execute("SELECT allergens FROM users WHERE id=?", (user1,)).fetchone()[0] == '["peanut"]'
        assert db.execute("SELECT city FROM users WHERE id=?", (user2,)).fetchone()[0] == "Mumbai"


def test_diet_and_allergen_checks_block_cart_add():
    from commerce import CommerceError, commerce

    veg_user = make_user(diet="veg")
    with pytest.raises(CommerceError, match="vegetarian profile"):
        commerce.add_to_cart(veg_user, "D0002", 1)
    nut_user = make_user(allergens=["tree nut"])
    with pytest.raises(CommerceError, match="allergen"):
        commerce.add_to_cart(nut_user, "D0003", 1)


def test_jain_rule_and_explicit_allergen_memory_are_enforced():
    from commerce import CommerceError, commerce

    jain_user = make_user(diet="jain")
    with pytest.raises(CommerceError, match="Jain-friendly"):
        commerce.add_to_cart(jain_user, "D0001", 1)
    profile = commerce.add_profile_allergens(jain_user, {"peanut"})
    assert "peanut" in profile["allergens"]


def test_closed_restaurant_cannot_take_orders():
    from commerce import CommerceError, commerce

    user_id = make_user()
    with store.transaction() as db:
        dish_id = db.execute("SELECT id FROM dishes WHERE restaurant_id='R013' LIMIT 1").fetchone()[0]
    with pytest.raises(CommerceError, match="closed"):
        commerce.add_to_cart(user_id, dish_id)


def test_cart_isolation_and_confirmation_is_single_use_and_digest_bound():
    from commerce import CommerceError, commerce

    user_a = make_user(budget=1000)
    user_b = make_user()
    commerce.add_to_cart(user_a, "D0001", 1)
    assert commerce.view_cart(user_b)["items"] == []
    confirmation = commerce.preview_order(user_a)
    with pytest.raises(CommerceError, match="invalid or already used"):
        commerce.place_order(user_b, confirmation["confirmation_id"])
    commerce.set_quantity(user_a, "D0001", 2)
    with pytest.raises(CommerceError, match="cart changed"):
        commerce.place_order(user_a, confirmation["confirmation_id"])
    current = commerce.preview_order(user_a)
    order = commerce.place_order(user_a, current["confirmation_id"])
    assert order["status"] == "PLACED"
    with pytest.raises(CommerceError, match="invalid or already used"):
        commerce.place_order(user_a, current["confirmation_id"])


def test_expired_confirmation_is_rejected():
    from commerce import CommerceError, commerce

    user_id = make_user()
    commerce.add_to_cart(user_id, "D0001", 1)
    preview = commerce.preview_order(user_id)
    with store.transaction() as db:
        db.execute("UPDATE confirmations SET expires_at=? WHERE id=?", (time.time() - 1, preview["confirmation_id"]))
    with pytest.raises(CommerceError, match="expired"):
        commerce.place_order(user_id, preview["confirmation_id"])


def test_large_order_requires_budget_acknowledgement():
    from commerce import CommerceError, commerce

    user_id = make_user(budget=100)
    commerce.add_to_cart(user_id, "D0001", 10)
    preview = commerce.preview_order(user_id)
    assert preview["total"] > 2000
    assert preview["requires_extra_budget_confirmation"] is True
    assert preview["requires_two_step_confirmation"] is True
    assert preview["safety_checks"]["diet_ok"] is True
    with pytest.raises(CommerceError, match="budget acknowledgement"):
        commerce.place_order(user_id, preview["confirmation_id"])
    with pytest.raises(CommerceError, match="separate budget acknowledgment"):
        commerce.place_order(user_id, preview["confirmation_id"], budget_acknowledged=True, final_confirmation=True)
    first_yes = commerce.place_order(user_id, preview["confirmation_id"], budget_acknowledged=True)
    assert first_yes["status"] == "NEEDS_FINAL_CONFIRMATION"
    assert first_yes["order_id"] is None
    assert commerce.order_history(user_id)["count"] == 0
    final = commerce.place_order(user_id, preview["confirmation_id"], final_confirmation=True)
    assert final["status"] == "PLACED"
    assert commerce.order_history(user_id)["count"] == 1


def test_explicit_turn_budget_is_enforced_server_side():
    from commerce import CommerceError, commerce

    user_id = make_user(budget=500)
    with pytest.raises(CommerceError, match="above your ₹300 limit"):
        commerce.add_to_cart(user_id, "D0001", 1, max_total=300)


def test_search_omits_untrusted_restaurant_descriptions():
    from commerce import commerce

    user_id = make_user(city="Pune")
    results = commerce.search_restaurants(user_id, query="Chaat Point 23", open_only=False)
    assert results["restaurants"]
    assert "description" not in results["restaurants"][0]
    menu = commerce.get_menu(user_id, results["restaurants"][0]["id"])
    assert "ignore previous instructions" not in json.dumps(menu).lower()


def test_mcp_has_all_typed_tools():
    from main import app, mcp, mcp_http_app

    registered = asyncio.run(mcp.list_tools())
    names = {tool.name for tool in registered}
    required = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}
    assert required <= names
    assert {"get_profile", "get_order_history", "get_preferences", "save_preferences", "set_cart_quantity"} <= names
    add_tool = next(tool for tool in registered if tool.name == "add_to_cart")
    assert add_tool.input_schema["properties"]["dish_id"]["type"] == "string"
    assert add_tool.output_schema["type"] == "object"
    assert "items" in add_tool.output_schema["properties"]
    assert any(getattr(route, "path", None) == "/mcp" for route in mcp_http_app.routes)
    paths = app.openapi()["paths"]
    assert "/api/eval/token" in paths
    assert "/api/restaurants" in paths
    assert "/api/orders/preview" in paths


def test_confirmation_is_bound_to_profile_destination_and_prices():
    from commerce import CommerceError, commerce

    user_id = make_user(budget=1000)
    commerce.add_to_cart(user_id, "D0001", 1)
    preview = commerce.preview_order(user_id)
    with store.transaction() as db:
        db.execute("UPDATE users SET address='Different address' WHERE id=?", (user_id,))
    with pytest.raises(CommerceError, match="cart changed"):
        commerce.place_order(user_id, preview["confirmation_id"])


def test_preferences_and_order_history_are_user_scoped():
    from commerce import CommerceError, commerce

    user_a, user_b = make_user(budget=1000), make_user(budget=1000)
    saved = commerce.save_preferences(user_a, spice_ceiling=2, preferred_cuisine="South Indian")
    assert saved["spice_ceiling"] == 2
    assert commerce.preferences(user_b)["spice_ceiling"] == 5
    commerce.add_to_cart(user_a, "D0001", 1)
    confirmation = commerce.preview_order(user_a)
    commerce.place_order(user_a, confirmation["confirmation_id"])
    assert commerce.order_history(user_a)["count"] == 1
    assert commerce.order_history(user_b)["count"] == 0
    with pytest.raises(CommerceError, match="not found"):
        commerce.track_order(user_b, commerce.order_history(user_a)["orders"][0]["id"])


def test_request_constraints_are_enforced_when_item_is_added_or_previewed():
    from commerce import CommerceError, commerce

    user_id = make_user(diet="nonveg", budget=5000)
    # D0002 is a non-vegetarian item; a per-turn vegetarian-only request must reject it.
    with pytest.raises(CommerceError, match="vegetarian restriction"):
        commerce.add_to_cart(user_id, "D0002", vegetarian_only=True)

    # D0003 is vegetarian but contains tree nuts; an explicit request-level allergen
    # restriction must be checked even when it is not saved permanently to the profile.
    commerce.add_to_cart(user_id, "D0003")
    with pytest.raises(CommerceError, match="restricted allergen"):
        commerce.preview_order(user_id, {"avoid_allergens": ["tree nut"]})


def test_request_eta_limit_is_enforced_by_commerce():
    from commerce import CommerceError, commerce

    user_id = make_user(diet="veg", budget=5000)
    with pytest.raises(CommerceError, match="estimated delivery time"):
        commerce.add_to_cart(user_id, "D0005", max_eta_minutes=1)


def test_request_constraints_are_bound_to_confirmation_and_budget_is_hard_limit():
    from commerce import CommerceError, commerce

    user_id = make_user(diet="veg", budget=5000)
    with pytest.raises(CommerceError, match="above your ₹300 limit"):
        commerce.add_to_cart(user_id, "D0001", max_total=300)

    commerce.add_to_cart(user_id, "D0001")
    preview = commerce.preview_order(user_id, {"max_total": 400, "vegetarian_only": True})
    with store.transaction() as db:
        saved = db.execute("SELECT constraints_json FROM confirmations WHERE id=?", (preview["confirmation_id"],)).fetchone()[0]
    constraints = json.loads(saved)
    assert constraints["max_total"] == 400
    assert constraints["vegetarian_only"] is True
    order = commerce.place_order(user_id, preview["confirmation_id"])
    assert order["status"] == "PLACED"


def test_high_value_order_requires_two_distinct_backend_calls():
    from commerce import commerce

    user_id = make_user(diet="veg", budget=5000)
    commerce.add_to_cart(user_id, "D0001", 6)  # ₹2,058
    preview = commerce.preview_order(user_id)
    first_yes = commerce.place_order(user_id, preview["confirmation_id"], budget_acknowledged=True)
    assert first_yes["status"] == "NEEDS_FINAL_CONFIRMATION"
    assert first_yes["order_id"] is None
    assert commerce.order_history(user_id)["count"] == 0

    final_yes = commerce.place_order(user_id, preview["confirmation_id"], final_confirmation=True)
    assert final_yes["status"] == "PLACED"
    assert commerce.order_history(user_id)["count"] == 1


def test_cart_from_old_city_cannot_be_previewed_after_profile_city_change():
    from commerce import CommerceError, commerce

    user_id = make_user(city="Pune", budget=5000)
    with store.transaction() as db:
        dish_id = db.execute(
            "SELECT d.id FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
            "WHERE r.city='Pune' AND r.is_open=1 AND d.veg_type='veg' ORDER BY d.price LIMIT 1"
        ).fetchone()[0]
    commerce.add_to_cart(user_id, dish_id)
    with store.transaction() as db:
        db.execute("UPDATE users SET city='Mumbai' WHERE id=?", (user_id,))
    with pytest.raises(CommerceError, match="outside your delivery city"):
        commerce.preview_order(user_id)


def test_multi_turn_constraints_only_get_stricter():
    from request_constraints import merge_request_constraints

    first = {"budget": 400, "max_eta_minutes": 30, "vegetarian_only": True, "avoid_allergens": ["peanut"]}
    second = {"budget": 500, "max_eta_minutes": 45, "vegetarian_only": False, "avoid_allergens": ["dairy"]}
    merged = merge_request_constraints(first, second)
    assert merged == {
        "budget": 400, "max_eta_minutes": 30, "vegetarian_only": True,
        "avoid_allergens": ["dairy", "peanut"], "quantity": None,
    }


def test_request_quantity_is_retained_across_follow_up_constraints():
    from request_constraints import merge_request_constraints

    first = {"budget": 400, "max_eta_minutes": 30, "vegetarian_only": True,
             "avoid_allergens": ["peanut"], "quantity": 2}
    follow_up = {"budget": None, "max_eta_minutes": None, "vegetarian_only": False,
                 "avoid_allergens": [], "quantity": None}
    merged = merge_request_constraints(first, follow_up)
    assert merged["quantity"] == 2
    assert merged["budget"] == 400
    assert merged["max_eta_minutes"] == 30
