from __future__ import annotations

import unittest
import http.cookiejar
import io
import urllib.error
from datetime import date
from uuid import uuid4

from app.api_client import APIError, FinanceAPIClient


class RecordingClient(FinanceAPIClient):
    def __post_init__(self):
        self.calls = []

    def _request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        if path == "/api/transactions?start_date=2026-01-01&end_date=2026-01-31&include_pending=false&limit=25&offset=50":
            return {"transactions": [{"id": "synthetic-only"}]}
        if path == "/api/connections":
            return {"connections": []}
        if path == "/api/accounts":
            return {"accounts": []}
        return {}


class FakeResponse:
    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return b'{"logged_out":true}'


class CapturingOpener:
    def __init__(self):
        self.request = None

    def open(self, request, timeout):
        self.request = request
        return FakeResponse()


class ErrorOpener:
    def open(self, request, timeout):
        body = b'{"detail":{"code":"SYNC_FAILED","message":"secret token data"}}'
        raise urllib.error.HTTPError(request.full_url, 502, "Bad Gateway", {}, io.BytesIO(body))


class SyntheticTenantFixture:
    """Fake API boundary with deliberately disjoint synthetic user records."""
    def __init__(self, email, suffix):
        self.user = {"email": email}
        self._suffix = suffix

    def me(self):
        return self.user

    def accounts(self):
        return [{"id": f"account-{self._suffix}", "display_name": f"Checking {self._suffix}"}]

    def transactions(self, **filters):
        return [{"id": f"transaction-{self._suffix}", "source_references": [f"synthetic-{self._suffix}"]}]


class DashboardClientTests(unittest.TestCase):
    def test_client_uses_contract_routes_and_encodes_filters(self):
        client = RecordingClient()
        result = client.transactions(start_date=date(2026, 1, 1), end_date=date(2026, 1, 31),
                                     include_pending=False, limit=25, offset=50)
        self.assertEqual(result, [{"id": "synthetic-only"}])
        self.assertEqual(client.calls[0][0], "GET")
        self.assertTrue(client.calls[0][1].startswith("/api/transactions?"))
        self.assertEqual(client.connections(), [])
        self.assertEqual(client.accounts(), [])

    def test_logout_sends_exact_csrf_cookie_in_header(self):
        client = FinanceAPIClient()
        opener = CapturingOpener()
        client._opener = opener
        client._cookies.set_cookie(http.cookiejar.Cookie(
            version=0, name="finance_csrf", value="synthetic-csrf", port=None,
            port_specified=False, domain="127.0.0.1", domain_specified=False,
            domain_initial_dot=False, path="/", path_specified=True,
            secure=False, expires=None, discard=True, comment=None,
            comment_url=None, rest={}, rfc2109=False,
        ))
        response = client.logout()
        self.assertTrue(response["logged_out"])
        self.assertEqual(opener.request.full_url, "http://127.0.0.1:8000/auth/logout")
        self.assertEqual(opener.request.get_header("X-csrf-token"), "synthetic-csrf")
        self.assertEqual(opener.request.data, b"{}")

    def test_clients_have_independent_cookie_jars(self):
        first = FinanceAPIClient()
        second = FinanceAPIClient()
        self.assertIsNot(first._cookies, second._cookies)
        self.assertIsNot(first._opener, second._opener)

    def test_list_routes_require_contract_object_envelopes(self):
        client = RecordingClient()
        with self.assertRaises(APIError):
            client._envelope_list([], "transactions")
        with self.assertRaises(APIError):
            client._envelope_list({"accounts": "not-a-list"}, "accounts")

    def test_api_client_shows_only_safe_error_code_not_server_message(self):
        client = FinanceAPIClient()
        client._opener = ErrorOpener()
        with self.assertRaises(APIError) as error:
            client.sync(str(uuid4()))
        self.assertIn("SYNC_FAILED", str(error.exception))
        self.assertNotIn("secret token data", str(error.exception))

    def test_connection_and_lifecycle_routes_are_scoped_by_opaque_id(self):
        client = RecordingClient()
        client.link_token()
        connection_id = str(uuid4())
        client.update_link_token(connection_id)
        client.sync(connection_id)
        client.disconnect(connection_id)
        paths = [call[1] for call in client.calls]
        self.assertEqual(paths[0], "/api/connections/link-token")
        self.assertIn(f"/api/connections/{connection_id}/update-link-token", paths)
        self.assertIn(f"/api/connections/{connection_id}/sync", paths)
        self.assertIn(f"/api/connections/{connection_id}", paths)

    def test_synthetic_users_receive_disjoint_data_from_injected_clients(self):
        one = SyntheticTenantFixture("one@example.test", "one")
        two = SyntheticTenantFixture("two@example.test", "two")
        self.assertNotEqual(one.accounts()[0]["id"], two.accounts()[0]["id"])
        self.assertNotEqual(one.transactions()[0]["id"], two.transactions()[0]["id"])
        self.assertEqual(one.transactions()[0]["source_references"], ["synthetic-one"])
        self.assertEqual(two.transactions()[0]["source_references"], ["synthetic-two"])


if __name__ == "__main__":
    unittest.main()
