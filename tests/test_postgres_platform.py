"""HTTP and repository integration against a migrated, disposable PostgreSQL DB."""
import os
from pathlib import Path
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from api.application import create_app
from contracts.platform import PlaidEnvironment, TenantScope
from db.repositories import PostgresRepositories
from integration.plaid_local import PlaidAPIError, PlaidConfig
from ingestion.tenant_importer import TenantStatementImporter
from security.auth import RateLimitHook
from tests.test_plaid_service import Vault


@pytest.mark.skipif(not os.getenv("FINANCE_TEST_POSTGRES_URL"), reason="disposable PostgreSQL required")
def test_two_users_sync_and_read_via_real_postgres():
    repo = PostgresRepositories(os.environ["FINANCE_TEST_POSTGRES_URL"])
    nonce = uuid4().hex
    disabled = set()

    def provider(config, path, payload):
        assert config.environment == "sandbox"
        if path == "/item/public_token/exchange":
            key = payload["public_token"]
            return {"item_id": key, "access_token": key}
        if path == "/link/token/create":
            return {"link_token": "sandbox-fake"}
        key = payload["access_token"]
        if path == "/accounts/balance/get":
            return {"accounts": [{"account_id": key, "name": "Synthetic checking",
                                  "balances": {"iso_currency_code": "USD", "current": 250}}]}
        assert path == "/transactions/sync"
        if key in disabled:
            raise PlaidAPIError("INSTITUTION_DOWN")
        return {"added": [{"transaction_id": key, "account_id": key, "date": "2026-05-01",
                           "amount": 12 if key.endswith("a") else 48, "name": "Synthetic market",
                           "iso_currency_code": "USD", "pending": False}],
                "modified": [], "removed": [], "has_more": False, "next_cursor": key + "-cursor"}

    app = create_app(auth_repository=repo, finance_repository=repo, token_vault=Vault(),
                     plaid_config=PlaidConfig("fake", "fake", "sandbox", Path("unused")),
                     rate_limiter=RateLimitHook(lambda *_: True), plaid_api_call=provider,
                     secure_cookies=False, statement_importer=TenantStatementImporter(repo.sessions),
                     marts_repository=repo if os.getenv("FINANCE_TEST_DBT_POSTGRES_URL") else None)
    try:
        users = []
        for suffix in "ab":
            client = TestClient(app)
            key = nonce + suffix
            password = "synthetic-test-password"
            credentials = {"email": key + "@example.test", "password": password}
            response = client.post("/auth/register", json=credentials)
            assert response.status_code == 201, response.text
            owner = UUID(response.json()["user_id"])
            assert client.post("/auth/login", json=credentials).status_code == 200
            csrf = {"X-CSRF-Token": client.cookies["finance_csrf"]}
            assert client.post("/api/connections/link-token", headers=csrf).status_code == 200
            linked = client.post("/api/connections/exchange", headers=csrf, json={"public_token": key})
            assert linked.status_code == 201, linked.text
            cid = linked.json()["connection"]["connection_id"]
            assert client.post(f"/api/connections/{cid}/accounts/refresh", headers=csrf).status_code == 200
            for _ in range(2):
                result = client.post(f"/api/connections/{cid}/sync", headers=csrf)
                assert result.status_code == 200, result.text
            account_id = client.get("/api/accounts").json()["accounts"][0]["id"]
            users.append((client, csrf, cid, owner, key, account_id))

        for index, (client, csrf, cid, owner, key, _) in enumerate(users):
            other = users[1 - index][2]
            assert client.post(f"/api/connections/{other}/sync", headers=csrf).status_code == 404
            assert client.get("/api/connections").json()["connections"][0]["id"] == cid
            accounts = client.get("/api/accounts").json()["accounts"]
            assert len(accounts) == 1 and accounts[0]["connection_id"] == cid
            before = client.get("/api/transactions", params={"user_id": str(users[1-index][3])}).json()["transactions"]
            assert len(before) == 1 and before[0]["source_references"] == [key]
            transaction_id = before[0]["id"]
            assert client.get(f"/api/transactions/{transaction_id}").json() == {"transaction": before[0]}
            other_client = users[1 - index][0]
            assert other_client.get(f"/api/transactions/{transaction_id}").status_code == 404
            filtered = client.get("/api/transactions", params={
                "q": "SYNTHETIC", "status": "posted", "sort": "amount", "direction": "asc",
            })
            assert filtered.json() == {"transactions": before}
            assert float(before[0]["amount"]) == (-12 if index == 0 else -48)
            spending = client.get("/api/analytics/spending").json()["items"]
            assert len(spending) == 1
            assert Decimal(str(spending[0]["spending"])) == (12 if index == 0 else 48)
            assert spending[0]["transaction_ids"] == [before[0]["id"]]
            resolved, _ = repo.resolve_webhook_connection(PlaidEnvironment.SANDBOX, key)
            assert resolved == TenantScope(owner)
            cursor = repo.get_sync_cursor(resolved, UUID(cid))
            disabled.add(key)
            result = client.post(f"/api/connections/{cid}/sync", headers=csrf)
            assert result.status_code >= 400
            assert repo.get_sync_cursor(resolved, UUID(cid)) == cursor
            assert client.get("/api/transactions").json()["transactions"] == before
            answer = client.post("/api/analyst/ask", headers=csrf, json={"question": "What did I spend the most on?"})
            assert answer.status_code == 200, answer.text
            assert answer.json()["transaction_ids"] == [before[0]["id"]]
            assert client.post("/api/analyst/ask", headers=csrf, json={
                "question": "Show spending", "user_id": str(users[1-index][3]),
            }).status_code == 422

            created = client.post("/api/accounts/statement", headers=csrf, json={"name": "Synthetic CSV", "currency": "USD"})
            assert created.status_code == 201, created.text
            upload_path = f"/api/accounts/{created.json()['account_id']}/statements"
            upload_headers = {**csrf, "Content-Type": "text/csv"}
            statement = b"date,description,amount\n2026-05-02,Synthetic purchase,-4.25\n"
            assert client.post(upload_path, headers=upload_headers, content=statement).json()["statement"]["status"] == "imported"
            assert client.post(upload_path, headers=upload_headers, content=statement).json()["statement"]["status"] == "duplicate"
            assert client.post(f"/api/accounts/{users[1-index][5]}/statements",
                               headers=upload_headers, content=statement).status_code == 404
            expected = Decimal("16.25" if index == 0 else "52.25")
            rows = client.get("/api/analytics/trends").json()["months"]
            assert sum(Decimal(row["expenses"]) for row in rows) == expected
            if os.getenv("FINANCE_TEST_DBT_POSTGRES_URL"):
                mart = client.get("/api/analytics/mart")
                assert mart.status_code == 200, mart.text
                assert sum(Decimal(row["outflow"]) for row in mart.json()["rows"]) == expected
        for client, csrf, *_ in users:
            assert client.post("/auth/logout", headers=csrf).status_code == 200
            assert client.get("/api/transactions").status_code == 401
    finally:
        repo.engine.dispose()
