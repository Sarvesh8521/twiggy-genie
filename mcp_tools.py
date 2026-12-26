"""Typed MCP tool declarations, backed by the same Commerce service as Genie."""

from __future__ import annotations

from contextvars import ContextVar
from typing import Any

from mcp.server import MCPServer
from pydantic import BaseModel, ConfigDict

from commerce import commerce

active_user_id: ContextVar[str | None] = ContextVar("active_mcp_user_id", default=None)


def _user_id() -> str:
    user_id = active_user_id.get()
    if not user_id:
        raise ValueError("Bearer token required")
    return user_id


class RestaurantOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    price_band: int
    eta_minutes: int | None
    min_dish_price: int | None


class RestaurantSearchOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restaurants: list[RestaurantOutput]
    count: int
    city: str


class MenuDishOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    price: int
    prep_minutes: int
    rating: float
    allowed_for_profile: bool
    restriction_reason: str | None


class MenuOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    restaurant: RestaurantOutput
    menu: list[MenuDishOutput]


class CartItemOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    allowed_for_profile: bool
    restriction_reason: str | None
    is_open: bool
    restaurant_city: str
    eta_minutes: int


class CartOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[CartItemOutput]
    total: int
    item_count: int
    eta_minutes: int | None
    safe_to_order: bool


class PreviewOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation_id: str
    expires_in_seconds: int
    items: list[CartItemOutput]
    total: int
    eta_minutes: int
    requires_extra_budget_confirmation: bool
    requires_two_step_confirmation: bool
    budget_limit: int
    safety_checks: dict[str, Any]
    message: str


class OrderItemOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int


class PlaceOrderOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str | None
    status: str
    total: int
    items: list[OrderItemOutput]
    message: str


class ProfileOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diet: str
    allergens: list[str]
    city: str
    address: str
    budget: int
    address_lat: float | None
    address_lng: float | None


class PreferencesOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    user_id: str
    spice_ceiling: int
    preferred_cuisine: str | None
    updated_at: float | None = None


class HistoryOrderOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    status: str
    total: int
    items: list[OrderItemOutput]
    restaurant_id: str
    restaurant_name: str
    address: str
    created_at: float


class OrderHistoryOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    orders: list[HistoryOrderOutput]
    count: int


class TrackedOrderOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    order_id: str
    status: str
    total: int
    items: list[OrderItemOutput]
    restaurant_id: str
    address: str
    created_at: float
    updated_at: float


def _tracked(result: dict[str, Any]) -> TrackedOrderOutput:
    return TrackedOrderOutput(
        order_id=result["id"], status=result["status"], total=result["total"],
        items=result["items"], restaurant_id=result["restaurant_id"], address=result["address"],
        created_at=result["created_at"], updated_at=result["updated_at"],
    )


mcp = MCPServer(
    "Twiggy Genie",
    instructions=(
        "Twiggy food commerce tools. Every tool is scoped to the bearer-token user. "
        "Use preview_order before place_order. place_order requires the unexpired, "
        "single-use confirmation id returned for the exact current cart. Diet and "
        "allergen restrictions are checked by the commerce service."
    ),
)


@mcp.tool()
def search_restaurants(
    query: str = "",
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta_minutes: int | None = None,
    open_only: bool = True,
    limit: int = 10,
) -> RestaurantSearchOutput:
    """Find restaurants in the user's city, with menu price, diet, rating and ETA filters."""
    return RestaurantSearchOutput.model_validate(commerce.search_restaurants(
        _user_id(), query, city, cuisine, vegetarian_only, max_price,
        min_rating, max_eta_minutes, open_only, limit,
    ))


@mcp.tool()
def get_menu(restaurant_id: str, safe_only: bool = False) -> MenuOutput:
    """Get a restaurant menu with dish ids, price, spice, allergens and profile eligibility."""
    return MenuOutput.model_validate(commerce.get_menu(_user_id(), restaurant_id, safe_only))


@mcp.tool()
def add_to_cart(
    dish_id: str, quantity: int = 1, replace_dish_id: str | None = None,
    max_total: int | None = None, max_eta_minutes: int | None = None,
    vegetarian_only: bool = False, avoid_allergens: list[str] | None = None,
) -> CartOutput:
    """Add a dish; enforces profile rules and any explicit per-request budget, ETA, diet and allergen limits."""
    return CartOutput.model_validate(commerce.add_to_cart(
        _user_id(), dish_id, quantity, replace_dish_id, max_total,
        max_eta_minutes, vegetarian_only, avoid_allergens,
    ))


