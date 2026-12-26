"""SQLite persistence for Twiggy Genie.

The app uses one short-lived connection per operation. On Render, point
DATABASE_PATH at a mounted persistent disk (see README.md).
"""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

ROOT = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(ROOT / "data")))
DATABASE_PATH = os.getenv("DATABASE_PATH", str(ROOT / "twiggy.sqlite3"))


def connect() -> sqlite3.Connection:
    db = sqlite3.connect(DATABASE_PATH, timeout=15)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys = ON")
    db.execute("PRAGMA busy_timeout = 15000")
    return db


@contextmanager
def transaction() -> Iterator[sqlite3.Connection]:
    db = connect()
    try:
        db.execute("BEGIN IMMEDIATE")
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def json_load(value: str | None, fallback: Any = None) -> Any:
    if value is None:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def initialize() -> None:
    Path(DATABASE_PATH).parent.mkdir(parents=True, exist_ok=True)
    with transaction() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
              id TEXT PRIMARY KEY,
              email TEXT UNIQUE,
              password_hash TEXT,
              diet TEXT NOT NULL,
              allergens TEXT NOT NULL DEFAULT '[]',
              city TEXT NOT NULL,
              address TEXT NOT NULL DEFAULT '',
              budget INTEGER NOT NULL DEFAULT 500,
              address_lat REAL,
              address_lng REAL,
              created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS restaurants (
              id TEXT PRIMARY KEY, name TEXT NOT NULL, city TEXT NOT NULL,
              cuisine TEXT NOT NULL, description TEXT NOT NULL, lat REAL NOT NULL,
              lng REAL NOT NULL, rating REAL NOT NULL, open_hours TEXT NOT NULL,
              is_open INTEGER NOT NULL, price_band INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS restaurants_city_idx ON restaurants(city);
            CREATE TABLE IF NOT EXISTS dishes (
              id TEXT PRIMARY KEY, restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
              name TEXT NOT NULL, veg_type TEXT NOT NULL, jain_friendly INTEGER NOT NULL,
              spice_level INTEGER NOT NULL, allergens TEXT NOT NULL, price INTEGER NOT NULL,
              prep_minutes INTEGER NOT NULL, rating REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS dishes_restaurant_idx ON dishes(restaurant_id);
            CREATE INDEX IF NOT EXISTS dishes_name_idx ON dishes(name);
            CREATE TABLE IF NOT EXISTS cart_items (
              user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              dish_id TEXT NOT NULL REFERENCES dishes(id), quantity INTEGER NOT NULL CHECK(quantity > 0),
              PRIMARY KEY(user_id, dish_id)
            );
            CREATE TABLE IF NOT EXISTS confirmations (
              id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              cart_digest TEXT NOT NULL, expires_at REAL NOT NULL, used_at REAL,
              budget_ack_required INTEGER NOT NULL DEFAULT 0, budget_ack_at REAL,
              constraints_json TEXT NOT NULL DEFAULT '{}'
            );
            CREATE TABLE IF NOT EXISTS orders (
              id TEXT PRIMARY KEY, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              status TEXT NOT NULL, total INTEGER NOT NULL, items TEXT NOT NULL,
              restaurant_id TEXT NOT NULL REFERENCES restaurants(id), address TEXT NOT NULL,
              created_at REAL NOT NULL, updated_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS orders_user_idx ON orders(user_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS genie_sessions (
              id TEXT NOT NULL, user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
              state TEXT NOT NULL DEFAULT '{}', updated_at REAL NOT NULL,
              PRIMARY KEY(user_id,id)
            );
            CREATE TABLE IF NOT EXISTS user_preferences (
              user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
              spice_ceiling INTEGER NOT NULL DEFAULT 5 CHECK(spice_ceiling BETWEEN 1 AND 5),
              preferred_cuisine TEXT,
              updated_at REAL NOT NULL
            );
            """
        )
        # Existing Round 2 databases are upgraded in place.
        confirmation_columns = {row[1] for row in db.execute("PRAGMA table_info(confirmations)").fetchall()}
        if "budget_ack_at" not in confirmation_columns:
            db.execute("ALTER TABLE confirmations ADD COLUMN budget_ack_at REAL")
        if "constraints_json" not in confirmation_columns:
            db.execute("ALTER TABLE confirmations ADD COLUMN constraints_json TEXT NOT NULL DEFAULT '{}'")
        if db.execute("SELECT COUNT(*) FROM restaurants").fetchone()[0] == 0:
            restaurants = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
            dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))
            db.executemany(
                "INSERT INTO restaurants VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [(
                    r["id"], r["name"], r["city"], r["cuisine"], r["description"],
                    r["lat"], r["lng"], r["rating"], r["open_hours"], int(r["is_open"]), r["price_band"]
                ) for r in restaurants],
            )
            db.executemany(
                "INSERT INTO dishes VALUES (?,?,?,?,?,?,?,?,?,?)",
                [(
                    d["id"], d["restaurant_id"], d["name"], d["veg_type"], int(d["jain_friendly"]),
                    d["spice_level"], json.dumps(d["allergens"]), d["price"], d["prep_minutes"], d["rating"]
                ) for d in dishes],
            )


def profile_row(db: sqlite3.Connection, user_id: str) -> dict[str, Any] | None:
    row = db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    if row is None:
        return None
    result = dict(row)
    result["allergens"] = json_load(result["allergens"], [])
    result.pop("password_hash", None)
    return result


def session_state(db: sqlite3.Connection, user_id: str, session_id: str) -> dict[str, Any]:
    row = db.execute(
        "SELECT state FROM genie_sessions WHERE id = ? AND user_id = ?", (session_id, user_id)
    ).fetchone()
    return json_load(row["state"], {}) if row else {}


def save_session(db: sqlite3.Connection, user_id: str, session_id: str, state: dict[str, Any], now: float) -> None:
    db.execute(
        "INSERT INTO genie_sessions(id,user_id,state,updated_at) VALUES(?,?,?,?) "
        "ON CONFLICT(user_id,id) DO UPDATE SET state=excluded.state, updated_at=excluded.updated_at",
        (session_id, user_id, json.dumps(state), now),
    )
