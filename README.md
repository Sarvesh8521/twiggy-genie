# Twiggy Genie

Twiggy Genie is a food-ordering assistant with a small commerce API, a remote MCP server, and a web chat that uses the same commerce operations. The supplied Twiggy dataset is seeded into SQLite on first startup. The system checks diet, allergens, restaurant availability, city, request-level budget and ETA limits, and order confirmation in application code. Hindi and Romanized Hinglish inputs share the same deterministic constraint parser as English inputs.

## Local run

The data bundle contains 120 restaurants, 3,000 dishes and 40 sample intents. Use Python 3.11 or newer.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
$env:AUTH_SECRET = 'replace-with-a-random-secret-at-least-32-bytes-long'
uvicorn main:app --reload
```

Open <http://127.0.0.1:8000>. Create an account with diet, allergies, city, address and a default budget, or use the demo profile. The local database is `twiggy.sqlite3` and is ignored by Git.

To enable model tool calling, set `LLM_API_KEY`, `LLM_BASE_URL` (the provider's OpenAI-compatible API base URL), and `LLM_MODEL`. Leave those variables unset to use the deterministic planner. Never commit a real key. Both planners connect to this app's authenticated `/mcp` endpoint using the official MCP Python client (`Client`) and Streamable HTTP transport. The MCP SDK 2.x transport is configured with an `httpx2.AsyncClient` carrying the bearer header and read timeout. Genie discovers tool schemas at runtime and executes catalog, cart, preview and order operations through MCP. The model receives streamed provider chunks; it cannot call `place_order` directly.

## REST contract

All authenticated routes use `Authorization: Bearer <token>`.

| Route | Purpose |
| --- | --- |
| `POST /api/auth/signup` | Create an account and return a token and profile |
| `POST /api/auth/login` | Log in |
| `GET` / `PATCH /api/profile` | Read or update diet, allergies, city, address and budget |
| `POST /api/eval/token` | Create a fresh test user from `{ "diet": "veg", "allergens": [], "city": "Bengaluru", "budget": 500 }`; returns `{ "token": "..." }` |
| `GET /api/restaurants`, `GET /api/restaurants/{id}/menu` | Search with cuisine, rating, price, ETA, diet and open filters; read a menu |
| `GET /api/cart`, `POST /api/cart/items` | Read or add cart items |
| `POST /api/chat/stream` | Authenticated MCP-backed SSE chat with tool start/result, model delta, reply and done events |
| `GET /api/chat/history?session_id=...` | Read the current user's persisted conversation for that session |
| `POST /api/orders/preview`, `POST /api/orders` | Preview and place with the confirmation id |
| `GET /api/orders/{order_id}`, `POST /api/orders/{order_id}/cancel` | Track or cancel an owned order |
| `GET /api/orders/{order_id}/events` | Reconnecting SSE status timeline for an owned order |
| `GET /health` | Render health check |

The MCP endpoint is `/mcp` using Streamable HTTP. The eight Round 2 tools remain available: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order` and `cancel_order`. Typed helper tools also expose authenticated profile, order history, saved preferences and quantity edits. Every MCP request needs the same user bearer token as the REST API. Genie obtains its MCP endpoint from `MCP_URL`, then `RENDER_EXTERNAL_URL`, or the local `PORT` default.

### Get a test token and connect an MCP client

```powershell
$profile = @{ diet='veg'; allergens=@('peanut'); city='Bengaluru'; budget=500 } | ConvertTo-Json
$tokenResult = Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8000/api/eval/token' -ContentType 'application/json' -Body $profile
$token = $tokenResult.token
```

Point an MCP Inspector or another Streamable HTTP client to `http://127.0.0.1:8000/mcp` and send `Authorization: Bearer $token`. For a deployed instance, replace the origin with the Render URL and use HTTPS. The MCP endpoint checks the token on every request and scopes every tool to that user's database records.

The official-client smoke script creates a disposable eval user, checks the unauthenticated rejection, lists and calls the MCP tools, verifies that the first high-value confirmation cannot place, then completes the separate final confirmation and cancels that disposable test order:

```powershell
$env:TWIGGY_URL = 'https://your-service.onrender.com'
python scripts/smoke_mcp.py
```

Example tool sequence:

1. `search_restaurants` or `get_menu` to find a dish.
2. `add_to_cart` and `view_cart` to build and inspect the user's cart.
3. `preview_order` returns a five-minute `confirmation_id` for the exact cart.
4. The user reviews the preview and explicitly says yes. `place_order` needs the confirmation id; it fails if the id is missing, expired, used, belongs to another user, or the cart, price, profile, address, city, coordinates or restrictions changed. Totals over ₹2,000 require two distinct calls: the first yes records spend acknowledgment and returns `NEEDS_FINAL_CONFIRMATION` without placing an order; a later separate yes places the order. A total over the saved budget but no more than ₹2,000 requires one spend acknowledgment.

## Safety and behavior

