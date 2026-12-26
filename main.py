from __future__ import annotations

import asyncio
import contextlib
import json
import os
import re
import time
import uuid
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from starlette.types import ASGIApp, Receive, Scope, Send

from agent import agent
from commerce import ORDER_STATES, CommerceError, commerce
from mcp.server.transport_security import TransportSecuritySettings
from mcp_tools import active_user_id, mcp
from security import hash_password, issue_token, verify_password, verify_token
from store import connect, initialize, profile_row, transaction

ROOT = os.path.dirname(os.path.abspath(__file__))
CITIES = {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}
DIETS = {"veg", "jain", "eggetarian", "nonveg"}


class ProfileInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    diet: Literal["veg", "jain", "eggetarian", "nonveg"] = "veg"
    allergens: list[str] = Field(default_factory=list, max_length=20)
    city: str = "Bengaluru"
    address: str = Field(default="", max_length=400)
    budget: int = Field(default=500, ge=1, le=100000)
    address_lat: float | None = Field(default=None, ge=-90, le=90)
    address_lng: float | None = Field(default=None, ge=-180, le=180)

    @field_validator("city")
    @classmethod
    def valid_city(cls, value: str) -> str:
        if value not in CITIES:
            raise ValueError("Choose one of the six supported cities.")
        return value

    @field_validator("allergens")
    @classmethod
    def clean_allergens(cls, values: list[str]) -> list[str]:
        cleaned = list(dict.fromkeys(" ".join(x.lower().replace("_", " ").split()) for x in values if x.strip()))
        allowed = {"peanut", "dairy", "gluten", "soy", "tree nut", "egg", "shellfish"}
        if any(x not in allowed for x in cleaned):
            raise ValueError(f"Allergens must be selected from: {', '.join(sorted(allowed))}.")
        return cleaned

    @model_validator(mode="after")
    def coordinates_pair(self) -> "ProfileInput":
        if (self.address_lat is None) != (self.address_lng is None):
            raise ValueError("address_lat and address_lng must be supplied together.")
        return self


class SignUpInput(ProfileInput):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=10, max_length=200)

    @field_validator("email")
    @classmethod
    def clean_email(cls, value: str) -> str:
        email = value.strip().lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
            raise ValueError("Enter a valid email address.")
        return email


class LoginInput(BaseModel):
    email: str
    password: str


class ChatInput(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    session_id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=8, max_length=80)
    language: Literal["en-IN", "hi-IN", "hinglish-IN"] = "en-IN"


class EvalTokenInput(ProfileInput):
    pass


class CartAddInput(BaseModel):
    dish_id: str
    quantity: int = Field(default=1, ge=1, le=99)
    replace_dish_id: str | None = None
    max_total: int | None = Field(default=None, ge=1, le=100000)
    max_eta_minutes: int | None = Field(default=None, ge=1, le=360)
    vegetarian_only: bool = False
    avoid_allergens: list[str] | None = Field(default=None, max_length=20)


class CartQuantityInput(BaseModel):
    quantity: int = Field(ge=1, le=99)
    max_total: int | None = Field(default=None, ge=1, le=100000)
    max_eta_minutes: int | None = Field(default=None, ge=1, le=360)
    vegetarian_only: bool = False
    avoid_allergens: list[str] | None = Field(default=None, max_length=20)


class PreviewInput(BaseModel):
    max_total: int | None = Field(default=None, ge=1, le=100000)
    max_eta_minutes: int | None = Field(default=None, ge=1, le=360)
    vegetarian_only: bool = False
    avoid_allergens: list[str] = Field(default_factory=list, max_length=20)


class PlaceOrderInput(BaseModel):
    confirmation_id: str = Field(min_length=16, max_length=100)
    budget_acknowledged: bool = False
    final_confirmation: bool = False


def _auth_user_id(request: Request) -> str:
    header = request.headers.get("authorization", "")
    if not header.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail={"code": "missing_token", "message": "Bearer token required."})
    claims = verify_token(header[7:].strip())
    if not claims:
        raise HTTPException(status_code=401, detail={"code": "invalid_token", "message": "Bearer token is invalid or expired."})
    return str(claims["sub"])


def _user_profile(user_id: str) -> dict[str, Any]:
    try:
        return commerce.profile(user_id)
    except CommerceError as exc:
        raise HTTPException(status_code=401, detail={"code": exc.code, "message": exc.message}) from exc


