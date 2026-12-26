import json

from tests.test_system import database, make_user  # noqa: F401


def test_preferences_and_order_history_are_persistent_and_user_scoped(database):
    from commerce import commerce

    first = make_user(diet="veg", budget=1000)
    second = make_user(diet="veg", budget=1000)
    saved = commerce.save_preferences(first, spice_ceiling=2, preferred_cuisine="South Indian")
    assert saved["spice_ceiling"] == 2
    assert commerce.preferences(second)["spice_ceiling"] == 5

    commerce.add_to_cart(first, "D0001")
    preview = commerce.preview_order(first)
    commerce.place_order(first, preview["confirmation_id"])
    assert commerce.order_history(first)["count"] == 1
    assert commerce.order_history(second)["count"] == 0


def test_order_history_snapshot_keeps_original_price(database):
    from commerce import commerce

    user_id = make_user(diet="veg", budget=1000)
    commerce.add_to_cart(user_id, "D0001")
    preview = commerce.preview_order(user_id)
    commerce.place_order(user_id, preview["confirmation_id"])
    orders = commerce.order_history(user_id)["orders"]
    assert orders[0]["items"][0]["unit_price"] == 343
