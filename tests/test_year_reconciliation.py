from datetime import date
from decimal import Decimal
from uuid import uuid4

from analytics.read_only import AnalyticsWindow, ReadOnlyAnalytics
from contracts.platform import AuthenticatedUser
from tests.test_read_only_analytics import SyntheticFinanceRepository, txn


def test_year_reconciles_posted_signed_flows_by_month_and_currency():
    rows = []
    evidence = {}
    for month in range(1, 13):
        key = f"2025-{month:02d}"
        monthly = [txn(f"{key}-01", "1000.25", "Payroll"),
                   txn(f"{key}-03", -10 * month, "Grocer")]
        rows.extend(monthly)
        evidence[key] = {str(row.id) for row in monthly}

    # Signed flow is not transfer-adjusted or net-of-refund spending.
    january = [txn("2025-01-04", "3.50", "Refund"),
               txn("2025-01-05", "-40", "Transfer out", "Transfer"),
               txn("2025-01-05", "40", "Transfer in", "Transfer")]
    eur = txn("2025-06-04", "-7.20", currency="EUR")
    rows.extend([*january, eur, txn("2025-06-05", "-500", pending=True),
                 txn("2025-06-06", "-900", currency=None), txn("2026-01-01", "-800")])
    evidence["2025-01"].update(str(row.id) for row in january)

    service = ReadOnlyAnalytics(SyntheticFinanceRepository(rows))
    user = AuthenticatedUser(uuid4(), uuid4())
    window = AnalyticsWindow(date(2025, 1, 1), date(2025, 12, 31))
    flows = service.cash_flow(user, window)
    usd = [row for row in flows if row["currency"] == "USD"]
    assert [row["month"] for row in usd] == list(evidence)
    for month, row in enumerate(usd, 1):
        inflow = Decimal("1043.75" if month == 1 else "1000.25")
        outflow = 10 * month + (40 if month == 1 else 0)
        assert (row["income"], row["expenses"], row["net"]) == (inflow, outflow, inflow - outflow)
        assert set(row["transaction_ids"]) == evidence[row["month"]]
    assert sum(row["net"] for row in usd) == Decimal("11226.50")
    assert [(r["month"], r["net"], r["transaction_ids"]) for r in flows if r["currency"] == "EUR"] == [
        ("2025-06", Decimal("-7.20"), [str(eur.id)])]
    assert {r["currency"] for r in flows} == {"USD", "EUR"}


def test_missing_month_is_not_fabricated_or_used_as_forecast_history():
    rows = [txn(f"2025-{month:02d}-10", "-10") for month in range(1, 13) if month != 11]
    service = ReadOnlyAnalytics(SyntheticFinanceRepository(rows))
    user = AuthenticatedUser(uuid4(), uuid4())
    window = AnalyticsWindow(date(2025, 1, 1), date(2026, 1, 1))
    assert len(service.cash_flow(user, window)) == 11
    assert "2025-11" not in {row["month"] for row in service.cash_flow(user, window)}
    assert service.cash_flow_baseline(user, window)[0]["status"] == "insufficient_history"
