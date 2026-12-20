from datetime import date
from decimal import Decimal
from uuid import uuid4

from analytics.analyst import ask
from analytics.comparison import compare, comparison_windows
from analytics.read_only import AnalyticsWindow, ReadOnlyAnalytics
from contracts.platform import AuthenticatedUser
from tests.test_read_only_analytics import SyntheticFinanceRepository, txn


def test_spending_investigation_reconciles_drivers_and_evidence():
    scope = AuthenticatedUser(uuid4(), uuid4())
    rows = [
        txn("2026-04-12", "-20.00", "Cafe", "Dining"),
        txn("2026-05-03", "-25.00", "Cafe", "Dining"),
        txn("2026-05-04", "-35.00", "Cafe", "Dining"),
        txn("2026-05-06", "100.00", "Credit"),
    ]
    pending = txn("2026-05-04", "-999.00", pending=True)
    eur = txn("2026-05-06", "-50.00", currency="EUR")
    repo = SyntheticFinanceRepository([*rows, pending, eur])
    service = ReadOnlyAnalytics(repo)
    today = date(2026, 6, 10)
    periods = comparison_windows(AnalyticsWindow(), "Why did spending increase last month?", today)
    results = {row["currency"]: row for row in compare(service, scope, *periods)}
    usd = results["USD"]
    assert usd["volume_effect"] == Decimal("20")
    assert usd["purchase_size_effect"] == Decimal("20")
    assert usd["volume_effect"] + usd["purchase_size_effect"] == usd["change_amount"]
    assert results["EUR"]["status"] == "insufficient_history"

    reply = ask(service, scope, "Why did my spending increase last month?", AnalyticsWindow(), today=today)
    assert "rose by 40.00" in reply["answer"]
    assert "Cafe (+40.00)" in reply["answer"]
    assert set(reply["transaction_ids"]) == {str(row.id) for row in rows}
    assert set(repo.scopes) == {scope.user_id}
    cash = ask(service, scope, "How has my cash flow changed?", AnalyticsWindow(), today=today)
    assert "from -20.00 to 40.00 (+60.00)" in cash["answer"]


def test_savings_uses_requested_category_and_percentage():
    dining = txn("2026-05-01", "-200.00", category="Dining")
    groceries = txn("2026-05-04", "-60.00", category="Groceries")
    scope = AuthenticatedUser(uuid4(), uuid4())
    service = ReadOnlyAnalytics(SyntheticFinanceRepository([dining, groceries]))
    result = ask(service, scope, "What if I cut groceries by 25%?", AnalyticsWindow())
    assert "illustrative savings: 15.00" in result["answer"]
    assert result["transaction_ids"] == [str(groceries.id)]
    invalid = ask(service, scope, "What if I cut dining by -10%?", AnalyticsWindow())
    assert not invalid["transaction_ids"]


def test_window_matrix_does_not_compare_partial_month_with_full_month():
    current, prior = comparison_windows(AnalyticsWindow(), "this month vs last month", date(2026, 3, 16))
    assert (current.start_date, current.end_date) == (date(2026, 3, 1), date(2026, 3, 16))
    assert (prior.start_date, prior.end_date) == (date(2026, 2, 1), date(2026, 2, 16))
    _, prior = comparison_windows(AnalyticsWindow(date(2026, 3, 2), date(2026, 3, 8)), "", date(2026, 3, 16))
    assert (prior.start_date, prior.end_date) == (date(2026, 2, 23), date(2026, 3, 1))
