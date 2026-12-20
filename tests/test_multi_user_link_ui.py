from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from app.api_client import FinanceAPIClient
from app import multi_user_ui


class RecordingClient(FinanceAPIClient):
    def __post_init__(self):
        self.calls = []

    def _request(self, method, path, payload=None):
        self.calls.append((method, path, payload))
        return {"status": "connected"}


class LinkUITests(unittest.TestCase):
    def test_client_posts_public_token_to_connect_exchange(self):
        client = RecordingClient()
        client.exchange("public-sandbox-token", "ins-1", "Sandbox Bank")
        method, path, payload = client.calls[0]
        self.assertEqual((method, path), ("POST", "/api/connections/exchange"))
        self.assertEqual(payload["public_token"], "public-sandbox-token")
        self.assertEqual(payload["institution_id"], "ins-1")

    def test_update_mode_completion_does_not_exchange_an_access_token(self):
        client = RecordingClient()
        client.complete_update("conn/1")
        self.assertEqual(client.calls[0], (
            "POST", "/api/connections/conn%2F1/update-complete", {}
        ))

    @patch.object(multi_user_ui, "_plaid_link_component")
    def test_launcher_only_passes_link_token_and_sandbox_mode(self, component):
        with patch.dict(os.environ, {"PLAID_ENV": "sandbox"}):
            multi_user_ui._launch_link("link-sandbox-token", key="test-link")
        component.assert_called_once_with(token="link-sandbox-token", environment="sandbox",
                                          key="test-link", default=None)

    @patch.object(multi_user_ui.st, "error")
    @patch.object(multi_user_ui, "_plaid_link_component")
    def test_launcher_fails_closed_outside_sandbox(self, component, error):
        with patch.dict(os.environ, {"PLAID_ENV": "production"}):
            result = multi_user_ui._launch_link("link-token", key="test-link")
        self.assertIsNone(result)
        component.assert_not_called()
        error.assert_called_once()

    def test_component_returns_only_public_token_and_institution_metadata(self):
        from pathlib import Path
        source = (Path(multi_user_ui.__file__).with_name("plaid_link_component") / "index.html").read_text()
        self.assertIn('type: "streamlit:setComponentValue"', source)
        self.assertIn("public_token: publicToken", source)
        self.assertNotIn("localStorage", source)
        self.assertNotIn("sessionStorage", source)
        self.assertNotIn("access_token", source)


if __name__ == "__main__":
    unittest.main()
