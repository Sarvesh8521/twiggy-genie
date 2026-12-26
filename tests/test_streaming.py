import json
from types import SimpleNamespace

from tests.test_system import database  # noqa: F401


class _FakeResponse:
    def __init__(self, lines):
        self.lines = lines

    def raise_for_status(self):
        return None

    async def aiter_lines(self):
        for line in self.lines:
            yield line


class _FakeStreamContext:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self.response

    async def __aexit__(self, *args):
        return False


class _FakeAsyncClient:
    responses = []

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        return False

    def stream(self, *args, **kwargs):
        return _FakeStreamContext(_FakeResponse(self.responses.pop(0)))


class _FakeSession:
    def __init__(self):
        self.calls = []
        self.cart = {
            "items": [{"dish_id": "D0001", "restaurant_id": "R001", "restaurant_name": "Test Kitchen",
                       "name": "Mysore Masala Dosa", "quantity": 1, "unit_price": 343,
                       "line_total": 343, "veg_type": "veg", "jain_friendly": True,
                       "spice_level": 2, "allergens": [], "allowed_for_profile": True,
                       "restriction_reason": None, "is_open": True, "restaurant_city": "Bengaluru",
                       "eta_minutes": 20}],
            "total": 343, "item_count": 1, "eta_minutes": 20, "safe_to_order": True,
        }

    async def call_tool(self, name, args):
        self.calls.append((name, dict(args)))
        if name in ("add_to_cart", "set_cart_quantity", "view_cart"):
            data = self.cart
        elif name == "preview_order":
            data = {"confirmation_id": "test-confirmation-12345678", "expires_in_seconds": 300,
                    "items": self.cart["items"], "total": 343, "eta_minutes": 20,
                    "requires_extra_budget_confirmation": False, "requires_two_step_confirmation": False,
                    "budget_limit": 500, "safety_checks": {"destination": "Bengaluru", "delivery_city": "Bengaluru", "budget_limit": 500}}
        else:
            data = {"ok": True}
        return SimpleNamespace(is_error=False, structured_content=data, content=[])


def _sse(payload):
    return "data: " + json.dumps(payload) + "\n"


def test_llm_stream_enforces_user_constraints_and_auto_previews_after_mutation(database, monkeypatch):
    import agent as agent_module
    from agent import GenieAgent

    first = {
        "choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call-1", "function": {
            "name": "add_to_cart", "arguments": json.dumps({"dish_id": "D0001", "quantity": 1})
        }}]}}]
    }
    second = {"choices": [{"delta": {"content": "I found an option."}}]}
    _FakeAsyncClient.responses = [[_sse(first), "data: [DONE]"], [_sse(second), "data: [DONE]"]]
    monkeypatch.setattr(agent_module.httpx, "AsyncClient", _FakeAsyncClient)
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://provider.invalid/v1")
    monkeypatch.setenv("LLM_MODEL", "test-model")

    genie = GenieAgent()
    session = _FakeSession()
    events = []

    async def emit(name, payload):
        events.append((name, payload))

    import asyncio
    answer = asyncio.run(genie._llm_turn(
        session, emit, {}, "order vegetarian food under ₹400 arriving within 25 minutes, no peanuts",
        {"diet": "nonveg", "allergens": [], "city": "Bengaluru", "address": "Bengaluru", "budget": 500},
        {},
        [{"type": "function", "function": {"name": "add_to_cart", "parameters": {"type": "object", "properties": {}}}}],
        "en-IN",
    ))
    add_args = next(args for name, args in session.calls if name == "add_to_cart")
    assert add_args["max_total"] == 400
    assert add_args["max_eta_minutes"] == 25
    assert add_args["vegetarian_only"] is True
    assert add_args["avoid_allergens"] == ["peanut"]
    assert any(name == "preview_order" for name, _ in session.calls)
    assert "Cart preview" in answer
    assert any(name == "delta" for name, _ in events)
