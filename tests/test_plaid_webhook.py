from __future__ import annotations

import hashlib
import json
import time
import unittest
from unittest.mock import Mock

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.webhooks import create_plaid_webhook_router
from integration.plaid_service import PlaidServiceError
from integration.plaid_webhook import InvalidWebhook, verify_plaid_webhook

class PlaidWebhookVerificationTests(unittest.TestCase):
    def setUp(self):
        self.private = ec.generate_private_key(ec.SECP256R1())
        self.jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(self.private.public_key()))
        self.jwk.update(alg="ES256", kid="synthetic-kid", use="sig", expired_at=None)

    def token(self, body: bytes, issued=1000, override_hash=None):
        claims = {"iat": issued, "request_body_sha256": override_hash or hashlib.sha256(body).hexdigest()}
        return jwt.encode(claims, self.private, algorithm="ES256", headers={"kid": "synthetic-kid"})

    def test_valid_signature_and_body_digest(self):
        body = b'{"webhook_type":"TRANSACTIONS","item_id":"sandbox-item"}'
        result = verify_plaid_webhook(body, self.token(body), lambda kid: self.jwk, now=1000)
        self.assertEqual(result["item_id"], "sandbox-item")

    def test_stale_and_body_tampered_events_rejected(self):
        body = b'{"item_id":"x"}'
        with self.assertRaises(InvalidWebhook):
            verify_plaid_webhook(body, self.token(body, issued=1), lambda kid: self.jwk, now=1000)
        token = self.token(body, override_hash="0" * 64)
        with self.assertRaises(InvalidWebhook):
            verify_plaid_webhook(body, token, lambda kid: self.jwk, now=1000)

    def test_other_algorithms_rejected_before_lookup(self):
        lookup = Mock()
        token = jwt.encode({"iat": 1000}, "synthetic", algorithm="HS256", headers={"kid": "synthetic-kid"})
        with self.assertRaises(InvalidWebhook):
            verify_plaid_webhook(b"{}", token, lookup, now=1000)
        lookup.assert_not_called()

    def test_wrong_key_and_expired_key_rejected(self):
        other = ec.generate_private_key(ec.SECP256R1())
        wrong_key = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(other.public_key()))
        for key in [{**self.jwk, "x": wrong_key["x"], "y": wrong_key["y"]},
                    {**self.jwk, "expired_at": 900}, {**self.jwk, "kid": "wrong"}]:
            with self.subTest(key=key), self.assertRaises(InvalidWebhook):
                verify_plaid_webhook(b"{}", self.token(b"{}"), lambda kid: key, now=1000)

    def test_router_distinguishes_replay_from_later_identical_body(self):
        service = Mock()
        service.webhook_key.return_value = self.jwk
        seen = set()

        def accept(event, digest):
            self.assertEqual(event["item_id"], "sandbox-item")
            is_new = digest not in seen
            seen.add(digest)
            return is_new

        service.handle_webhook.side_effect = accept
        app = FastAPI()
        app.include_router(create_plaid_webhook_router(lambda: service))
        body = b'{"item_id":"sandbox-item","webhook_code":"SYNC_UPDATES_AVAILABLE"}'
        now = int(time.time())
        first, later = self.token(body, now - 1), self.token(body, now)
        with TestClient(app) as client:
            for token, accepted in [(first, True), (first, False), (later, True)]:
                response = client.post("/api/webhooks/plaid", content=body, headers={"Plaid-Verification": token})
                self.assertEqual((response.status_code, response.json()), (202, {"accepted": accepted}))
            service.webhook_key.side_effect = PlaidServiceError("PLAID_UNAVAILABLE", 503)
            response = client.post("/api/webhooks/plaid", content=body, headers={"Plaid-Verification": first})
            self.assertEqual(response.status_code, 503)
            self.assertEqual(service.handle_webhook.call_count, 3)


if __name__ == "__main__": unittest.main()
