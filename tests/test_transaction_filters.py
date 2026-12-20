from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.transactions import create_transactions_router
from auth.service import AuthService
from contracts.platform import AuthenticatedUser
from db.models import Transaction, TransactionSource
from db.repositories import PostgresRepositories
from security.auth import authenticated_user


@pytest.fixture
def ledger(tmp_path):
    repo = PostgresRepositories(f"sqlite:///{tmp_path / 'ledger.sqlite'}", create_schema=True)
    owner, other = [
        AuthenticatedUser(repo.create_user(f"{name}@example.test", "fake").id, uuid4())
        for name in ("owner", "other")
    ]
    account, second, foreign = [
        repo.create_statement_account(user, name, "USD")
        for user, name in ((owner, "Checking"), (owner, "Savings"), (other, "Other"))
    ]
    ids = [UUID(int=index) for index in range(1, 7)]
    with repo.sessions.begin() as session:
        for index, (account_row, day, amount, description, merchant, category, pending, removed) in enumerate((
            (account, 3, "-12.1250", "Pickup 10%_", "Market", "Groceries", False, False),
            (account, 3, "-12.1250", "Coffee", "Cafe", "Dining", True, False),
            (account, None, "0", "Adjustment", None, "Other", False, False),
            (second, 5, "20", "Refund", "Market", "Groceries", False, False),
            (account, 4, "-12.1250", "Removed", "Market", "Groceries", False, True),
            (foreign, 3, "-12.1250", "Pickup 10%_", "Market", "Groceries", False, False),
        )):
            session.add(Transaction(
                id=ids[index], user_id=account_row.user_id, account_id=account_row.id,
                transaction_date=date(2026, 1, day) if day else None, amount=Decimal(amount),
                description=description, merchant_name=merchant, category=category,
                pending=pending, currency="USD", removed_at=datetime.now(timezone.utc) if removed else None,
            ))
        session.flush()
        session.add(TransactionSource(id=uuid4(), user_id=owner.user_id, transaction_id=ids[0],
                                      source_type="statement", source_id="fixture:1"))
    app = FastAPI()
    app.state.auth_service = AuthService(repo)
    app.include_router(create_transactions_router(lambda: repo))
    app.dependency_overrides[authenticated_user] = lambda: owner
    with TestClient(app) as client:
        yield client, tuple(map(str, ids)), str(account.id), str(foreign.id)
    repo.engine.dispose()


def _ids(client, **params):
    response = client.get("/api/transactions", params=params)
    assert response.status_code == 200, response.text
    return [row["id"] for row in response.json()["transactions"]]


def test_filters_combine_and_search_matches_literals(ledger):
    client, ids, account, foreign = ledger
    assert _ids(client, account_id=account, q="  10%_  ", merchant="MARK",
                category="Groceries", start_date="2026-01-03", end_date="2026-01-03",
                min_amount="-12.1250", max_amount="-12.1250", status="posted") == [ids[0]]
    assert _ids(client, q="groceries", sort="date") == [ids[3], ids[0]]
    assert _ids(client, q="_") == [ids[0]]
    assert _ids(client, account_id=foreign) == []
    assert _ids(client, min_amount="0", max_amount="0") == [ids[2]]


def test_status_sort_and_pages_are_stable(ledger):
    client, ids, _, _ = ledger
    assert _ids(client) == [ids[3], ids[0], ids[1], ids[2]]
    assert _ids(client, include_pending="false") == [ids[3], ids[0], ids[2]]
    assert _ids(client, status="pending", include_pending="false") == [ids[1]]
    assert _ids(client, sort="amount", direction="asc", limit=1) == [ids[0]]
    assert _ids(client, sort="amount", direction="asc", limit=1, offset=1) == [ids[1]]
    assert _ids(client, sort="merchant", direction="asc") == [ids[1], ids[0], ids[3], ids[2]]


def test_owned_detail_matches_list_and_invisible_rows_are_not_found(ledger):
    client, ids, _, _ = ledger
    item = client.get(f"/api/transactions/{ids[0]}")
    assert item.status_code == 200
    row = client.get("/api/transactions", params={"q": "10%_"}).json()["transactions"][0]
    assert item.json() == {"transaction": row}
    assert row["source_references"] == ["fixture:1"]
    for hidden in (ids[4], ids[5], str(uuid4())):
        response = client.get(f"/api/transactions/{hidden}")
        assert response.status_code == 404
        assert response.json() == {"detail": "Transaction not found"}
    assert client.get("/api/transactions/invalid").status_code == 422
    client.app.dependency_overrides.clear()
    assert client.get(f"/api/transactions/{ids[0]}").status_code == 401


@pytest.mark.parametrize("params", [
    {"q": "x" * 257}, {"merchant": "x" * 257}, {"category": "x" * 129},
    {"q": "\x00"}, {"min_amount": "NaN"},
    {"min_amount": "Infinity"}, {"max_amount": "1e100"}, {"max_amount": "1.23456"},
    {"min_amount": "2", "max_amount": "1"},
    {"start_date": "2026-02-01", "end_date": "2026-01-01"}, {"account_id": "invalid"},
    {"status": "removed"}, {"sort": "id"}, {"direction": "sideways"},
    {"limit": 0}, {"limit": 501}, {"offset": -1}, {"offset": 1000001},
])
def test_invalid_filters_return_422(ledger, params):
    client, *_ = ledger
    assert client.get("/api/transactions", params=params).status_code == 422
