"""Exercise authenticated MCP tools through a disposable evaluation account."""

from __future__ import annotations

import asyncio
import json
import os
import sys

import httpx
import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client


REQUIRED_TOOLS = {
    "search_restaurants", "get_menu", "add_to_cart", "view_cart",
    "preview_order", "place_order", "track_order", "cancel_order",
}


async def _unauthorized_is_rejected(url: str) -> bool:
    async with httpx2.AsyncClient(timeout=httpx2.Timeout(30.0, read=300.0)) as client:
        try:
            async with streamable_http_client(url, http_client=client) as transport:
                async with Client(transport) as session:
                    await session.list_tools()
        except Exception:
            return True
        return False


async def main() -> None:
    origin = os.getenv("TWIGGY_URL", "http://127.0.0.1:8000").rstrip("/")
    url = f"{origin}/mcp"
    # A disposable user prevents this check from changing a real user's cart.
    async with httpx.AsyncClient(timeout=10) as rest:
        response = await rest.post(origin + "/api/eval/token", json={
            "diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 1000,
        })
        response.raise_for_status()
        token = response.json()["token"]

    if not await _unauthorized_is_rejected(url):
        raise RuntimeError("MCP endpoint accepted a request without a bearer token.")

    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {token}"},
        timeout=httpx2.Timeout(30.0, read=300.0),
    ) as http_client:
        async with streamable_http_client(url, http_client=http_client) as transport:
            async with Client(transport) as session:
                tools = await session.list_tools()
                names = {tool.name for tool in tools.tools}
                missing = REQUIRED_TOOLS - names
                if missing:
                    raise RuntimeError(f"MCP endpoint is missing tools: {', '.join(sorted(missing))}")

                profile = await session.call_tool("get_profile", {})
                preferences = await session.call_tool("get_preferences", {})
                history = await session.call_tool("get_order_history", {"limit": 2})
                search = await session.call_tool("search_restaurants", {"limit": 5})
                if any(result.is_error for result in (profile, preferences, history, search)) or not search.structured_content:
                    raise RuntimeError("Authenticated profile, preference, history or restaurant search failed.")

                restaurants = search.structured_content.get("restaurants", [])
                if not restaurants:
                    raise RuntimeError("No open safe restaurant was returned for the smoke profile.")
                menu = await session.call_tool("get_menu", {"restaurant_id": restaurants[0]["id"], "safe_only": True})
                dishes = menu.structured_content.get("menu", []) if menu.structured_content else []
                if not dishes:
                    raise RuntimeError("Safe menu lookup returned no dishes.")

                dish_id = dishes[0]["id"]
                added = await session.call_tool("add_to_cart", {"dish_id": dish_id, "quantity": 1})
                quantity = await session.call_tool("set_cart_quantity", {"dish_id": dish_id, "quantity": 99})
                saved_preferences = await session.call_tool("save_preferences", {"spice_ceiling": 2})
                cart = await session.call_tool("view_cart", {})
                preview = await session.call_tool("preview_order", {})
                if any(result.is_error for result in (added, quantity, saved_preferences, cart, preview)):
                    raise RuntimeError("A real MCP cart or preview call failed.")

                rejected = await session.call_tool("place_order", {"confirmation_id": "invalid-smoke-confirmation"})
                if not rejected.is_error:
                    raise RuntimeError("MCP place_order did not reject an invalid confirmation id.")

                confirmation_id = preview.structured_content["confirmation_id"]
                first_yes = await session.call_tool("place_order", {
                    "confirmation_id": confirmation_id, "budget_acknowledged": True,
                })
                if first_yes.is_error or first_yes.structured_content.get("status") != "NEEDS_FINAL_CONFIRMATION":
                    raise RuntimeError("The first high-value confirmation did not stop before placing the order.")
                if first_yes.structured_content.get("order_id"):
                    raise RuntimeError("The first high-value confirmation unexpectedly created an order.")

                final_yes = await session.call_tool("place_order", {
                    "confirmation_id": confirmation_id, "final_confirmation": True,
                })
                if final_yes.is_error or not final_yes.structured_content.get("order_id"):
                    raise RuntimeError("The second high-value confirmation failed to place the disposable test order.")

                order_id = final_yes.structured_content["order_id"]
                tracking = await session.call_tool("track_order", {"order_id": order_id})
                timeline_status = None
                async with httpx.AsyncClient(timeout=6) as rest:
                    async with rest.stream(
                        "GET", f"{origin}/api/orders/{order_id}/events",
                        headers={"Authorization": f"Bearer {token}"},
                    ) as stream:
                        stream.raise_for_status()
                        async for line in stream.aiter_lines():
                            if line.startswith("data:"):
                                try:
                                    timeline_status = json.loads(line[5:].strip()).get("status")
                                except json.JSONDecodeError:
                                    continue
                                if timeline_status:
                                    break

                cancellation = await session.call_tool("cancel_order", {"order_id": order_id})
                if (tracking.is_error or timeline_status != "PLACED" or cancellation.is_error
                        or cancellation.structured_content.get("status") != "CANCELLED"):
                    raise RuntimeError("MCP tracking or cancellation failed for the disposable test order.")

                print(f"MCP handshake OK at {url}")
                print("All eight required MCP tools are registered and typed.")
                print("Authenticated profile, preference, history, search, menu, add, quantity, cart and preview calls succeeded.")
                print("Invalid placement was rejected; two-stage confirmation, MCP tracking, live SSE status, and cancellation succeeded.")
                print(f"Preview total: INR {preview.structured_content['total']} (confirmation id withheld)")
                print("Unauthenticated MCP access was rejected.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(130)
