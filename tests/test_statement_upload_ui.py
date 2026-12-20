import io
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.error import HTTPError
from uuid import uuid4

import pytest

from app.api_client import APIError, FinanceAPIClient
from app.statement_upload_ui import upload_statement


def test_upload_reuses_session_transport_without_sending_filename():
    client = FinanceAPIClient()
    client._cookies = [SimpleNamespace(name="finance_csrf", value="test-csrf")]
    client._opener = Mock()
    client._opener.open.return_value = io.BytesIO(
        b'{"statement":{"status":"imported","rows":1,"created":1,"matched":0}}'
    )
    account_id = str(uuid4())
    assert upload_statement(client, account_id, "private-name.csv", b"synthetic")["created"] == 1
    request = client._opener.open.call_args.args[0]
    assert request.full_url.endswith(f"/api/accounts/{account_id}/statements")
    assert request.get_header("X-csrf-token") == "test-csrf"
    assert request.get_header("Content-type") == "text/csv"
    assert request.get_header("Content-disposition") is None
    assert request.data == b"synthetic"


def test_server_error_does_not_surface_statement_details():
    client = FinanceAPIClient()
    client._cookies = [SimpleNamespace(name="finance_csrf", value="test-csrf")]
    client._opener = Mock()
    client._opener.open.side_effect = HTTPError(
        client.base_url, 422, "bad statement", {}, io.BytesIO(b'{"detail":"private transaction"}')
    )
    with pytest.raises(APIError, match=r"HTTP 422") as error:
        upload_statement(client, str(uuid4()), "synthetic.pdf", b"synthetic")
    assert "private transaction" not in str(error.value)
