# Twiggy Genie architecture

## Request flow

```mermaid
flowchart LR
    U[Browser or MCP client] -->|Bearer token| A[FastAPI app]
    A --> R[Auth, profile, cart, order routes]
    A --> G[Genie agent + constraint parser]
    G -->|official MCP Client + Streamable HTTP| M[MCP endpoint]
    M --> C[Commerce service]
    R --> C
    C --> D[(SQLite database)]
    C --> S[Diet, allergen, city, budget and order checks]
    G <-->|provider SSE| L[Optional OpenAI-compatible model]
```

The REST API and MCP tools call the same `Commerce` service. `genie_intent.py` extracts hard request limits and `genie_language.py` normalizes common Hindi/Romanized Hinglish phrases before the deterministic planner or LLM tool arguments are processed. `request_constraints.py` intersects upper bounds and allergen exclusions across conversation turns; later turns cannot silently loosen an earlier limit. Genie itself uses the official Python MCP client against this app's `/mcp` Streamable HTTP endpoint, with the user's bearer token. It discovers tool schemas at the start of each turn. The model can interpret language and select tools; it cannot bypass service validation or invoke `place_order`. Without model configuration, Genie uses the deterministic planner through the same MCP client.

## Data model

- `users`: email/password hash plus diet, normalized allergen labels, city, delivery address, coordinates and default budget.
- `restaurants`: seed restaurant records. Raw descriptions stay in storage but are excluded from tool output because the source dataset contains prompt-injection text.
- `dishes`: 3,000 seed dishes, keyed by the original dataset ids.
- `cart_items`: `(user_id, dish_id)` primary key, quantity and foreign keys. All reads and writes filter on authenticated user id.
- `confirmations`: random confirmation id, owner, digest of cart and relevant profile/delivery data, expiry, used timestamp, budget acknowledgment requirement and first acknowledgment timestamp.
- `orders`: immutable item snapshot, owner, restaurant, address, total and simulated lifecycle timestamps.
- `genie_sessions`: per-user conversation state, pending confirmation ids, persistent hard request constraints, text history and model context.
- `user_preferences`: per-user spice ceiling and preferred cuisine.

SQLite is used to keep setup small and reproducible. `DATABASE_PATH` can point to a Render persistent disk. Run one app process for this SQLite deployment; do not scale with multiple workers sharing the same local file.

## Identity and MCP auth

Passwords use PBKDF2-HMAC-SHA256 with a random per-password salt. The app issues compact HMAC-SHA256 signed bearer tokens with a 14-day expiry. `/api/eval/token` creates a fresh profile-only test user and returns the same token format used by signup and login. Tokens are checked for each REST request and by an ASGI middleware wrapping MCP. MCP tool arguments never include `user_id`.

## Guardrails and ordering

`Commerce._is_allowed` enforces:

1. `veg`: only `veg`; `eggetarian`: `veg` or `egg`; `jain`: `veg` and `jain_friendly`; `nonveg`: any type.
2. Normalized dish allergens must not overlap the user's profile.
3. Orders must use an open restaurant in the user's delivery city.
4. The confirmation must belong to the user, be unused and unexpired, and match a digest covering item ids, restaurant, quantities, current prices, total, user id, diet, allergens, budget, city, address and coordinates.
5. A total over the user's default budget requires an explicit acknowledgment. Totals above ₹2,000 require an acknowledgment call that only saves state, then a separate final confirmation call before the order can be placed.

Every cart mutation in both planner paths is followed by a fresh backend `view_cart` safety check and a canonical `preview_order`; the resulting checks, total and ETA are shown before the user is asked to confirm. MCP clients must call `preview_order` and then supply its confirmation id to `place_order`. The confirmation id is an application-side capability: it prevents an LLM, client or stale turn from creating an order without a fresh review of the exact cart and profile.

The preview returns backend-computed checks for diet, allergens, restaurant availability, delivery city/address, budget threshold and ETA. Restaurant descriptions are excluded from search and menu responses and from model context. Dish names, allergen values and prices remain data fields and are escaped by the UI. No instruction found inside seed content changes the profile or order destination.

## Agent turn policy

Genie uses the user's bearer token to open an MCP `Client` over Streamable HTTP. Tool definitions sent to the model are built from MCP `tools/list`; `place_order` is removed from the model's tool schema and handled only by server-side confirmation state. Model SSE deltas and tool start/result events stream to the browser. The browser supports English, Hindi and Romanized Hinglish voice input/output where the browser speech APIs support the selected locale. Provider failures use the deterministic planner through the same MCP client. Conversation history is persisted by `(user_id, session_id)`.

Preference history is user-scoped. Genie can show the latest order or propose repeating an item after reading it from order history and rechecking the dish against the current safe menu and current price. The user still gets a new full preview before any repeat order.

## ETA and lifecycle

ETA uses dataset restaurant coordinates and either profile coordinates or a city centroid: prep minutes plus estimated road travel at 18 km/h plus five minutes for handoff. This is an estimate, not a live routing-provider result. Order statuses advance at 0, 20, 60, 120 and 240 seconds after placement. Tracking materializes the derived state in the order row. `/api/orders/{id}/events` checks ownership before streaming and on each poll, emits named status events with status ids, and resumes after `Last-Event-ID`. The browser deduplicates status notices and displays a timeline in the active chat. The ETA is an estimate, not a live route calculation.

## Deployment boundary

Render terminates public HTTPS and forwards to Uvicorn. MCP Streamable HTTP has an explicit Host/Origin allowlist for the Render hostname and local development. `AUTH_SECRET` must be stable across restarts. The Render blueprint includes a persistent disk; a free ephemeral filesystem is unsuitable for user carts and orders. Set `MCP_URL` only when the service needs an explicit MCP endpoint override; otherwise the app uses `RENDER_EXTERNAL_URL` or the local `PORT` address.
