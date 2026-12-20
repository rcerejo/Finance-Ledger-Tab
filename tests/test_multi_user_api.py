from pathlib import Path

from fastapi.testclient import TestClient

from api.application import create_app
from contracts.platform import PlaidEnvironment
from integration.plaid_local import PlaidConfig
from security.auth import RateLimitHook
from tests.test_auth import MemoryAuthRepository


class FinanceFixture:
    def __init__(self):
        self.users = []

    def list_transactions(self, user, filters):
        self.users.append(user.user_id)
        return ()

    def list_connections(self, user):
        self.users.append(user.user_id)
        return ()

    def list_accounts(self, user):
        self.users.append(user.user_id)
        return ()


class UnusedVault:
    def put(self, *_args):
        raise AssertionError("Token storage is not needed by this test")


def build_client():
    finance = FinanceFixture()
    app = create_app(
        auth_repository=MemoryAuthRepository(),
        finance_repository=finance,
        token_vault=UnusedVault(),
        plaid_config=PlaidConfig("sandbox-client", "sandbox-secret", "sandbox", Path("unused")),
        rate_limiter=RateLimitHook(lambda _action, _ip: True),
        plaid_api_call=lambda _config, path, _payload: {"link_token": "synthetic-link"}
        if path == "/link/token/create" else {},
        secure_cookies=False,
    )
    return TestClient(app), finance


def test_transaction_api_uses_authenticated_scope_and_stable_envelope():
    client, finance = build_client()
    signup = client.post("/auth/register", json={"email": "a@example.test", "password": "valid-password-123"})
    assert signup.status_code == 201
    response = client.get("/api/transactions", params={"limit": 12, "include_pending": "false"})
    assert response.status_code == 200
    assert response.json() == {"transactions": []}
    assert [str(user_id) for user_id in finance.users] == [signup.json()["user_id"]]


def test_mutating_finance_route_requires_csrf_and_link_token_stays_server_side():
    client, _finance = build_client()
    assert client.post("/auth/register", json={"email": "b@example.test", "password": "valid-password-123"}).status_code == 201
    assert client.post("/api/connections/link-token", json={}).status_code == 403
    csrf = client.cookies["finance_csrf"]
    response = client.post("/api/connections/link-token", json={}, headers={"X-CSRF-Token": csrf})
    assert response.status_code == 200
    assert response.json() == {"link_token": "synthetic-link"}


def test_invalid_date_range_is_rejected_before_repository_query():
    client, finance = build_client()
    client.post("/auth/register", json={"email": "c@example.test", "password": "valid-password-123"})
    response = client.get("/api/transactions", params={"start_date": "2026-02-01", "end_date": "2026-01-01"})
    assert response.status_code == 422
    assert finance.users == []
