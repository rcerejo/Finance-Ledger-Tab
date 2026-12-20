from __future__ import annotations

import unittest
from unittest.mock import patch
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from uuid import uuid4
from sqlalchemy.exc import IntegrityError

from contracts.platform import *
from integration.plaid_local import PlaidConfig
from integration.plaid_service import MAX_SYNC_ATTEMPTS, PAGINATION_MUTATION, PlaidPlatformService, PlaidServiceError


class Vault:
    def __init__(self): self.data = {}
    def put(self, user_id, connection_id, access_token):
        ref = f"ref:{user_id}:{connection_id}"; self.data[ref] = access_token; return ref
    def get(self, user_id, connection_id, token_ref):
        if token_ref != f"ref:{user_id}:{connection_id}": raise KeyError
        return self.data[token_ref]
    def delete(self, user_id, connection_id, token_ref): self.data.pop(token_ref, None)


class Repo:
    def __init__(self, user, connection):
        self.user, self.connection = user, connection
        self.cursor = SyncCursor(None, 3); self.applied = None; self.failures = []
        self.statuses = []
    def get_connection(self, user, connection_id):
        return self.connection if user.user_id == self.user.user_id and connection_id == self.connection.id else None
    def get_sync_cursor(self, user, connection_id): return self.cursor
    def apply_transaction_sync(self, user, connection_id, added, modified, removed, cursor, completed_at, expected_cursor_revision):
        if expected_cursor_revision != self.cursor.revision: raise RuntimeError("revision conflict")
        self.applied = (added, modified, removed, cursor)
        self.cursor = SyncCursor(cursor, self.cursor.revision + 1)
        return SyncResult(connection_id, SyncStatus.SUCCEEDED, len(added), len(modified), len(removed), completed_at)
    def record_sync_failure(self, user, connection_id, safe_error_code, occurred_at): self.failures.append(safe_error_code)
    def set_connection_status(self, user, connection_id, status, safe_error_code=None): self.statuses.append(status)
    def upsert_accounts(self, *args): pass
    def update_connection_token_ref(self, *args): pass