class MCPBearerMiddleware:
    """Authenticate every MCP HTTP request and scope tools to the token user."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        raw = headers.get(b"authorization", b"").decode("latin1")
        claims = verify_token(raw[7:].strip()) if raw.lower().startswith("bearer ") else None
        if not claims:
            response = JSONResponse({"error": "unauthorized", "message": "A valid Twiggy bearer token is required."}, status_code=401)
            await response(scope, receive, send)
            return
        token = active_user_id.set(str(claims["sub"]))
        try:
            await self.app(scope, receive, send)
        finally:
            active_user_id.reset(token)


def _mcp_security() -> TransportSecuritySettings:
    external_url = os.getenv("RENDER_EXTERNAL_URL", "")
    url_host = urlsplit(external_url).netloc if external_url else ""
    host = os.getenv("RENDER_EXTERNAL_HOSTNAME", "") or url_host or "localhost:8000"
    hosts = [host, f"{host}:*", "localhost:*", "127.0.0.1:*"]
    hosts.extend(x.strip() for x in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if x.strip())
    origin_host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    origins = [
        f"https://{origin_host}", "http://localhost:8000", "http://127.0.0.1:8000",
        "http://localhost:6274", "http://127.0.0.1:6274",
        "http://localhost:5173", "http://127.0.0.1:5173",
    ]
    origins.extend(x.strip() for x in os.getenv("MCP_ALLOWED_ORIGINS", "").split(",") if x.strip())
    return TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)


mcp_http_app = mcp.streamable_http_app(transport_security=_mcp_security())


@contextlib.asynccontextmanager
async def lifespan(_: FastAPI):
    initialize()
    # Mounted ASGI apps do not run their own lifespan under FastAPI.
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Twiggy Genie", version="1.0.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=os.path.join(ROOT, "static")), name="static")


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(self), geolocation=()")
    return response


@app.exception_handler(CommerceError)
async def commerce_error_handler(_: Request, exc: CommerceError):
    return JSONResponse(status_code=exc.status, content={"error": exc.code, "message": exc.message})


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "twiggy-genie"}


@app.get("/api/meta")
def metadata() -> dict[str, Any]:
    return {"cities": sorted(CITIES), "diets": sorted(DIETS), "allergens": ["peanut", "dairy", "gluten", "soy", "tree nut", "egg", "shellfish"]}


@app.post("/api/eval/token")
def eval_token(body: EvalTokenInput) -> dict[str, str]:
    user_id = "eval_" + uuid.uuid4().hex
    with transaction() as db:
        db.execute(
            "INSERT INTO users(id,email,password_hash,diet,allergens,city,address,budget,address_lat,address_lng,created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (user_id, None, None, body.diet, json.dumps(body.allergens), body.city,
             body.address or f"{body.city}, India", body.budget,
             body.address_lat, body.address_lng, time.time()),
        )
    return {"token": issue_token(user_id)}


@app.post("/api/auth/signup")
def signup(body: SignUpInput) -> dict[str, Any]:
    user_id = "usr_" + uuid.uuid4().hex
    try:
        with transaction() as db:
            db.execute(
                "INSERT INTO users(id,email,password_hash,diet,allergens,city,address,budget,address_lat,address_lng,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (user_id, body.email, hash_password(body.password), body.diet,
                 json.dumps(body.allergens), body.city, body.address or f"{body.city}, India",
                 body.budget, body.address_lat, body.address_lng, time.time()),
            )
    except Exception as exc:
        if "UNIQUE constraint failed: users.email" in str(exc):
            raise HTTPException(status_code=409, detail={"code": "email_exists", "message": "An account with that email already exists."}) from exc
        raise
    return {"token": issue_token(user_id), "profile": _user_profile(user_id)}


@app.post("/api/auth/login")
def login(body: LoginInput) -> dict[str, Any]:
    with transaction() as db:
        row = db.execute("SELECT id,password_hash FROM users WHERE email=?", (body.email.strip().lower(),)).fetchone()
    if row is None or not verify_password(body.password, row["password_hash"]):
        raise HTTPException(status_code=401, detail={"code": "bad_credentials", "message": "Email or password is incorrect."})
    return {"token": issue_token(row["id"]), "profile": _user_profile(row["id"])}


@app.get("/api/profile")
def get_profile(user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return _user_profile(user_id)


@app.patch("/api/profile")
def update_profile(body: ProfileInput, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    with transaction() as db:
        cur = db.execute(
            "UPDATE users SET diet=?,allergens=?,city=?,address=?,budget=?,address_lat=?,address_lng=? WHERE id=?",
            (body.diet, json.dumps(body.allergens), body.city, body.address or f"{body.city}, India",
             body.budget, body.address_lat, body.address_lng, user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=401, detail={"code": "user_not_found", "message": "User not found."})
    return _user_profile(user_id)


@app.get("/api/cart")
def get_cart(user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.view_cart(user_id)


@app.get("/api/restaurants")
def search_restaurants(
    q: str = Query(default="", max_length=100),
    city: str | None = None,
    cuisine: str | None = None,
    vegetarian_only: bool = False,
    max_price: int | None = Query(default=None, ge=1, le=100000),
    min_rating: float | None = Query(default=None, ge=0, le=5),
    max_eta_minutes: int | None = Query(default=None, ge=1, le=360),
    open_only: bool = True,
    limit: int = Query(default=10, ge=1, le=30),
    user_id: str = Depends(_auth_user_id),
) -> dict[str, Any]:
    return commerce.search_restaurants(user_id, q, city, cuisine, vegetarian_only, max_price, min_rating, max_eta_minutes, open_only, limit)


@app.get("/api/restaurants/{restaurant_id}/menu")
def restaurant_menu(restaurant_id: str, safe_only: bool = False, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.get_menu(user_id, restaurant_id, safe_only)


@app.post("/api/cart/items")
def add_cart_item(body: CartAddInput, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.add_to_cart(
        user_id, body.dish_id, body.quantity, body.replace_dish_id, body.max_total,
        body.max_eta_minutes, body.vegetarian_only, body.avoid_allergens,
    )


@app.patch("/api/cart/items/{dish_id}")
def change_cart_quantity(dish_id: str, body: CartQuantityInput, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.set_quantity(
        user_id, dish_id, body.quantity, body.max_total, body.max_eta_minutes,
        body.vegetarian_only, body.avoid_allergens,
    )


@app.delete("/api/cart/items/{dish_id}")
def delete_cart_item(dish_id: str, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.remove_from_cart(user_id, dish_id)


@app.delete("/api/cart")
def clear_cart(user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.remove_from_cart(user_id)


@app.get("/api/orders")
def list_orders(user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    with transaction() as db:
        rows = db.execute("SELECT * FROM orders WHERE user_id=? ORDER BY created_at DESC LIMIT 25", (user_id,)).fetchall()
    return {"orders": [{**dict(row), "items": json.loads(row["items"])} for row in rows]}


@app.post("/api/orders/preview")
def preview_order(body: PreviewInput | None = None, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.preview_order(user_id, body.model_dump() if body is not None else None)


@app.post("/api/orders")
def place_order(body: PlaceOrderInput, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.place_order(user_id, body.confirmation_id, body.budget_acknowledged, body.final_confirmation)


@app.get("/api/orders/{order_id}")
def get_order(order_id: str, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.track_order(user_id, order_id)


@app.get("/api/orders/{order_id}/events")
async def order_events(order_id: str, request: Request, user_id: str = Depends(_auth_user_id)) -> StreamingResponse:
    # Check ownership before opening the streaming response, then check on every poll too.
    commerce.track_order(user_id, order_id)
    last_id = request.headers.get("last-event-id", "").strip().upper()

    async def events():
        sent: set[str] = set()
        if last_id in ORDER_STATES:
            sent.update(ORDER_STATES[:ORDER_STATES.index(last_id) + 1])
        while True:
            if await request.is_disconnected():
                break
            try:
                order = await asyncio.to_thread(commerce.track_order, user_id, order_id)
            except CommerceError:
                yield "event: error\ndata: " + json.dumps({"order_id": order_id, "message": "Order is no longer available to this user."}) + "\n\n"
                break
            current = order["status"]
            if current in ORDER_STATES:
                end = ORDER_STATES.index(current)
                for status in ORDER_STATES[:end + 1]:
                    if status in sent:
                        continue
                    sent.add(status)
                    payload = {"order_id": order_id, "status": status, "total": order["total"], "updated_at": order["updated_at"]}
                    yield f"id: {status}\nevent: status\ndata: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
            elif current == "CANCELLED" and current not in sent:
                sent.add(current)
                payload = {"order_id": order_id, "status": current, "total": order["total"], "updated_at": order["updated_at"]}
                yield f"id: {current}\nevent: status\ndata: " + json.dumps(payload, ensure_ascii=False) + "\n\n"
            if current in ("DELIVERED", "CANCELLED"):
                break
            yield ": keep-alive\n\n"
            await asyncio.sleep(2)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@app.post("/api/orders/{order_id}/cancel")
def cancel_order(order_id: str, user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    return commerce.cancel_order(user_id, order_id)


@app.post("/api/chat/stream")
async def chat_stream(body: ChatInput, request: Request, user_id: str = Depends(_auth_user_id)) -> StreamingResponse:
    auth = request.headers.get("authorization", "")
    bearer = auth[7:].strip() if auth.lower().startswith("bearer ") else ""

    async def events():
        try:
            async for event in agent.stream(user_id, body.session_id, body.text, bearer, body.language):
                yield f"event: {event['event']}\ndata: " + json.dumps(event["data"], ensure_ascii=False) + "\n\n"
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            yield "event: error\ndata: " + json.dumps({"message": "Genie could not complete the request.", "detail": type(exc).__name__}) + "\n\n"
            yield "event: done\ndata: " + json.dumps({"provider": "mcp-error", "error": type(exc).__name__}) + "\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive"})


@app.get("/api/chat/history")
def chat_history(session_id: str = Query(min_length=8, max_length=80), user_id: str = Depends(_auth_user_id)) -> dict[str, Any]:
    with transaction() as db:
        row = db.execute("SELECT state FROM genie_sessions WHERE user_id=? AND id=?", (user_id, session_id)).fetchone()
    if row is None:
        return {"messages": []}
    state = json.loads(row["state"] or "{}")
    messages = state.get("chat_history", [])
    safe_messages = [item for item in messages[-60:] if item.get("role") in ("user", "assistant") and isinstance(item.get("text"), str)]
    return {"messages": safe_messages}


@app.get("/")
def index() -> FileResponse:
    return FileResponse(os.path.join(ROOT, "static", "index.html"))


# The MCP sub-app owns /mcp. Mount it last so the REST and UI routes above win.
app.mount("/", MCPBearerMiddleware(mcp_http_app))
