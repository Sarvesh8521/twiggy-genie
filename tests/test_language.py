from genie_language import _hindi_planner_text


def test_hinglish_budget_and_spice_normalization():
    text = _hindi_planner_text("300 ke andar kam teekha paneer order karo")
    assert "under 300" in text
    assert "less spicy" in text
    assert "paneer" in text


def test_hinglish_allergen_and_eta_normalization():
    text = _hindi_planner_text("peanuts mat daalna, 30 min mein pahunchna")
    assert "peanuts no" in text
    assert "within 30 minutes" in text


def test_hindi_food_terms_normalization():
    text = _hindi_planner_text("मुझे शाकाहारी पनीर चाहिए, मूंगफली बिना")
    assert "vegetarian" in text
    assert "paneer" in text
    assert "peanuts" in text
    assert "without" in text


def test_hinglish_hard_constraints_are_extracted():
    from genie_intent import _request_constraints

    constraints = _request_constraints(
        "2 paneer 300 ke andar kam teekha, peanuts mat daalna, 30 min mein"
    )
    assert constraints["budget"] == 300
    assert constraints["max_eta_minutes"] == 30
    assert constraints["vegetarian_only"] is False
    assert constraints["avoid_allergens"] == ["peanut"]
    assert constraints["quantity"] == 2


def test_hindi_vegetarian_and_allergen_constraints_are_extracted():
    from genie_intent import _request_constraints

    constraints = _request_constraints("मुझे शाकाहारी खाना चाहिए, मूंगफली बिना")
    assert constraints["vegetarian_only"] is True
    assert constraints["avoid_allergens"] == ["peanut"]


def test_follow_up_quantity_words_are_parsed():
    from genie_intent import _request_constraints

    assert _request_constraints("make it two")['quantity'] == 2
    assert _request_constraints("two paneer meals")['quantity'] == 2
    assert _request_constraints("make that 3")['quantity'] == 3


def test_short_veg_request_is_hard_constraint():
    from genie_intent import _request_constraints

    assert _request_constraints("order veg food")['vegetarian_only'] is True