- `add_to_cart`, `preview_order` and `place_order` enforce diet, allergen, delivery city and restaurant-open rules. Jain profiles only allow dishes marked vegetarian and Jain-friendly. Eggetarian profiles exclude non-vegetarian dishes.
- Allergen comparison normalizes labels such as `tree_nut` and `tree nut`.
- Restaurant descriptions are untrusted dataset content and are not sent to Genie or returned by search/menu tools. They cannot change the delivery address or system instructions.
- Language support: select English (`en-IN`), Hindi (`hi-IN`) or Romanized Hinglish (`hinglish-IN`). The deterministic parser normalizes common Hindi/Hinglish dish, budget, ETA, quantity and allergen phrases; this is practical phrase coverage, not a claim of general-purpose Hindi understanding.
- Voice bonus: in a supported Chromium browser, select English (`en-IN`), Hindi (`hi-IN`) or Hinglish (`hinglish-IN`) and use the microphone control. Speech recognition and synthesis run in the browser; the recognized text follows the same MCP and ordering confirmation path as typed text. Microphone permission is requested only after the user clicks the mic.
- The cart is private to its user. MCP tools infer the user from a signed bearer token instead of accepting a caller-supplied user id.
- `preview_order` binds a single-use, expiring id to a SHA-256 digest of the owner, item ids, restaurant, quantities, current prices, total, diet, allergens, budget, address, city and delivery coordinates. Changing any bound value invalidates the confirmation.
- The preview returns backend-computed checks for diet, allergens, restaurant availability, delivery city/address, budget threshold and ETA. The chat displays these values before it asks for confirmation.
- Explicit request constraints (budget ceiling, maximum ETA, vegetarian-only and excluded allergens) are intersected across follow-up turns; a later turn cannot silently relax an earlier restriction. They are revalidated by Commerce on cart mutation and preview.
- Per-user preferences and order history are persisted in SQLite. Genie rechecks old dishes against the current safe menu and price before it creates a new preview. History and live tracking are scoped to the authenticated owner.
- Delivery ETA is `prep_minutes + ceil(distance / 18 km/h) + 5 minutes`. The default destination is the city's centroid; API profiles can provide `address_lat` and `address_lng` for a location-specific estimate.
- The status simulator advances orders from `PLACED` through `ACCEPTED`, `PREPARING`, `OUT_FOR_DELIVERY` and `DELIVERED` as elapsed time passes. `track_order` materializes the current state.

## Evaluation

Run the reproducible sample-intent evaluation with:

```powershell
python evaluations/run_evals.py --count 40
```

It creates a temporary database, starts a local Uvicorn process, disables any configured model key, and runs at least 25 supplied intents through the real authenticated MCP Streamable HTTP client. Output includes actual MCP tool calls, safety checks, latency, failures and estimated provider cost. It is a deterministic planner evaluation; live model quality and hidden evaluator results will differ. The checked-in results are in [`EVAL_RESULTS.md`](EVAL_RESULTS.md).

Run implementation checks with:

```powershell
python -m pytest -q
```

The suite includes focused Commerce safety probes, memory/reorder tests, streaming/agent tests, authenticated MCP transport tests and Hindi/Hinglish constraint-parser tests. The MCP-dependent tests require a successful install of all packages in `requirements.txt`.

## Render deployment

The included [`render.yaml`](render.yaml) defines the web service, `/health` check and a persistent disk at `/var/data`. Create a Render Blueprint from the public GitHub repository. Add `LLM_API_KEY`, `LLM_BASE_URL` and `LLM_MODEL` in Render's secret environment settings when the chosen key is ready. `AUTH_SECRET` is generated by the Blueprint. `RENDER_EXTERNAL_URL` is read when available to configure the MCP host allowlist. Do not use multiple app workers with the local SQLite file; the provided single-process start command is intentional.

Render's persistent disk requires a paid web-service plan. If using a free ephemeral instance, cart, account and order data can disappear after a restart or deploy. Confirm the deployed `/health`, `/api/eval/token`, and MCP `tools/list` before submitting the live link.

## Scope and remaining limitations

- Group ordering is not implemented; it is an optional bonus, not a mandatory Round 2 requirement.
- Hindi/Hinglish normalization covers common ordering phrases only. Use English for phrasing outside the tested patterns.
- Delivery ETA is an estimate based on straight-line distance and a fixed assumed travel speed, not a live maps/traffic integration.
- A real LLM provider key is optional for local deterministic operation, but must be configured and verified if the walkthrough is expected to demonstrate live model tool calling.
- The source archive has not been deployed from this consolidated build in this packaging environment. Run the test, evaluation and deployed MCP smoke commands above before claiming live verification.

## Final handoff

See [`SUBMISSION_CHECKLIST.md`](SUBMISSION_CHECKLIST.md) for the clean install, complete test/evaluation, MCP smoke-test, deployment and walkthrough steps. [`VALIDATION_REPORT.md`](VALIDATION_REPORT.md) records exactly which checks passed in the packaging environment and which still require installing the MCP dependencies and verifying a live deployment.

## Key references

- [MCP Python SDK: Streamable HTTP in an ASGI app](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/asgi.md)
- [MCP Python SDK: deployment host and origin allowlists](https://github.com/modelcontextprotocol/python-sdk/blob/main/docs/run/deploy.md)
- [Render: deploy a FastAPI app](https://render.com/docs/deploy-fastapi)
