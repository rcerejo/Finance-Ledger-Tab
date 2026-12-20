from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from analytics.read_only import AnalyticsLimitError, AnalyticsWindow, ReadOnlyAnalytics
from api.analytics import create_analytics_router
from api.auth_routes import create_auth_router
from auth.service import AuthService
from contracts.platform import AccountRecord, AuthenticatedUser, TransactionFilter, TransactionView
from security.auth import RateLimitHook
from tests.test_auth import MemoryAuthRepository


class SyntheticFinanceRepository:
    def __init__(self, rows, accounts=()):
        self.rows = list(rows)
        self.accounts = list(accounts)
        self.scopes = []
        self.pages = []

    def list_transactions(self, user, filters: TransactionFilter):
        self.scopes.append(user.user_id)
        self.pages.append((filters.offset, filters.limit))
        rows = [row for row in self.rows
                if (filters.start_date is None or row.transaction_date >= filters.start_date)
                and (filters.end_date is None or row.transaction_date <= filters.end_date)
                and (filters.include_pending or not row.pending)]
        return tuple(rows[filters.offset:filters.offset + filters.limit])

    def list_accounts(self, user):
        self.scopes.append(user.user_id)
        return tuple(self.accounts)


def txn(day, amount, merchant="Market", category="Food", *, pending=False, currency="USD"):
    return TransactionView(uuid4(), uuid4(), date.fromisoformat(day), None, None,
        merchant, merchant, Decimal(str(amount)), currency, pending, category, (f"src-{uuid4()}",))


def test_spending_and_trends_are_deterministic_and_include_evidence():
    user = AuthenticatedUser(uuid4(), uuid4())
    repo = SyntheticFinanceRepository([
        txn("2026-01-02", "-12.50"), txn("2026-01-03", "4.00", "Refund"),
        txn("2026-01-04", "-2.50", pending=True),
    ])
    service = ReadOnlyAnalytics(repo)
    spending = service.spending(user)
    assert len(spending) == 1
    assert spending[0]["spending"] == Decimal("12.50")
    assert len(spending[0]["transaction_ids"]) == 1
    trends = service.trends(user)
    assert trends == [{"month": "2026-01", "currency": "USD", "income": Decimal("4.00"),
        "expenses": Decimal("12.50"), "net": Decimal("-8.50"),
        "transaction_ids": [str(repo.rows[0].id), str(repo.rows[1].id)]}]
    assert set(repo.scopes) == {user.user_id}


def test_recurring_candidates_are_labeled_heuristics_with_transaction_refs():
    user = AuthenticatedUser(uuid4(), uuid4())
    repo = SyntheticFinanceRepository([
        txn("2026-01-01", "-20.00", "Gym"),
        txn("2026-02-01", "-20.50", "Gym"),
        txn("2026-03-04", "-19.75", "Gym"),
    ])
    candidates = ReadOnlyAnalytics(repo).recurring_candidates(user)
    assert len(candidates) == 1
    assert candidates[0]["cadence_days"] == 31
    assert len(candidates[0]["transaction_ids"]) == 3


def test_unusual_spending_has_explicit_threshold_and_current_month_evidence():
    user = AuthenticatedUser(uuid4(), uuid4())
    repo = SyntheticFinanceRepository([
        txn("2026-01-10", "-100"), txn("2026-02-10", "-100"),
        txn("2026-03-10", "-100"), txn("2026-04-10", "-200"),
    ])
    anomaly = ReadOnlyAnalytics(repo).unusual_spending(user)[0]
    assert anomaly["month"] == "2026-04"
    assert anomaly["change_ratio"] == Decimal("1")
    assert "150%" in anomaly["threshold"]
    assert anomaly["transaction_ids"] == [str(repo.rows[-1].id)]


def test_balance_results_are_user_scoped_and_preserve_freshness():
    user = AuthenticatedUser(uuid4(), uuid4())
    account = AccountRecord(uuid4(), user.user_id, uuid4(), "provider", "Checking", "1234",
        "depository", "checking", "USD", Decimal("90.25"), Decimal("80.00"),
        datetime(2026, 4, 1, tzinfo=timezone.utc))
    repo = SyntheticFinanceRepository([], [account])
    result = ReadOnlyAnalytics(repo).balances(user)
    assert result[0]["current_balance"] == Decimal("90.25")
    assert result[0]["balance_as_of"] == account.balance_as_of
    assert repo.scopes == [user.user_id]


@pytest.mark.parametrize("cap", [3, 500, 503])
def test_pagination_accepts_exact_cap_and_rejects_one_extra(cap):
    user = AuthenticatedUser(uuid4(), uuid4())
    repo = SyntheticFinanceRepository([txn("2026-01-01", "-1") for _ in range(cap)])
    service = ReadOnlyAnalytics(repo, max_transactions=cap)
    assert service.trends(user)[0]["expenses"] == cap
    assert all(1 <= limit <= 500 for _, limit in repo.pages)
    repo.rows.append(txn("2026-01-01", "-1"))
    with pytest.raises(AnalyticsLimitError):
        service.trends(user)


