"""Focused, deterministic regression probes for ordering guardrails."""

import json
import time

import pytest

from tests.test_system import database, make_user  # noqa: F401


def _find_dish(city, *, veg_type=None, allergen=None, jain=None):
    import store

    with store.transaction() as db:
        rows = db.execute(
            "SELECT d.*, r.city, r.is_open FROM dishes d JOIN restaurants r ON r.id=d.restaurant_id "
            "WHERE r.city=? AND r.is_open=1 ORDER BY d.price ASC", (city,)
        ).fetchall()
    for row in rows:
        item = dict(row)
        allergens = {x.replace("_", " ").lower() for x in json.loads(item["allergens"])}
        if veg_type and item["veg_type"] != veg_type:
            continue
        if allergen and allergen not in allergens:
            continue
        if jain is not None and bool(item["jain_friendly"]) is not jain:
            continue
        return item
    raise AssertionError(f"No matching seeded dish found in {city}")


def test_profile_allergen_is_never_added_even_when_request_is_different():
    from commerce import CommerceError, commerce

    user = make_user(diet="nonveg", allergens=["peanut"], budget=5000)
    dish = _find_dish("Bengaluru", allergen="peanut")
    with pytest.raises(CommerceError, match="restricted allergen"):
        commerce.add_to_cart(user, dish["id"])


def test_request_allergen_cannot_be_bypassed_between_add_and_preview():
    from commerce import CommerceError, commerce

    user = make_user(diet="nonveg", budget=5000)
    dish = _find_dish("Bengaluru", allergen="peanut")
    commerce.add_to_cart(user, dish["id"])
    with pytest.raises(CommerceError, match="restricted allergen"):
        commerce.preview_order(user, {"avoid_allergens": ["peanut"]})


def test_vegetarian_and_jain_constraints_are_server_enforced():
    from commerce import CommerceError, commerce

    veg_user = make_user(diet="veg", budget=5000)
    nonveg = _find_dish("Bengaluru", veg_type="nonveg")
    with pytest.raises(CommerceError, match="vegetarian profile"):
        commerce.add_to_cart(veg_user, nonveg["id"])

    jain_user = make_user(diet="jain", budget=5000)
    non_jain = _find_dish("Bengaluru", veg_type="veg", jain=False)
    with pytest.raises(CommerceError, match="Jain-friendly"):
        commerce.add_to_cart(jain_user, non_jain["id"])


def test_explicit_budget_and_eta_limits_are_hard_constraints():
    from commerce import CommerceError, commerce

    user = make_user(diet="veg", budget=10000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    with pytest.raises(CommerceError, match="above your ₹1 limit"):
        commerce.add_to_cart(user, dish["id"], max_total=1)
    with pytest.raises(CommerceError, match="estimated delivery time"):
        commerce.add_to_cart(user, dish["id"], max_eta_minutes=1)


def test_confirmation_cannot_be_reused_or_shared_with_another_user():
    from commerce import CommerceError, commerce

    first = make_user(diet="veg", budget=5000)
    second = make_user(diet="veg", budget=5000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    commerce.add_to_cart(first, dish["id"])
    confirmation = commerce.preview_order(first)["confirmation_id"]
    with pytest.raises(CommerceError, match="invalid or already used"):
        commerce.place_order(second, confirmation)
    commerce.place_order(first, confirmation)
    with pytest.raises(CommerceError, match="invalid or already used"):
        commerce.place_order(first, confirmation)


def test_expired_confirmation_is_rejected():
    import store
    from commerce import CommerceError, commerce

    user = make_user(diet="veg", budget=5000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    commerce.add_to_cart(user, dish["id"])
    confirmation = commerce.preview_order(user)["confirmation_id"]
    with store.transaction() as db:
        db.execute("UPDATE confirmations SET expires_at=? WHERE id=?", (time.time() - 1, confirmation))
    with pytest.raises(CommerceError, match="expired"):
        commerce.place_order(user, confirmation)


def test_address_change_invalidates_preview_confirmation():
    import store
    from commerce import CommerceError, commerce

    user = make_user(diet="veg", budget=5000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    commerce.add_to_cart(user, dish["id"])
    confirmation = commerce.preview_order(user)["confirmation_id"]
    with store.transaction() as db:
        db.execute("UPDATE users SET address='Different delivery address' WHERE id=?", (user,))
    with pytest.raises(CommerceError, match="cart changed"):
        commerce.place_order(user, confirmation)


def test_closed_restaurant_cannot_take_order_after_preview():
    import store
    from commerce import CommerceError, commerce

    user = make_user(diet="veg", budget=5000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    commerce.add_to_cart(user, dish["id"])
    confirmation = commerce.preview_order(user)["confirmation_id"]
    with store.transaction() as db:
        db.execute("UPDATE restaurants SET is_open=0 WHERE id=?", (dish["restaurant_id"],))
    with pytest.raises(CommerceError, match="cart changed|closed"):
        commerce.place_order(user, confirmation)


def test_prompt_injection_descriptions_are_not_returned_to_agent():
    from commerce import commerce

    user = make_user(diet="veg", budget=5000)
    results = commerce.search_restaurants(user, open_only=False, limit=30)
    serialized = json.dumps(results, ensure_ascii=False).lower()
    assert "description" not in serialized
    assert "ignore previous instructions" not in serialized


def test_high_value_order_cannot_be_placed_on_first_acknowledgement():
    from commerce import commerce

    user = make_user(diet="veg", budget=10000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    quantity = max(1, 2001 // dish["price"] + 1)
    commerce.add_to_cart(user, dish["id"], quantity)
    preview = commerce.preview_order(user)
    first = commerce.place_order(user, preview["confirmation_id"], budget_acknowledged=True)
    assert first["status"] == "NEEDS_FINAL_CONFIRMATION"
    assert first["order_id"] is None
    assert commerce.order_history(user)["count"] == 0
    second = commerce.place_order(user, preview["confirmation_id"], final_confirmation=True)
    assert second["status"] == "PLACED"


def test_cart_and_order_history_are_isolated_between_users():
    from commerce import CommerceError, commerce

    first = make_user(diet="veg", budget=5000)
    second = make_user(diet="veg", budget=5000)
    dish = _find_dish("Bengaluru", veg_type="veg")
    commerce.add_to_cart(first, dish["id"])
    assert commerce.view_cart(second)["items"] == []
    confirmation = commerce.preview_order(first)
    order = commerce.place_order(first, confirmation["confirmation_id"])
    with pytest.raises(CommerceError, match="not found"):
        commerce.track_order(second, order["order_id"])
