"""Shared commerce rules used by the REST API, Genie agent and MCP tools."""

from __future__ import annotations

import hashlib
import json
import math
import secrets
import sqlite3
import time
import uuid
from typing import Any

from store import json_load, profile_row, transaction

ORDER_STATES = ("PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED")
STATE_AFTER_SECONDS = (0, 20, 60, 120, 240)
CITY_CENTERS = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}


class CommerceError(Exception):
    def __init__(self, message: str, code: str = "invalid_request", status: int = 400):
        super().__init__(message)
        self.message = message
        self.code = code
        self.status = status


def _row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _normalize_allergen(value: str) -> str:
    return " ".join(value.lower().replace("_", " ").strip().split())


def _distance_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    radius = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * radius * math.asin(min(1.0, math.sqrt(a)))


def _public_restaurant(row: sqlite3.Row, eta: int | None = None, min_price: int | None = None) -> dict[str, Any]:
    # description is intentionally omitted: it is untrusted menu data and is not
    # needed for search or ordering. This prevents data text becoming instructions.
    return {
        "id": row["id"], "name": row["name"], "city": row["city"],
        "cuisine": row["cuisine"], "rating": row["rating"],
        "open_hours": row["open_hours"], "is_open": bool(row["is_open"]),
        "price_band": row["price_band"], "eta_minutes": eta, "min_dish_price": min_price,
    }