@mcp.tool()
def set_cart_quantity(
    dish_id: str, quantity: int, max_total: int | None = None,
    max_eta_minutes: int | None = None, vegetarian_only: bool = False,
    avoid_allergens: list[str] | None = None,
) -> CartOutput:
    """Set quantity while preserving explicit request-level budget, ETA, diet and allergen limits."""
    return CartOutput.model_validate(commerce.set_quantity(
        _user_id(), dish_id, quantity, max_total, max_eta_minutes,
        vegetarian_only, avoid_allergens,
    ))


@mcp.tool()
def view_cart() -> CartOutput:
    """View the authenticated user's cart, totals and profile safety checks."""
    return CartOutput.model_validate(commerce.view_cart(_user_id()))


@mcp.tool()
def preview_order(
    max_total: int | None = None, max_eta_minutes: int | None = None,
    vegetarian_only: bool = False, avoid_allergens: list[str] | None = None,
) -> PreviewOutput:
    """Validate the current cart against this request's hard constraints and create an expiring confirmation."""
    return PreviewOutput.model_validate(commerce.preview_order(_user_id(), {
        "max_total": max_total, "max_eta_minutes": max_eta_minutes,
        "vegetarian_only": vegetarian_only, "avoid_allergens": avoid_allergens or [],
    }))


@mcp.tool()
def place_order(
    confirmation_id: str, budget_acknowledged: bool = False, final_confirmation: bool = False,
) -> PlaceOrderOutput:
    """Place the exact cart only after required budget acknowledgment and final confirmation."""
    return PlaceOrderOutput.model_validate(commerce.place_order(
        _user_id(), confirmation_id, budget_acknowledged, final_confirmation,
    ))


@mcp.tool()
def track_order(order_id: str) -> TrackedOrderOutput:
    """Track an order belonging to the authenticated user."""
    return _tracked(commerce.track_order(_user_id(), order_id))


@mcp.tool()
def cancel_order(order_id: str) -> TrackedOrderOutput:
    """Cancel the authenticated user's order before delivery dispatch."""
    return _tracked(commerce.cancel_order(_user_id(), order_id))


@mcp.tool()
def get_profile() -> ProfileOutput:
    """Read the authenticated user's diet, allergens, city, address and budget."""
    profile = commerce.profile(_user_id())
    return ProfileOutput.model_validate({key: profile.get(key) for key in (
        "diet", "allergens", "city", "address", "budget", "address_lat", "address_lng",
    )})


@mcp.tool()
def add_allergens(allergens: list[str]) -> ProfileOutput:
    """Add explicitly stated allergens to this user's saved safety profile."""
    allowed = {"peanut", "dairy", "gluten", "soy", "tree nut", "egg", "shellfish"}
    if len(allergens) > 20:
        raise ValueError("Provide no more than 20 allergen labels.")
    normalized = {" ".join(value.lower().replace("_", " ").split()) for value in allergens if value.strip()}
    if not normalized or not normalized <= allowed:
        raise ValueError("Provide one or more supported allergen names.")
    profile = commerce.add_profile_allergens(_user_id(), normalized)
    return ProfileOutput.model_validate({key: profile.get(key) for key in (
        "diet", "allergens", "city", "address", "budget", "address_lat", "address_lng",
    )})


@mcp.tool()
def get_order_history(limit: int = 10) -> OrderHistoryOutput:
    """Read recent orders belonging only to the authenticated user."""
    return OrderHistoryOutput.model_validate(commerce.order_history(_user_id(), limit))


@mcp.tool()
def get_preferences() -> PreferencesOutput:
    """Read this user's saved cuisine and spice preferences."""
    return PreferencesOutput.model_validate(commerce.preferences(_user_id()))


@mcp.tool()
def save_preferences(spice_ceiling: int | None = None, preferred_cuisine: str | None = None) -> PreferencesOutput:
    """Save an explicitly stated spice or cuisine preference for this user."""
    return PreferencesOutput.model_validate(commerce.save_preferences(_user_id(), spice_ceiling, preferred_cuisine))
