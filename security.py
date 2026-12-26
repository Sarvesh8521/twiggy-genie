"""Small, dependency-free password and bearer-token helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
from typing import Any


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _secret() -> bytes:
    configured = os.getenv("AUTH_SECRET", "").strip()
    if os.getenv("ENVIRONMENT", "development").lower() == "production":
        if len(configured) < 32:
            raise RuntimeError("AUTH_SECRET must be set to at least 32 characters in production.")
        return configured.encode("utf-8")
    return (configured or "local-dev-only-change-before-deploy").encode("utf-8")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 310_000)
    return f"pbkdf2_sha256$310000${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str | None) -> bool:
    if not encoded:
        return False
    try:
        algorithm, rounds, salt_text, digest_text = encoded.split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        actual = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), _unb64(salt_text), int(rounds)
        )
        return hmac.compare_digest(actual, _unb64(digest_text))
    except (ValueError, TypeError):
        return False


def issue_token(user_id: str, lifetime_seconds: int = 60 * 60 * 24 * 14) -> str:
    now = int(time.time())
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = _b64(json.dumps({"sub": user_id, "iat": now, "exp": now + lifetime_seconds}, separators=(",", ":")).encode())
    signing = f"{header}.{payload}".encode("ascii")
    signature = _b64(hmac.new(_secret(), signing, hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def verify_token(token: str) -> dict[str, Any] | None:
    try:
        header, payload, signature = token.split(".")
        signing = f"{header}.{payload}".encode("ascii")
        expected = hmac.new(_secret(), signing, hashlib.sha256).digest()
        if not hmac.compare_digest(expected, _unb64(signature)):
            return None
        claims = json.loads(_unb64(payload))
        if claims.get("exp", 0) <= int(time.time()) or not claims.get("sub"):
            return None
        return claims
    except (ValueError, TypeError, json.JSONDecodeError):
        return None