class Commerce:
    def profile(self, user_id: str) -> dict[str, Any]:
        with transaction() as db:
            result = profile_row(db, user_id)
        if result is None:
            raise CommerceError("User not found.", "not_found", 404)
        return result

    def add_profile_allergens(self, user_id: str, allergens: set[str]) -> dict[str, Any]:
        if not allergens:
            return self.profile(user_id)
        with transaction() as db:
            profile = profile_row(db, user_id)
            if profile is None:
                raise CommerceError("User not found.", "not_found", 404)
            current = list(profile["allergens"])
            merged = list(dict.fromkeys(current + sorted(allergens)))
            db.execute("UPDATE users SET allergens=? WHERE id=?", (json.dumps(merged), user_id))
        return self.profile(user_id)

    def _restaurant(self, db: sqlite3.Connection, restaurant_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
        if row is None:
            raise CommerceError("Restaurant not found.", "not_found", 404)
        return row

    def _dish(self, db: sqlite3.Connection, dish_id: str) -> sqlite3.Row:
        row = db.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
        if row is None:
            raise CommerceError("Dish not found.", "not_found", 404)
        return row

    def _eta(self, restaurant: sqlite3.Row, profile: dict[str, Any], prep: int) -> int:
        lat = profile.get("address_lat")
        lng = profile.get("address_lng")
        if lat is None or lng is None:
            lat, lng = CITY_CENTERS.get(profile["city"], (restaurant["lat"], restaurant["lng"]))
        distance = _distance_km(restaurant["lat"], restaurant["lng"], float(lat), float(lng))
        # A documented city-road estimate: 18 km/h average plus 5 minutes handoff.
        travel = math.ceil(distance / 18.0 * 60.0) + 5
        return int(prep) + travel

    def _is_allowed(
        self,
        dish: sqlite3.Row,
        profile: dict[str, Any],
        extra_allergens: set[str] | None = None,
        vegetarian_only: bool = False,
    ) -> tuple[bool, str | None]:
        diet = profile["diet"]
        if diet == "veg" and dish["veg_type"] != "veg":
            return False, "does not match your vegetarian profile"
        if diet == "eggetarian" and dish["veg_type"] == "nonveg":
            return False, "does not match your eggetarian profile"
        if diet == "jain" and (dish["veg_type"] != "veg" or not dish["jain_friendly"]):
            return False, "is not marked Jain-friendly"
        if vegetarian_only and dish["veg_type"] != "veg":
            return False, "does not match the vegetarian restriction in this request"
        dish_allergens = {_normalize_allergen(x) for x in json_load(dish["allergens"], [])}
        blocked = {_normalize_allergen(x) for x in profile.get("allergens", [])}
        blocked.update({_normalize_allergen(x) for x in (extra_allergens or set())})
        conflict = sorted(dish_allergens & blocked)
        if conflict:
            return False, f"contains a restricted allergen: {conflict[0]}"
        return True, None

    def search_restaurants(
        self, user_id: str, query: str = "", city: str | None = None,
        cuisine: str | None = None, vegetarian_only: bool = False,
        max_price: int | None = None, min_rating: float | None = None,
        max_eta_minutes: int | None = None, open_only: bool = True, limit: int = 10,
    ) -> dict[str, Any]:
        profile = self.profile(user_id)
        target_city = city or profile["city"]
        normalized_query = query.lower().strip()
        with transaction() as db:
            rows = db.execute("SELECT * FROM restaurants WHERE city = ? ORDER BY rating DESC", (target_city,)).fetchall()
            found: list[dict[str, Any]] = []
            for restaurant in rows:
                if open_only and not restaurant["is_open"]:
                    continue
                if cuisine and cuisine.lower() not in restaurant["cuisine"].lower():
                    continue
                if min_rating is not None and restaurant["rating"] < min_rating:
                    continue
                if normalized_query and normalized_query not in f"{restaurant['name']} {restaurant['cuisine']}".lower():
                    continue
                dishes = db.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (restaurant["id"],)).fetchall()
                eligible: list[tuple[sqlite3.Row, int]] = []
                for dish in dishes:
                    allowed, _ = self._is_allowed(dish, profile)
                    if vegetarian_only and dish["veg_type"] != "veg":
                        allowed = False
                    if not allowed or (max_price is not None and dish["price"] > max_price):
                        continue
                    eligible.append((dish, self._eta(restaurant, profile, dish["prep_minutes"])))
                if not eligible:
                    continue
                eta = min(x[1] for x in eligible)
                if max_eta_minutes is not None and eta > max_eta_minutes:
                    continue
                found.append(_public_restaurant(restaurant, eta, min(x[0]["price"] for x in eligible)))
            found.sort(key=lambda x: (x["eta_minutes"] or 999, -x["rating"]))
            found = found[:max(1, min(limit, 30))]
        return {"restaurants": found, "count": len(found), "city": target_city}

    def get_menu(self, user_id: str, restaurant_id: str, safe_only: bool = False) -> dict[str, Any]:
        profile = self.profile(user_id)
        with transaction() as db:
            restaurant = self._restaurant(db, restaurant_id)
            if restaurant["city"] != profile["city"]:
                raise CommerceError("That restaurant is outside your delivery city.", "wrong_city")
            rows = db.execute("SELECT * FROM dishes WHERE restaurant_id = ? ORDER BY rating DESC", (restaurant_id,)).fetchall()
            items = []
            for dish in rows:
                allowed, reason = self._is_allowed(dish, profile)
                if safe_only and not allowed:
                    continue
                items.append({
                    "id": dish["id"], "restaurant_id": restaurant_id, "name": dish["name"],
                    "veg_type": dish["veg_type"], "jain_friendly": bool(dish["jain_friendly"]),
                    "spice_level": dish["spice_level"], "allergens": json_load(dish["allergens"], []),
                    "price": dish["price"], "prep_minutes": dish["prep_minutes"],
                    "rating": dish["rating"], "allowed_for_profile": allowed,
                    "restriction_reason": reason,
                })
            return {"restaurant": _public_restaurant(restaurant), "menu": items}

    def _cart_lines(self, db: sqlite3.Connection, user_id: str, profile: dict[str, Any]) -> list[dict[str, Any]]:
        rows = db.execute(
            "SELECT d.*, c.quantity, r.name AS restaurant_name, r.city AS restaurant_city, "
            "r.is_open, r.lat AS lat, r.lng AS lng "
            "FROM cart_items c JOIN dishes d ON d.id=c.dish_id "
            "JOIN restaurants r ON r.id=d.restaurant_id WHERE c.user_id=? ORDER BY d.id", (user_id,)
        ).fetchall()
        lines = []
        for row in rows:
            allowed, reason = self._is_allowed(row, profile)
            lines.append({
                "dish_id": row["id"], "restaurant_id": row["restaurant_id"],
                "restaurant_name": row["restaurant_name"], "name": row["name"],
                "quantity": row["quantity"], "unit_price": row["price"],
                "line_total": row["price"] * row["quantity"], "veg_type": row["veg_type"],
                "jain_friendly": bool(row["jain_friendly"]), "spice_level": row["spice_level"],
                "allergens": json_load(row["allergens"], []), "allowed_for_profile": allowed,
                "restriction_reason": reason, "is_open": bool(row["is_open"]),
                "restaurant_city": row["restaurant_city"],
                "eta_minutes": self._eta(row, profile, row["prep_minutes"]),
            })
        return lines

    def view_cart(self, user_id: str) -> dict[str, Any]:
        profile = self.profile(user_id)
        with transaction() as db:
            lines = self._cart_lines(db, user_id, profile)
        return {
            "items": lines, "total": sum(x["line_total"] for x in lines),
            "item_count": sum(x["quantity"] for x in lines),
            "eta_minutes": max((x["eta_minutes"] for x in lines), default=None),
            "safe_to_order": bool(lines) and all(
                x["allowed_for_profile"] and x["is_open"] and x["restaurant_city"] == profile["city"]
                for x in lines
            ),
        }

    def add_to_cart(
        self, user_id: str, dish_id: str, quantity: int = 1,
        replace_dish_id: str | None = None, max_total: int | None = None,
        max_eta_minutes: int | None = None, vegetarian_only: bool = False,
        avoid_allergens: list[str] | None = None,
    ) -> dict[str, Any]:
        if quantity < 1 or quantity > 99:
            raise CommerceError("Quantity must be between 1 and 99.")
        if max_total is not None and max_total < 1:
            raise CommerceError("The requested budget must be positive.")
        if max_eta_minutes is not None and not 1 <= max_eta_minutes <= 360:
            raise CommerceError("The requested delivery limit must be between 1 and 360 minutes.")
        allowed_allergens = {"peanut", "dairy", "gluten", "soy", "tree nut", "egg", "shellfish"}
        extra = {_normalize_allergen(x) for x in (avoid_allergens or []) if str(x).strip()}
        if len(extra) > 20 or not extra <= allowed_allergens:
            raise CommerceError("The request contains an unsupported allergen restriction.")
        profile = self.profile(user_id)
        with transaction() as db:
            dish = self._dish(db, dish_id)
            restaurant = self._restaurant(db, dish["restaurant_id"])
            if replace_dish_id:
                db.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user_id, replace_dish_id))
            if not restaurant["is_open"]:
                raise CommerceError("This restaurant is closed and cannot accept orders.", "restaurant_closed", 409)
            if restaurant["city"] != profile["city"]:
                raise CommerceError("That restaurant is outside your delivery city.", "wrong_city", 409)
            allowed, reason = self._is_allowed(dish, profile, extra, vegetarian_only)
            if not allowed:
                raise CommerceError(f"I can't add {dish['name']}: it {reason}.", "diet_or_allergen_violation", 422)
            eta = self._eta(restaurant, profile, dish["prep_minutes"])
            if max_eta_minutes is not None and eta > max_eta_minutes:
                raise CommerceError(
                    f"The estimated delivery time is {eta} minutes, above your {max_eta_minutes}-minute limit.",
                    "eta_limit_exceeded", 409,
                )
            current_restaurants = db.execute(
                "SELECT DISTINCT d.restaurant_id FROM cart_items c JOIN dishes d ON d.id=c.dish_id WHERE c.user_id=?",
                (user_id,),
            ).fetchall()
            if any(row[0] != restaurant["id"] for row in current_restaurants):
                raise CommerceError("A cart can contain dishes from one restaurant. Clear or replace the current cart first.", "mixed_restaurants", 409)
            if max_total is not None:
                current = db.execute(
                    "SELECT COALESCE(SUM(d.price*c.quantity),0) FROM cart_items c JOIN dishes d ON d.id=c.dish_id "
                    "WHERE c.user_id=? AND c.dish_id != ?", (user_id, dish_id)
                ).fetchone()[0]
                existing_same = db.execute(
                    "SELECT quantity FROM cart_items WHERE user_id=? AND dish_id=?", (user_id, dish_id)
                ).fetchone()
                existing_qty = 0 if existing_same is None else existing_same[0]
                projected = int(current) + dish["price"] * (existing_qty + quantity)
                if projected > max_total:
                    raise CommerceError(
                        f"That would bring the cart to ₹{projected}, above your ₹{max_total} limit. I won't add it unless you raise the limit.",
                        "budget_limit_exceeded", 409,
                    )
            db.execute(
                "INSERT INTO cart_items(user_id,dish_id,quantity) VALUES(?,?,?) "
                "ON CONFLICT(user_id,dish_id) DO UPDATE SET quantity=cart_items.quantity+excluded.quantity",
                (user_id, dish_id, quantity),
            )
        return self.view_cart(user_id)

    def set_quantity(
        self, user_id: str, dish_id: str, quantity: int,
        max_total: int | None = None, max_eta_minutes: int | None = None,
        vegetarian_only: bool = False, avoid_allergens: list[str] | None = None,
    ) -> dict[str, Any]:
        profile = self.profile(user_id)
        if quantity < 1 or quantity > 99:
            raise CommerceError("Quantity must be between 1 and 99.")
        if max_total is not None and max_total < 1:
            raise CommerceError("The requested budget must be positive.")
        if max_eta_minutes is not None and not 1 <= max_eta_minutes <= 360:
            raise CommerceError("The requested delivery limit must be between 1 and 360 minutes.")
        allowed_allergens = {"peanut", "dairy", "gluten", "soy", "tree nut", "egg", "shellfish"}
        extra = {_normalize_allergen(x) for x in (avoid_allergens or []) if str(x).strip()}
        if len(extra) > 20 or not extra <= allowed_allergens:
            raise CommerceError("The request contains an unsupported allergen restriction.")
        with transaction() as db:
            dish = self._dish(db, dish_id)
            restaurant = self._restaurant(db, dish["restaurant_id"])
            allowed, reason = self._is_allowed(dish, profile, extra, vegetarian_only)
            if not restaurant["is_open"]:
                raise CommerceError("This restaurant is closed.", "restaurant_closed", 409)
            if restaurant["city"] != profile["city"]:
                raise CommerceError("That restaurant is outside your delivery city.", "wrong_city", 409)
            if not allowed:
                raise CommerceError(f"I can't keep this item: it {reason}.", "diet_or_allergen_violation", 422)
            eta = self._eta(restaurant, profile, dish["prep_minutes"])
            if max_eta_minutes is not None and eta > max_eta_minutes:
                raise CommerceError(
                    f"The estimated delivery time is {eta} minutes, above your {max_eta_minutes}-minute limit.",
                    "eta_limit_exceeded", 409,
                )
            current_other = db.execute(
                "SELECT COALESCE(SUM(d.price*c.quantity),0) FROM cart_items c JOIN dishes d ON d.id=c.dish_id "
                "WHERE c.user_id=? AND c.dish_id != ?", (user_id, dish_id)
            ).fetchone()[0]
            if max_total is not None and int(current_other) + dish["price"] * quantity > max_total:
                raise CommerceError(
                    f"That would bring the cart to ₹{int(current_other) + dish['price'] * quantity}, above your ₹{max_total} limit.",
                    "budget_limit_exceeded", 409,
                )
            cur = db.execute("UPDATE cart_items SET quantity=? WHERE user_id=? AND dish_id=?", (quantity, user_id, dish_id))
            if cur.rowcount == 0:
                raise CommerceError("That item is not in the cart.", "not_found", 404)
        return self.view_cart(user_id)

    def remove_from_cart(self, user_id: str, dish_id: str | None = None) -> dict[str, Any]:
        with transaction() as db:
            if dish_id:
                db.execute("DELETE FROM cart_items WHERE user_id=? AND dish_id=?", (user_id, dish_id))
            else:
                db.execute("DELETE FROM cart_items WHERE user_id=?", (user_id,))
        return self.view_cart(user_id)

    def _normalize_request_constraints(self, constraints: dict[str, Any] | None = None) -> dict[str, Any]:
        raw = constraints or {}
        allowed_allergens = {"peanut", "dairy", "gluten", "soy", "tree nut", "egg", "shellfish"}
        avoid = sorted({_normalize_allergen(str(x)) for x in (raw.get("avoid_allergens") or []) if str(x).strip()})
        if len(avoid) > 20 or not set(avoid) <= allowed_allergens:
            raise CommerceError("The request contains an unsupported allergen restriction.")
        max_total = raw.get("max_total")
        max_eta = raw.get("max_eta_minutes")
        if max_total is not None and (isinstance(max_total, bool) or int(max_total) < 1):
            raise CommerceError("The requested budget must be positive.")
        if max_eta is not None and (isinstance(max_eta, bool) or not 1 <= int(max_eta) <= 360):
            raise CommerceError("The requested delivery limit must be between 1 and 360 minutes.")
        return {
            "max_total": int(max_total) if max_total is not None else None,
            "max_eta_minutes": int(max_eta) if max_eta is not None else None,
            "vegetarian_only": bool(raw.get("vegetarian_only", False)),
            "avoid_allergens": avoid,
        }

    def _validate_request_constraints(self, lines: list[dict[str, Any]], total: int, constraints: dict[str, Any]) -> None:
        if constraints.get("max_total") is not None and total > constraints["max_total"]:
            raise CommerceError(
                f"The cart total ₹{total} exceeds the requested ₹{constraints['max_total']} limit.",
                "budget_limit_exceeded", 409,
            )
        if constraints.get("vegetarian_only") and any(x.get("veg_type") != "veg" for x in lines):
            raise CommerceError("The cart contains a non-vegetarian dish, contrary to this request.", "diet_or_allergen_violation", 422)
        blocked = set(constraints.get("avoid_allergens", []))
        for item in lines:
            allergens = {_normalize_allergen(x) for x in item.get("allergens", [])}
            conflict = sorted(allergens & blocked)
            if conflict:
                raise CommerceError(f"The cart contains the restricted allergen: {conflict[0]}.", "diet_or_allergen_violation", 422)
            if constraints.get("max_eta_minutes") is not None and item.get("eta_minutes", 10**6) > constraints["max_eta_minutes"]:
                raise CommerceError(
                    f"The estimated delivery time is above your {constraints['max_eta_minutes']}-minute limit.",
                    "eta_limit_exceeded", 409,
                )

    def _cart_digest(
        self, user_id: str, lines: list[dict[str, Any]], profile: dict[str, Any],
        constraints: dict[str, Any] | None = None,
    ) -> str:
        # Bind the preview to every value that affects safety, destination, price or request constraints.
        data = {
            "user_id": user_id,
            "cart": [
                (x["dish_id"], x["restaurant_id"], x["quantity"], x["unit_price"], x["line_total"])
                for x in lines
            ],
            "request_constraints": constraints or {},
            "profile": {
                "diet": profile["diet"],
                "allergens": sorted(profile.get("allergens", [])),
                "city": profile["city"],
                "address": profile["address"],
                "address_lat": profile.get("address_lat"),
                "address_lng": profile.get("address_lng"),
                "budget": profile["budget"],
            },
        }
        raw = json.dumps(data, separators=(",", ":"), sort_keys=True, ensure_ascii=False)
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def preview_order(self, user_id: str, constraints: dict[str, Any] | None = None) -> dict[str, Any]:
        normalized_constraints = self._normalize_request_constraints(constraints)
        with transaction() as db:
            profile = profile_row(db, user_id)
            if profile is None:
                raise CommerceError("User not found.", "not_found", 404)
            lines = self._cart_lines(db, user_id, profile)
            if not lines:
                raise CommerceError("Your cart is empty.", "empty_cart", 409)
            if any(not x["allowed_for_profile"] for x in lines):
                raise CommerceError("The cart contains an item that conflicts with your profile.", "diet_or_allergen_violation", 422)
            if any(not x["is_open"] for x in lines):
                raise CommerceError("The restaurant is closed and cannot accept this order.", "restaurant_closed", 409)
            if any(x["restaurant_city"] != profile["city"] for x in lines):
                raise CommerceError("The restaurant is outside your delivery city.", "wrong_city", 409)
            total = sum(x["line_total"] for x in lines)
            self._validate_request_constraints(lines, total, normalized_constraints)
            needs_budget_ack = total > min(2000, profile["budget"])
            confirmation_id = secrets.token_urlsafe(24)
            now = time.time()
            db.execute(
                "INSERT INTO confirmations(id,user_id,cart_digest,expires_at,budget_ack_required,budget_ack_at,constraints_json) VALUES(?,?,?,?,?,NULL,?)",
                (confirmation_id, user_id, self._cart_digest(user_id, lines, profile, normalized_constraints), now + 300,
                 int(needs_budget_ack), json.dumps(normalized_constraints, sort_keys=True)),
            )
            budget_limit = min(2000, profile["budget"])
            safety_checks = {
                "diet_ok": all(x["allowed_for_profile"] for x in lines),
                "allergen_ok": all(x["allowed_for_profile"] for x in lines),
                "restaurant_open": all(x["is_open"] for x in lines),
                "delivery_city": profile["city"],
                "destination": profile["address"],
                "budget_limit": budget_limit,
                "budget_ok_without_ack": total <= budget_limit,
                "budget_ack_required": needs_budget_ack,
                "request_constraints_ok": True,
                "max_requested_eta_minutes": normalized_constraints.get("max_eta_minutes"),
                "vegetarian_only": normalized_constraints.get("vegetarian_only", False),
                "avoided_allergens": normalized_constraints.get("avoid_allergens", []),
                "eta_minutes": max(x["eta_minutes"] for x in lines),
            }
        return {
            "confirmation_id": confirmation_id, "expires_in_seconds": 300,
            "items": lines, "total": total, "eta_minutes": max(x["eta_minutes"] for x in lines),
            "requires_extra_budget_confirmation": needs_budget_ack,
            "requires_two_step_confirmation": total > 2000,
            "budget_limit": budget_limit, "safety_checks": safety_checks,
            "message": (
                "Review this cart. Reply yes to place the order."
                if not needs_budget_ack else
                (f"This total is above ₹2,000 and your ₹{profile['budget']} default budget. Two separate confirmations are required."
                 if total > 2000 else
                 f"This total is above your ₹{profile['budget']} default budget. Please confirm the higher spend before the order can be placed.")
            ),
        }

    def place_order(
        self, user_id: str, confirmation_id: str, budget_acknowledged: bool = False,
        final_confirmation: bool = False,
    ) -> dict[str, Any]:
        now = time.time()
        with transaction() as db:
            profile = profile_row(db, user_id)
            if profile is None:
                raise CommerceError("User not found.", "not_found", 404)
            confirmation = db.execute(
                "SELECT * FROM confirmations WHERE id=? AND user_id=?", (confirmation_id, user_id)
            ).fetchone()
            if confirmation is None or confirmation["used_at"] is not None:
                raise CommerceError("Confirmation id is invalid or already used. Preview the order again.", "invalid_confirmation", 409)
            if confirmation["expires_at"] <= now:
                raise CommerceError("Confirmation expired. Preview the order again.", "expired_confirmation", 409)
            lines = self._cart_lines(db, user_id, profile)
            constraints = self._normalize_request_constraints(json_load(confirmation["constraints_json"], {}))
            if not lines or self._cart_digest(user_id, lines, profile, constraints) != confirmation["cart_digest"]:
                raise CommerceError("The cart changed or order context changed after preview. Review a fresh preview before ordering.", "cart_changed", 409)
            if any(not x["allowed_for_profile"] for x in lines):
                raise CommerceError("The cart no longer meets your diet or allergen profile.", "diet_or_allergen_violation", 422)
            if any(not x["is_open"] for x in lines):
                raise CommerceError("The restaurant is closed and cannot accept this order.", "restaurant_closed", 409)
            if any(x["restaurant_city"] != profile["city"] for x in lines):
                raise CommerceError("The restaurant is outside your delivery city.", "wrong_city", 409)
            total = sum(x["line_total"] for x in lines)
            self._validate_request_constraints(lines, total, constraints)
            if total > min(2000, profile["budget"]) and not budget_acknowledged and confirmation["budget_ack_at"] is None:
                raise CommerceError(
                    f"This order is above your ₹{profile['budget']} default budget or ₹2,000. An explicit budget acknowledgement is required.",
                    "budget_ack_required", 409,
                )
            if total > 2000 and confirmation["budget_ack_at"] is None:
                # The first YES only records acknowledgment. A separate later call is required to place.
                if not budget_acknowledged or final_confirmation:
                    raise CommerceError("A separate budget acknowledgment is required before final confirmation.", "budget_ack_required", 409)
                db.execute("UPDATE confirmations SET budget_ack_at=? WHERE id=?", (now, confirmation_id))
                return {
                    "order_id": None, "status": "NEEDS_FINAL_CONFIRMATION", "total": total,
                    "items": [{k: x[k] for k in ("dish_id", "name", "quantity", "unit_price", "line_total")} for x in lines],
                    "message": "Budget acknowledgment saved. A separate final confirmation is required; no order was placed.",
                }
            if total > 2000 and confirmation["budget_ack_at"] is not None and not final_confirmation:
                return {
                    "order_id": None, "status": "NEEDS_FINAL_CONFIRMATION", "total": total,
                    "items": [{k: x[k] for k in ("dish_id", "name", "quantity", "unit_price", "line_total")} for x in lines],
                    "message": "A separate final confirmation is required; no order was placed.",
                }
            if total > 2000 and final_confirmation and confirmation["budget_ack_at"] is None:
                raise CommerceError("A separate budget acknowledgment is required before final confirmation.", "budget_ack_required", 409)
            order_id = "TW-" + uuid.uuid4().hex[:10].upper()
            restaurant_id = lines[0]["restaurant_id"]
            snapshot = [{k: x[k] for k in ("dish_id", "name", "quantity", "unit_price", "line_total")} for x in lines]
            db.execute(
                "INSERT INTO orders(id,user_id,status,total,items,restaurant_id,address,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?)",
                (order_id, user_id, "PLACED", total, json.dumps(snapshot), restaurant_id, profile["address"], now, now),
            )
            db.execute("UPDATE confirmations SET used_at=? WHERE id=?", (now, confirmation_id))
            db.execute("DELETE FROM cart_items WHERE user_id=?", (user_id,))
        return {"order_id": order_id, "status": "PLACED", "total": total, "items": snapshot, "message": "Order placed. You can track it from this chat."}

    def order_history(self, user_id: str, limit: int = 10) -> dict[str, Any]:
        with transaction() as db:
            rows = db.execute(
                "SELECT o.*, r.name AS restaurant_name FROM orders o "
                "JOIN restaurants r ON r.id=o.restaurant_id WHERE o.user_id=? "
                "ORDER BY o.created_at DESC LIMIT ?", (user_id, max(1, min(limit, 25)))
            ).fetchall()
        orders = []
        for row in rows:
            item = dict(row)
            item["items"] = json_load(item["items"], [])
            orders.append(item)
        return {"orders": orders, "count": len(orders)}

    def preferences(self, user_id: str) -> dict[str, Any]:
        with transaction() as db:
            row = db.execute("SELECT * FROM user_preferences WHERE user_id=?", (user_id,)).fetchone()
        return dict(row) if row else {"user_id": user_id, "spice_ceiling": 5, "preferred_cuisine": None}

    def save_preferences(self, user_id: str, spice_ceiling: int | None = None, preferred_cuisine: str | None = None) -> dict[str, Any]:
        if spice_ceiling is not None and not 1 <= spice_ceiling <= 5:
            raise CommerceError("Spice preference must be between 1 and 5.")
        if preferred_cuisine is not None:
            preferred_cuisine = " ".join(preferred_cuisine.strip().split())
            if len(preferred_cuisine) > 60:
                raise CommerceError("Preferred cuisine must be 60 characters or fewer.")
        now = time.time()
        with transaction() as db:
            if db.execute("SELECT 1 FROM users WHERE id=?", (user_id,)).fetchone() is None:
                raise CommerceError("User not found.", "not_found", 404)
            existing = db.execute("SELECT * FROM user_preferences WHERE user_id=?", (user_id,)).fetchone()
            current_spice = existing["spice_ceiling"] if existing else 5
            current_cuisine = existing["preferred_cuisine"] if existing else None
            db.execute(
                "INSERT INTO user_preferences(user_id,spice_ceiling,preferred_cuisine,updated_at) VALUES(?,?,?,?) "
                "ON CONFLICT(user_id) DO UPDATE SET spice_ceiling=excluded.spice_ceiling, "
                "preferred_cuisine=excluded.preferred_cuisine, updated_at=excluded.updated_at",
                (user_id, spice_ceiling if spice_ceiling is not None else current_spice,
                 preferred_cuisine if preferred_cuisine is not None else current_cuisine, now),
            )
        return self.preferences(user_id)

    def track_order(self, user_id: str, order_id: str) -> dict[str, Any]:
        now = time.time()
        with transaction() as db:
            order = db.execute("SELECT * FROM orders WHERE id=? AND user_id=?", (order_id, user_id)).fetchone()
            if order is None:
                raise CommerceError("Order not found for this user.", "not_found", 404)
            if order["status"] == "CANCELLED":
                result = dict(order)
                result["items"] = json_load(result["items"], [])
                return result
            elapsed = now - order["created_at"]
            stage = 0
            for index, threshold in enumerate(STATE_AFTER_SECONDS):
                if elapsed >= threshold:
                    stage = index
            status = ORDER_STATES[stage]
            db.execute("UPDATE orders SET status=?,updated_at=? WHERE id=?", (status, now, order_id))
            result = dict(order)
            result["status"] = status
            result["items"] = json_load(result["items"], [])
        return result

    def cancel_order(self, user_id: str, order_id: str) -> dict[str, Any]:
        order = self.track_order(user_id, order_id)
        if order["status"] not in ("PLACED", "ACCEPTED", "PREPARING"):
            raise CommerceError("This order can no longer be cancelled after dispatch.", "too_late_to_cancel", 409)
        with transaction() as db:
            db.execute("UPDATE orders SET status='CANCELLED',updated_at=? WHERE id=? AND user_id=?", (time.time(), order_id, user_id))
        order["status"] = "CANCELLED"
        return order


commerce = Commerce()
