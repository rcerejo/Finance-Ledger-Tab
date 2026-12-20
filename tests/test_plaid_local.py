from __future__ import annotations

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from typing import Any

from integration.plaid_local import (
    PlaidAPIError,
    PlaidConfig,
    PlaidLocalService,
    normalized_plaid_amount,
)


class MemoryTokenStore:
    def __init__(self) -> None:
        self.values: dict[str, str] = {}

    def ensure_secure(self) -> None:
        return None

    def get(self, item_id: str) -> str | None:
        return self.values.get(item_id)

    def set(self, item_id: str, access_token: str) -> None:
        self.values[item_id] = access_token

    def delete(self, item_id: str) -> None:
        self.values.pop(item_id, None)


class FakePlaidAPI:
    def __init__(self) -> None:
        self.sync_responses: list[dict[str, Any] | PlaidAPIError] = []
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self, config: PlaidConfig, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        self.calls.append((path, payload.copy()))
        if path == "/link/token/create":
            return {"link_token": "link-sandbox-test"}
        if path == "/item/public_token/exchange":
            return {"item_id": "item-test-1", "access_token": "secret-access-token"}
        if path == "/transactions/sync":
            next_response = self.sync_responses.pop(0)
            if isinstance(next_response, PlaidAPIError):
                raise next_response
            return next_response
        if path == "/item/remove":
            return {"removed": True}
        raise AssertionError(f"Unexpected Plaid endpoint: {path}")


def plaid_transaction(
    transaction_id: str,
    *,
    amount: float,
    name: str,
    date: str = "2026-02-10",
    authorized_date: str | None = None,
) -> dict[str, Any]:
    return {
        "transaction_id": transaction_id,
        "account_id": "account-test-1",
        "amount": amount,
        "date": date,
        "authorized_date": authorized_date,
        "name": name,
        "original_description": name.upper(),
        "merchant_name": name,
        "iso_currency_code": "USD",
        "pending": False,
    }


class PlaidLocalServiceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.db_path = Path(self.directory.name) / "finance.sqlite"
        self.config = PlaidConfig("test-client", "test-secret", "sandbox", self.db_path)
        self.token_store = MemoryTokenStore()
        self.api = FakePlaidAPI()
        self.service = PlaidLocalService(self.config, self.token_store, self.api)

    def tearDown(self) -> None:
        self.directory.cleanup()

    def test_plaid_amounts_are_normalized_to_project_sign_convention(self) -> None:
        self.assertEqual(normalized_plaid_amount(18.25), -18.25)
        self.assertEqual(normalized_plaid_amount(-5.0), 5.0)

    def test_configuration_fails_closed_for_production(self) -> None:
        from unittest.mock import patch

        with patch.dict("os.environ", {"PLAID_ENV": "production"}):
            with self.assertRaisesRegex(ValueError, "Only Plaid Sandbox"):
                PlaidConfig.from_env()

    def test_link_connect_paginates_and_sync_applies_added_modified_removed(self) -> None:
        self.api.sync_responses = [
            {
                "added": [plaid_transaction("tx-one", amount=18.25, name="Cafe")],
                "modified": [],
                "removed": [],
                "has_more": True,
                "next_cursor": "cursor-page-one",
            },
            {
                "added": [plaid_transaction("tx-two", amount=-5.0, name="Refund")],
                "modified": [],
                "removed": [],
                "has_more": False,
                "next_cursor": "cursor-initial",
            },
            {
                "added": [],
                "modified": [plaid_transaction("tx-one", amount=19.5, name="Cafe Posted")],
                "removed": [{"transaction_id": "tx-two"}],
                "has_more": False,
                "next_cursor": "cursor-updated",
            },
        ]

        linked = self.service.connect("public-temporary", "ins-test", "Bank of America")
        self.assertEqual(linked["status"], "synced")
        self.assertEqual(linked["added"], 2)
        self.assertEqual(self.token_store.get("item-test-1"), "secret-access-token")
        sync_call_cursors = [
            payload["cursor"]
            for path, payload in self.api.calls
            if path == "/transactions/sync"
        ]
        self.assertEqual(sync_call_cursors[:2], ["", "cursor-page-one"])

        updated = self.service.sync_item("item-test-1")
        self.assertEqual(updated["modified"], 1)
        self.assertEqual(updated["removed"], 1)
        with closing(sqlite3.connect(self.db_path)) as connection:
            rows = connection.execute(
                "SELECT bank_name, transaction_date, posting_date, raw_description, amount, parser_method "
                "FROM raw_transactions"
            ).fetchall()
            cursor = connection.execute(
                "SELECT transaction_cursor FROM plaid_connections WHERE item_id = ?",
                ("item-test-1",),
            ).fetchone()[0]
            stored_rows = connection.execute("SELECT raw_row_text FROM raw_transactions").fetchall()

        self.assertEqual(rows, [("Bank of America", "2026-02-10", "", "CAFE POSTED", -19.5, "plaid")])
        self.assertEqual(cursor, "cursor-updated")
        self.assertNotIn("secret-access-token", str(stored_rows))

    def test_transaction_posting_and_authorized_dates_are_preserved(self) -> None:
        self.api.sync_responses = [
            {
                "added": [
                    plaid_transaction(
                        "tx-date",
                        amount=10,
                        name="Store",
                        date="2026-02-12",
                        authorized_date="2026-02-10",
                    )
                ],
                "modified": [],
                "removed": [],
                "has_more": False,
                "next_cursor": "cursor-date",
            }
        ]
        self.service.connect("public-temporary", "ins-test", "Test Bank")
        with closing(sqlite3.connect(self.db_path)) as connection:
            row = connection.execute(
                "SELECT transaction_date, posting_date, amount FROM raw_transactions"
            ).fetchone()
        self.assertEqual(row, ("2026-02-10", "2026-02-12", -10.0))

    def test_tokens_are_not_written_to_sqlite_and_disconnect_deletes_local_rows(self) -> None:
        self.api.sync_responses = [
            {
                "added": [plaid_transaction("tx-one", amount=7, name="Store")],
                "modified": [],
                "removed": [],
                "has_more": False,
                "next_cursor": "cursor-one",
            }
        ]
        self.service.connect("public-temporary", "ins-test", "Test Bank")
        with closing(sqlite3.connect(self.db_path)) as connection:
            contents = str(connection.execute("SELECT * FROM plaid_connections").fetchall())
            transaction_count = connection.execute("SELECT count(*) FROM raw_transactions").fetchone()[0]
        self.assertNotIn("secret-access-token", contents)
        self.assertEqual(transaction_count, 1)

        self.service.disconnect("item-test-1")

        self.assertIsNone(self.token_store.get("item-test-1"))
        with closing(sqlite3.connect(self.db_path)) as connection:
            self.assertEqual(connection.execute("SELECT count(*) FROM raw_transactions").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM plaid_connections").fetchone()[0], 0)
            self.assertEqual(connection.execute("SELECT count(*) FROM raw_statement_files").fetchone()[0], 0)

    def test_initial_transaction_not_ready_keeps_connection_for_retry(self) -> None:
        self.api.sync_responses = [PlaidAPIError("PRODUCT_NOT_READY")]
        result = self.service.connect("public-temporary", "ins-test", "Test Bank")
        self.assertEqual(result["status"], "waiting_for_transactions")
        self.assertIsNotNone(self.token_store.get("item-test-1"))
        with closing(sqlite3.connect(self.db_path)) as connection:
            status = connection.execute(
                "SELECT sync_status FROM plaid_connections WHERE item_id = ?", ("item-test-1",)
            ).fetchone()[0]
        self.assertEqual(status, "waiting_for_transactions")


if __name__ == "__main__":
    unittest.main()