def test_currency_groups_and_largest_purchase_limit():
    user = AuthenticatedUser(uuid4(), uuid4())
    rows = [txn("2026-01-05", "-5.01"), txn("2026-01-06", "-4", currency="usd"),
            txn("2026-01-07", "-5000.20", currency="JPY"),
            txn("2026-01-08", "-999999", currency=None),
            txn("2026-01-09", "-900", pending=True)]
    service = ReadOnlyAnalytics(SyntheticFinanceRepository(rows))
    assert [(r["currency"], r["spending"]) for r in service.spending(user)] == [
        ("JPY", Decimal("5000.20")), ("USD", Decimal("9.01"))]
    assert [(r["currency"], r["net"]) for r in service.trends(user)] == [
        ("JPY", Decimal("-5000.20")), ("USD", Decimal("-9.01"))]
    assert [p["transaction_ids"] for p in service.largest_purchases(user, limit=1)] == [
        [str(rows[2].id)], [str(rows[0].id)]]


def test_repeated_transaction_between_pages_is_rejected():
    user = AuthenticatedUser(uuid4(), uuid4())
    rows = [txn("2026-01-01", "-1") for _ in range(500)]
    with pytest.raises(AnalyticsLimitError, match="pagination"):
        ReadOnlyAnalytics(SyntheticFinanceRepository([*rows, rows[-1]])).trends(user)


def test_recurring_and_anomalies_do_not_use_cross_currency_history():
    user = AuthenticatedUser(uuid4(), uuid4())
    rows = [txn("2026-01-01", "-100"), txn("2026-02-01", "-100"),
            txn("2026-03-01", "-101", currency="CAD"), txn("2026-03-02", "-300", currency="EUR")]
    service = ReadOnlyAnalytics(SyntheticFinanceRepository(rows))
    assert service.recurring_candidates(user) == []
    assert service.unusual_spending(user) == []


def test_drivers_and_baseline_provide_evidence_without_filling_missing_months():
    user = AuthenticatedUser(uuid4(), uuid4())
    jan = txn("2026-01-05", "35.19")
    feb = txn("2026-02-05", "-10.49")
    mar = txn("2026-03-05", "-30.01")
    eur_jan = txn("2026-01-05", "-7", currency="EUR")
    eur_mar = txn("2026-03-05", "-30", currency="EUR")
    pending = txn("2026-02-06", "-999", pending=True)
    service = ReadOnlyAnalytics(SyntheticFinanceRepository([jan, feb, mar, eur_jan, eur_mar, pending]))
    drivers = service.spending_drivers(user)
    assert [d["dimension"] for d in drivers] == ["category", "merchant"]
    assert all(d["change_amount"] == Decimal("19.52") for d in drivers)
    assert drivers[0]["transaction_ids"] == [str(mar.id)]
    assert drivers[0]["baseline_transaction_ids"] == [str(feb.id)]
    eur, usd = service.cash_flow_baseline(user)
    assert eur["status"] == "insufficient_history" and eur["estimated_net"] is None
    assert usd["status"] == "estimate" and usd["forecast_month"] == "2026-04"
    assert usd["estimated_net"] == Decimal("12.35")
    assert usd["transaction_ids"] == [str(jan.id), str(feb.id)]
    assert service.cash_flow_baseline(user, AnalyticsWindow(start_date=date(2026, 1, 2)))[1]["estimated_net"] is None


def test_analytics_api_requires_session_and_returns_stable_contract():
    user_rows = [txn("2026-05-01", "-9007199254740993.1200", "Coffee", "Dining")]
    repository = SyntheticFinanceRepository(user_rows)
    app = FastAPI()
    app.state.auth_service = AuthService(MemoryAuthRepository())
    app.state.auth_rate_limit = RateLimitHook(lambda _action, _ip: True)
    app.include_router(create_auth_router(secure_cookies=False))
    app.include_router(create_analytics_router(lambda: repository))
    client = TestClient(app)
    assert client.get("/api/analytics/spending").status_code == 401
    registered = client.post("/auth/register", json={"email": "analytics@example.test", "password": "long-enough-password"})
    assert registered.status_code == 201
    result = client.get("/api/analytics/spending").json()
    assert result["items"][0]["merchant"] == "Coffee"
    assert result["items"][0]["transaction_ids"] == [str(user_rows[0].id)]
    assert result["items"][0]["spending"] == "9007199254740993.1200"
    assert client.get("/api/analytics/largest-purchases?limit=51").status_code == 422
    assert client.get("/api/analytics/largest-purchases").json()["purchases"][0]["currency"] == "USD"
    assert client.get("/api/analytics/spending-drivers").json() == {"drivers": []}
    assert client.get("/api/analytics/cash-flow-baseline").json()["forecasts"][0]["estimated_net"] is None