class PlaidPlatformServiceTests(unittest.TestCase):
    def setUp(self):
        self.user = AuthenticatedUser(uuid4(), uuid4())
        self.connection = ConnectionRecord(uuid4(), self.user.user_id, "item", "ins", "Bank",
            PlaidEnvironment.SANDBOX, "", ConnectionStatus.CONNECTED, None, None)
        self.repo, self.vault = Repo(self.user, self.connection), Vault()
        self.connection = ConnectionRecord(self.connection.id, self.connection.user_id,
            self.connection.item_id, self.connection.institution_id, self.connection.institution_name,
            self.connection.environment, self.vault.put(self.user.user_id, self.connection.id, "sandbox-token"),
            self.connection.status, None, None)
        self.repo.connection = self.connection
        self.calls = []
        self.pages = []
        def api(config, path, payload):
            self.calls.append((path, payload))
            if path == "/transactions/sync":
                page = self.pages.pop(0)
                if isinstance(page, Exception):
                    raise page
                return page
            if path == "/accounts/balance/get": return {"accounts": []}
            if path == "/webhook_verification_key/get": return {"key": {"kid": payload["key_id"]}}
            return {"item_id": "item", "access_token": "new-token", "link_token": "sandbox-link"}
        self.api = api
        cfg = PlaidConfig("id", "secret", "sandbox", Path("unused"))
        self.service = PlaidPlatformService(cfg, self.repo, self.vault, api)

    def test_sync_paginates_and_commits_cursor_with_expected_revision(self):
        tx = {"transaction_id": "t1", "account_id": "a1", "amount": 2.5,
              "date": "2026-01-02", "authorized_date": "2026-01-01",
              "pending": False, "pending_transaction_id": "p1", "name": "Cafe"}
        self.pages = [
            {"added": [tx], "modified": [], "removed": [], "has_more": True, "next_cursor": "c1"},
            {"added": [], "modified": [{**tx, "amount": 3.25, "name": "Updated Cafe"}],
             "removed": [{"transaction_id": "old"}], "has_more": False, "next_cursor": "c2"},
        ]
        result = self.service.sync(self.user, self.connection.id)
        self.assertEqual(result.status, SyncStatus.SUCCEEDED)
        self.assertEqual([c[1]["cursor"] for c in self.calls if c[0] == "/transactions/sync"], ["", "c1"])
        added, modified, removed, cursor = self.repo.applied
        self.assertEqual((added[0].amount, added[0].pending_transaction_id, added[0].posting_date),
                         (Decimal("-2.5"), "p1", __import__("datetime").date(2026, 1, 2)))
        self.assertEqual((modified[0].amount, modified[0].description), (Decimal("-3.25"), "Updated Cafe"))
        self.assertEqual((removed, cursor), (["old"], "c2"))

    def test_refund_sign_is_preserved_as_positive_credit(self):
        refund = {"transaction_id": "refund", "account_id": "a1", "amount": -6.75,
                  "date": "2026-01-02", "pending": False, "name": "Merchant refund"}
        self.assertEqual(self.service._change(refund).amount, Decimal("6.75"))

    def test_sync_failure_does_not_commit_and_records_safe_error(self):
        self.pages = [RuntimeError("secret-token should not escape")]
        with self.assertRaises(PlaidServiceError): self.service.sync(self.user, self.connection.id)
        self.assertIsNone(self.repo.applied)
        self.assertEqual(self.repo.failures, ["PLAID_UNAVAILABLE"])

    def test_mutation_discards_partial_attempt_and_restarts_original_cursor(self):
        self.repo.cursor = SyncCursor("saved", 3)
        self.pages = [
            {"removed": [{"transaction_id": "discard"}], "has_more": True, "next_cursor": "p2"},
            PlaidServiceError(PAGINATION_MUTATION),
            {"removed": [{"transaction_id": "keep"}], "has_more": False, "next_cursor": "final"},
        ]
        # Inject the service-level provider result, without making a network call.
        with patch.object(self.service, "_call", side_effect=lambda path, data: self.api(None, path, data)):
            self.service.sync(self.user, self.connection.id)
        self.assertEqual([payload["cursor"] for _, payload in self.calls], ["saved", "p2", "saved"])
        self.assertEqual(self.repo.applied, ([], [], ["keep"], "final"))
        self.assertFalse(self.repo.failures)

    def test_mutation_budget_exhausted_without_commit(self):
        with patch.object(self.service, "_call", side_effect=PlaidServiceError(PAGINATION_MUTATION)) as call:
            with self.assertRaisesRegex(PlaidServiceError, PAGINATION_MUTATION):
                self.service.sync(self.user, self.connection.id)
        self.assertEqual(call.call_count, MAX_SYNC_ATTEMPTS)
        self.assertIsNone(self.repo.applied)
        self.assertEqual(self.repo.failures, [PAGINATION_MUTATION])

    def test_pagination_rejects_cycles_and_caps_unique_pages(self):
        for pages, code in [
            (["one", "one"], "PLAID_CURSOR_CYCLE"),
            (["one", "two"], "PLAID_PAGE_LIMIT"),
        ]:
            with self.subTest(code=code), patch("integration.plaid_service.MAX_SYNC_PAGES", 2):
                self.pages = [{"has_more": True, "next_cursor": cursor} for cursor in pages]
                with self.assertRaisesRegex(PlaidServiceError, code):
                    self.service.sync(self.user, self.connection.id)
                self.assertIsNone(self.repo.applied)
                self.assertEqual(self.repo.failures[-1], code)

    def test_link_reconnection_uses_update_mode_access_token(self):
        self.service.create_link_token(self.user, self.connection.id)
        path, payload = self.calls[-1]
        self.assertEqual(path, "/link/token/create")
        self.assertEqual(payload["access_token"], "sandbox-token")
        self.assertNotIn("products", payload)

    def test_update_mode_completion_keeps_existing_access_token(self):
        self.pages = [{"added": [], "modified": [], "removed": [],
                       "has_more": False, "next_cursor": "after-reconnect"}]
        result = self.service.complete_update(self.user, self.connection.id)
        self.assertEqual(result.status, SyncStatus.SUCCEEDED)
        self.assertFalse(any(path == "/item/public_token/exchange" for path, _ in self.calls))
        self.assertEqual(self.repo.statuses, [ConnectionStatus.CONNECTED])
        balance_call = next(payload for path, payload in self.calls if path == "/accounts/balance/get")
        self.assertEqual(balance_call["access_token"], "sandbox-token")

    def test_duplicate_item_is_a_safe_conflict_and_discards_new_vault_entry(self):
        def duplicate(*_args):
            raise IntegrityError("insert", {}, RuntimeError("unique item"))
        self.repo.create_connection = duplicate
        with self.assertRaises(PlaidServiceError) as error:
            self.service.exchange(self.user, "one-time-public-token", "institution", "Bank")
        self.assertEqual((error.exception.code, error.exception.status_code), ("CONNECTION_ALREADY_EXISTS", 409))
        self.assertEqual(set(self.vault.data.values()), {"sandbox-token"})


if __name__ == "__main__": unittest.main()
