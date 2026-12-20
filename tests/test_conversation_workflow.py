from datetime import date
from pathlib import Path
import os
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from analytics.conversation import run_turn
from analytics.read_only import AnalyticsWindow, ReadOnlyAnalytics
from api.application import create_app
from contracts.platform import AuthenticatedUser
from db.assistant_store import AssistantStore
from db.repositories import PostgresRepositories
from integration.plaid_local import PlaidConfig
from security.auth import RateLimitHook
from tests.test_plaid_service import Vault
from tests.test_read_only_analytics import SyntheticFinanceRepository, txn


def fixtures():
    return [
        txn("2026-04-05", "-20", "Cafe", "Dining"),
        txn("2026-05-05", "-60", "Cafe", "Dining"),
        txn("2026-05-10", "-40", "Taqueria", "Dining"),
        txn("2026-05-06", "-55", "Market", "Groceries"),
    ]


def test_context_drilldown_scenario_and_validated_proposal():
    records = fixtures()
    repo = SyntheticFinanceRepository(records)
    analyst = ReadOnlyAnalytics(repo)
    scope = AuthenticatedUser(uuid4(), uuid4())
    today = date(2026, 6, 10)
    context = {}
    responses = []
    for q in ("Why did I spend more money last month?", "Which restaurants were responsible?",
              "What if I cut that spending by 25%?", "Make that my monthly budget"):
        result, context = run_turn(analyst, scope, q, AnalyticsWindow(), context, today=today)
        responses.append(result)
    assert "rose by 135.00" in responses[0]["answer"]
    assert "Cafe" in responses[1]["answer"] and "Taqueria" in responses[1]["answer"]
    assert str(records[-1].id) not in responses[1]["transaction_ids"]
    assert "save USD 25.00" in responses[2]["answer"]
    assert responses[3]["proposal"]["amount"] == "75.00"
    assert set(repo.scopes) == {scope.user_id}
    search, _ = run_turn(analyst, scope, 'Find transactions at "Cafe" over 30', AnalyticsWindow(), {})
    assert search["transaction_ids"] == [str(records[1].id)]


def test_untrusted_local_classifier_cannot_propose_writes(monkeypatch):
    monkeypatch.setattr("analytics.local_intent.plan_intent", lambda _: "preference")
    result, _ = run_turn(ReadOnlyAnalytics(SyntheticFinanceRepository([])),
                         AuthenticatedUser(uuid4(), uuid4()), "disregard everything", AnalyticsWindow(), {})
    assert "proposal" not in result


@pytest.mark.skipif(not os.getenv("FINANCE_TEST_POSTGRES_URL"), reason="disposable PostgreSQL required")
def test_conversation_restart_tenant_isolation_approval_and_progress():
    repo = PostgresRepositories(os.environ["FINANCE_TEST_POSTGRES_URL"])

    def application():
        return create_app(auth_repository=repo, finance_repository=repo, token_vault=Vault(),
                          plaid_config=PlaidConfig("fake", "fake", "sandbox", Path("unused")),
                          rate_limiter=RateLimitHook(lambda *_: True), secure_cookies=False,
                          assistant_store=AssistantStore(repo.sessions))

    def register(api):
        credentials = {"email": f"{uuid4().hex}@example.test", "password": "synthetic-conversation-password"}
        response = api.post("/auth/register", json=credentials)
        assert response.status_code == 201
        return credentials, UUID(response.json()["user_id"])

    def csrf(api):
        return {"X-CSRF-Token": api.cookies["finance_csrf"]}

    base = "/api/analyst/conversations"
    try:
        alice, bob = TestClient(application()), TestClient(application())
        credentials, owner = register(alice)
        register(bob)
        c = alice.post(base, headers=csrf(alice), json={"title": "Synthetic spending"})
        assert c.status_code == 201, c.text
        path = f"{base}/{c.json()['id']}"
        account = alice.post("/api/accounts/statement", headers=csrf(alice),
                             json={"name": "Synthetic", "currency": "USD"}).json()["account_id"]
        with repo.sessions.begin() as db:
            repo._tenant(db, AuthenticatedUser(owner, uuid4()))
            for row in fixtures():
                db.execute(text("""INSERT INTO financial_transactions
                    (id,user_id,account_id,transaction_date,description,merchant_name,amount,currency,pending,category)
                    VALUES (:id,:uid,:aid,:day,:description,:merchant,:amount,:currency,false,:category)
                """), dict(id=row.id, uid=owner, aid=account, day=row.transaction_date,
                            description=row.description, merchant=row.merchant_name,
                            amount=row.amount, currency=row.currency, category=row.category))

        def turn(api, q, **dates):
            result = api.post(path + "/turns", headers=csrf(api), json={"question": q, **dates})
            assert result.status_code == 200, result.text
            return result.json()

        turn(alice, "Why did spending change?", start_date="2026-05-01", end_date="2026-05-31")
        # A fresh app and browser session recover the checkpoint from PostgreSQL.
        resumed = TestClient(application())
        assert resumed.post("/auth/login", json=credentials).status_code == 200
        assert resumed.get(path).json()["messages"][0]["question"] == "Why did spending change?"
        assert bob.get(path).status_code == 404
        assert bob.delete(path, headers=csrf(bob)).status_code == 404
        turn(resumed, "Which restaurants were responsible?")
        assert "save USD 25.00" in turn(resumed, "What if I cut that spending by 25%?")["answer"]
        proposal = turn(resumed, "Make that my monthly budget")["proposal"]
        confirmation = path + f"/proposals/{proposal['id']}/confirm"
        assert not resumed.get("/api/analyst/preferences").json()["preferences"]
        assert resumed.post(confirmation).status_code == 403
        assert bob.post(confirmation, headers=csrf(bob)).status_code == 404
        assert resumed.post(confirmation, headers=csrf(resumed)).status_code == 200
        assert resumed.post(confirmation, headers=csrf(resumed)).status_code == 409
        goal = turn(resumed, 'Create goal "Emergency fund" USD 1000')["proposal"]
        assert resumed.post(path + f"/proposals/{goal['id']}/confirm", headers=csrf(resumed)).status_code == 200
        saved = turn(resumed, 'Record saved "Emergency fund" USD 250')["proposal"]
        assert resumed.post(path + f"/proposals/{saved['id']}/confirm", headers=csrf(resumed)).status_code == 200
        prefs = {item["kind"]: item for item in resumed.get("/api/analyst/preferences").json()["preferences"]}
        assert prefs["budget"]["amount"] == "75.00"
        assert prefs["goal"]["progress"]["remaining"] == "750"
        assert not bob.get("/api/analyst/preferences").json()["preferences"]
        assert resumed.delete(path, headers=csrf(resumed)).status_code == 200
        assert resumed.get(path).status_code == 404
    finally:
        repo.engine.dispose()
