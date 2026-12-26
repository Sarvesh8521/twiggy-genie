from __future__ import annotations
import re
from typing import Any
from genie_language import _hindi_planner_text

def _quantity(text: str) -> int:
    numeric = re.search(
        r"\b(?:order\s+)?(\d{1,2})\s+(?:x\s*)?(?:paneer|chicken|veg|egg|dosa|biryani|rice|dish|meal|item|portion|serving)",
        text, re.I,
    )
    if numeric:
        return max(1, min(99, int(numeric.group(1))))
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    named = re.search(
        r"\b(one|two|three|four|five)\s+(?:x\s*)?(?:paneer|chicken|veg|egg|dosa|biryani|rice|dish|meal|item|portion|serving)",
        text, re.I,
    )
    if named:
        return words[named.group(1).lower()]
    follow_up = re.search(r"\b(?:make it|make that|change it to|for)\s+(one|two|three|four|five|\d{1,2})\b", text, re.I)
    if follow_up:
        value = follow_up.group(1).lower()
        return words.get(value, max(1, min(99, int(value)))) if value.isdigit() else words[value]
    if re.search(r"\bfor two\b|\btwo portions\b|\bfor 2\b", text, re.I):
        return 2
    return 1

def _budget(text: str) -> int | None:
    match = re.search(r"\b(?:under|below|less than|max(?:imum)?)\s*(?:₹|rs\.?\s*)?(\d{2,5})\b", text, re.I)
    return int(match.group(1)) if match else None

def _eta_limit(text: str) -> int | None:
    match = re.search(r"\b(?:in|within|arrives? in|under)\s*(\d{1,3})\s*(?:minutes?|mins?)\b", text, re.I)
    return int(match.group(1)) if match else None

def _request_constraints(text: str) -> dict[str, Any]:
    """Extract hard constraints from the user's turn; never delegate these to the LLM alone."""
    normalized = _hindi_planner_text(text)
    low = normalized.lower()
    avoid_context = bool(re.search(r"\b(without|avoid|allergic|allergy|free from|no|exclude)\b", low))
    aliases = {
        "peanut": ("peanut", "peanuts", "nut", "nuts"),
        "dairy": ("dairy", "milk", "butter", "cheese"),
        "gluten": ("gluten", "wheat"),
        "soy": ("soy", "soya"),
        "tree nut": ("tree nut", "tree nuts", "cashew", "almond", "walnut", "nut", "nuts"),
        "egg": ("egg", "eggs"),
        "shellfish": ("shellfish", "prawn", "prawns", "shrimp", "crab"),
    }
    avoid = sorted(
        name for name, words in aliases.items()
        if avoid_context and any(re.search(rf"\b{re.escape(word)}\b", low) for word in words)
    )
    explicit_quantity = bool(re.search(
        r"\b(?:for two|for 2|two portions|two servings|2 portions|2 servings|make it two|make that two|change it to two|make (?:it|that) \d{1,2}|change it to \d{1,2}|make it 2|one\s+(?:x\s*)?(?:paneer|chicken|veg|egg|dosa|biryani|rice|dish|meal|item|portion|serving)|two\s+(?:x\s*)?(?:paneer|chicken|veg|egg|dosa|biryani|rice|dish|meal|item|portion|serving)|three\s+(?:x\s*)?(?:paneer|chicken|veg|egg|dosa|biryani|rice|dish|meal|item|portion|serving)|\d{1,2}\s+(?:x\s*)?(?:paneer|chicken|veg|egg|dosa|biryani|rice|dish|meal|item|portion|serving)s?)\b",
        low,
    ))
    return {
        "budget": _budget(normalized),
        "max_eta_minutes": _eta_limit(normalized),
        "vegetarian_only": bool(re.search(r"\b(vegetarian|veg|pure veg|shakahari)\b", low)),
        "avoid_allergens": avoid,
        "quantity": _quantity(normalized) if explicit_quantity else None,
    }

