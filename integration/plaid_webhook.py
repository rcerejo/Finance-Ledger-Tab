from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any, Callable

import jwt


class InvalidWebhook(ValueError):
    pass


def verify_plaid_webhook(body: bytes, jwt_token: str, key_lookup: Callable[[str], dict[str, Any]],
                         *, now: int | None = None, max_age_seconds: int = 300) -> dict[str, Any]:
    """Verify Plaid's ES256 signature and raw body before parsing the event."""
    try:
        header = jwt.get_unverified_header(jwt_token)
        kid = header.get("kid")
        if header.get("alg") != "ES256" or not isinstance(kid, str) or not 1 <= len(kid) <= 128:
            raise InvalidWebhook("unsupported signature")
    except jwt.InvalidTokenError as exc:
        raise InvalidWebhook("invalid webhook header") from exc

    # Provider outages must remain retryable rather than becoming auth failures.
    jwk = key_lookup(kid)
    try:
        if (jwk.get("alg"), jwk.get("kty"), jwk.get("crv"), jwk.get("kid"), jwk.get("use")) != (
            "ES256", "EC", "P-256", kid, "sig"
        ) or jwk.get("expired_at") is not None:
            raise InvalidWebhook("invalid verification key")
        claims = jwt.decode(jwt_token, jwt.PyJWK.from_dict(jwk).key, algorithms=["ES256"],
                            options={"require": ["iat", "request_body_sha256"], "verify_iat": False})
        issued = claims["iat"]
        current = int(time.time()) if now is None else now
        if type(issued) is not int or issued > current + 30 or current - issued > max_age_seconds:
            raise InvalidWebhook("stale signature")
        expected = hashlib.sha256(body).hexdigest()
        body_hash = claims["request_body_sha256"]
        if not isinstance(body_hash, str) or not hmac.compare_digest(body_hash, expected):
            raise InvalidWebhook("body hash mismatch")
        event = json.loads(body)
        if not isinstance(event, dict):
            raise InvalidWebhook("invalid event")
        return event
    except InvalidWebhook:
        raise
    except Exception as exc:
        raise InvalidWebhook("invalid webhook signature") from exc


def webhook_digest(verified_token: str) -> str:
    # Delivery identity, not event type or body: later updates can have identical bodies.
    return hashlib.sha256(verified_token.encode("ascii")).hexdigest()
