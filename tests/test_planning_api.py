from decimal import Decimal
from unittest.mock import Mock
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.conversations import create_conversations_router
from contracts.platform import AuthenticatedUser
from tests.test_read_only_analytics import SyntheticFinanceRepository, txn


def test_planning_routes_require_csrf_and_calculate_scoped_scenarios():
    match = txn("2026-05-06", "-40.125", category="Dining")
    repo = SyntheticFinanceRepository([
        match, txn("2026-05-06", "-50", category="Dining", currency="EUR"),
        txn("2026-05-06", "-50", category="Dining", pending=True),
        txn("2026-04-06", "-50", category="Dining"),
    ])
    store = Mock()
    owner = AuthenticatedUser(uuid4(), uuid4())
    app = FastAPI()
    app.state.auth_service = Mock()
    app.state.auth_service.authenticate.return_value = owner
    app.state.auth_service.csrf_valid_for_session.return_value = True
    app.include_router(create_conversations_router(store, repo))
    with TestClient(app) as client:
        client.cookies.update({"finance_session": "session", "finance_csrf": "token"})
        csrf = {"X-CSRF-Token": "token"}
        base = "/api/analyst"
        preference = {"kind": "goal", "label": "Travel", "currency": "USD", "amount": "1200"}
        scenario = {"category": "Dining", "currency": "USD", "percent": "-20", "start_date": "2026-05-01"}
        identifier = uuid4()
        assert client.post(f"{base}/preferences", json=preference).status_code == 403
        assert client.delete(f"{base}/preferences/{identifier}").status_code == 403
        assert client.post(f"{base}/scenarios", json=scenario).status_code == 403
        store.save_preference.assert_not_called()
        store.save_preference.return_value = {"id": str(identifier)}
        assert client.post(f"{base}/preferences", json=preference, headers=csrf).json() == {"id": str(identifier)}
        store.save_preference.assert_called_once_with(owner, id=None, kind="goal", label="Travel", currency="USD",
                                                      amount=Decimal("1200"), target_date=None,
                                                      preserve_target_date=True)
        assert client.delete(f"{base}/preferences/{identifier}", headers=csrf).json() == {"deleted": True}
        store.delete_preference.assert_called_once_with(owner, identifier)
        response = client.post(f"{base}/scenarios", json=scenario, headers=csrf)
        assert response.status_code == 200, response.text
        data = response.json()
        assert [Decimal(data[key]) for key in ("baseline", "adjusted", "change")] == [
            Decimal("40.125"), Decimal("32.100"), Decimal("-8.025")]
        assert data["transaction_ids"] == [str(match.id)] and data["currency"] == "USD"
        assert repo.scopes == [owner.user_id]
        assert client.post(f"{base}/scenarios", json={**scenario, "adjustment": 1}, headers=csrf).status_code == 422
        assert client.post(f"{base}/scenarios", json={**scenario, "end_date": "2026-01-01"},
                           headers=csrf).status_code == 422
        response = client.post(f"{base}/scenarios", json={**scenario, "percent": None, "adjustment": "-100"},
                               headers=csrf)
        assert response.status_code == 200, response.text
        assert Decimal(response.json()["adjusted"]) == 0
        assert Decimal(response.json()["change"]) == Decimal("-40.125")
