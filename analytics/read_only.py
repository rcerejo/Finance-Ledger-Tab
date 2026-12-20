from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from statistics import median

from contracts.platform import FinanceRepository, TenantScope, TransactionFilter, TransactionView


class AnalyticsLimitError(ValueError):
    pass


@dataclass(frozen=True)
class AnalyticsWindow:
    start_date: date | None = None
    end_date: date | None = None
    include_pending: bool = False


class ReadOnlyAnalytics:
    """Bounded deterministic calculations; no writes and no generated SQL."""

    def __init__(self, repository: FinanceRepository, *, max_transactions: int = 10_000) -> None:
        if max_transactions < 1:
            raise ValueError("max_transactions must be positive")
        self.repository = repository
        self.max_transactions = max_transactions

    def _transactions(self, user: TenantScope, window: AnalyticsWindow) -> tuple[TransactionView, ...]:
        if window.start_date and window.end_date and window.start_date > window.end_date:
            raise ValueError("start_date must not be after end_date")
        rows: list[TransactionView] = []
        seen = set()
        while True:
            limit = min(500, self.max_transactions + 1 - len(rows))
            batch = self.repository.list_transactions(user, TransactionFilter(
                start_date=window.start_date,
                end_date=window.end_date,
                include_pending=window.include_pending,
                limit=limit,
                offset=len(rows),
            ))
            rows.extend(batch)
            if len(rows) > self.max_transactions:
                raise AnalyticsLimitError("Analytics window is too large; add a date range.")
            seen.update(row.id for row in batch)
            if len(seen) != len(rows):
                raise AnalyticsLimitError("Transaction history changed during pagination; retry.")
            if len(batch) < limit:
                break
        return tuple(sorted(rows, key=lambda row: (row.transaction_date or date.min, str(row.id))))

    @staticmethod
    def _month(day: date | None) -> str | None:
        return day.isoformat()[:7] if day else None

    @staticmethod
    def _currency(row: TransactionView) -> str | None:
        return (row.currency or "").strip().upper() or None

    def spending(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        groups: dict[tuple[str, str, str, str], dict] = {}
        for row in self._transactions(user, window):
            month = self._month(row.transaction_date)
            currency = self._currency(row)
            if not month or not currency or row.amount >= 0:
                continue
            merchant = row.merchant_name or row.description
            key = (month, currency, merchant, row.category or "Uncategorized")
            item = groups.setdefault(key, {"month": month, "currency": currency, "merchant": merchant,
                "category": row.category or "Uncategorized", "spending": Decimal("0"),
                "transaction_ids": []})
            item["spending"] += abs(row.amount)
            item["transaction_ids"].append(str(row.id))
        return [groups[k] for k in sorted(groups)]

    def trends(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        return self._trends(self._transactions(user, window))

    def _trends(self, rows: tuple[TransactionView, ...]) -> list[dict]:
        months: dict[tuple[str, str], dict] = {}
        for row in rows:
            month = self._month(row.transaction_date)
            currency = self._currency(row)
            if not month or not currency:
                continue
            item = months.setdefault((month, currency), {"month": month, "currency": currency, "income": Decimal("0"),
                "expenses": Decimal("0"), "net": Decimal("0"), "transaction_ids": []})
            if row.amount > 0:
                item["income"] += row.amount
            elif row.amount < 0:
                item["expenses"] += abs(row.amount)
            item["net"] += row.amount
            item["transaction_ids"].append(str(row.id))
        return [months[key] for key in sorted(months)]

    def recurring_candidates(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        groups: dict[tuple[str, str, str], list[TransactionView]] = defaultdict(list)
        for row in self._transactions(user, window):
            merchant = (row.merchant_name or "").strip().casefold()
            currency = self._currency(row)
            if merchant and currency and row.transaction_date and not row.pending and row.amount != 0:
                groups[(currency, merchant, "expense" if row.amount < 0 else "income")].append(row)

        result = []
        for (currency, merchant_key, direction), rows in groups.items():
            rows.sort(key=lambda row: row.transaction_date)
            if len(rows) < 3:
                continue
            amounts = [abs(row.amount) for row in rows]
            typical = median(amounts)
            if typical == 0 or (max(amounts) - min(amounts)) / typical > Decimal("0.05"):
                continue
            intervals = [(right.transaction_date - left.transaction_date).days
                         for left, right in zip(rows, rows[1:])]
            cadence = int(median(intervals))
            if not (5 <= cadence <= 9 or 25 <= cadence <= 35 or
                    85 <= cadence <= 95 or 350 <= cadence <= 380):
                continue
            result.append({"merchant": rows[-1].merchant_name or merchant_key,
                "currency": currency, "direction": direction, "cadence_days": cadence,
                "typical_amount": typical, "occurrences": len(rows),
                "transaction_ids": [str(row.id) for row in rows]})
        return sorted(result, key=lambda item: (item["currency"], item["merchant"].casefold(), item["direction"]))

    def unusual_spending(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        by_currency = defaultdict(list)
        for row in self._transactions(user, window):
            if currency := self._currency(row):
                by_currency[currency].append(row)
        return [item for currency, rows in sorted(by_currency.items())
                for item in self._unusual_spending(currency, rows)]

    def _unusual_spending(self, currency: str, transactions: list[TransactionView]) -> list[dict]:
        by_month_category: dict[tuple[str, str], list[TransactionView]] = defaultdict(list)
        for row in transactions:
            month = self._month(row.transaction_date)
            if month and row.amount < 0:
                by_month_category[(month, row.category or "Uncategorized")].append(row)
        months = sorted({month for month, _ in by_month_category})
        if len(months) < 2:
            return []
        current = months[-1]
        previous = months[:-1][-3:]
        categories = sorted({category for _, category in by_month_category})
        anomalies = []
        for category in categories:
            baseline_values = [sum((abs(row.amount) for row in by_month_category.get((month, category), [])), Decimal("0"))
                               for month in previous]
            baseline = sum(baseline_values, Decimal("0")) / Decimal(len(baseline_values)) if baseline_values else Decimal("0")
            current_rows = by_month_category.get((current, category), [])
            amount = sum((abs(row.amount) for row in current_rows), Decimal("0"))
            if baseline > 0 and amount > baseline * Decimal("1.5") and amount - baseline >= Decimal("50"):
                anomalies.append({"month": current, "currency": currency, "category": category,
                    "spending": amount, "baseline_monthly_average": baseline,
                    "change_amount": amount - baseline,
                    "change_ratio": amount / baseline - Decimal("1"),
                    "threshold": "over 150% of prior-month average and at least 50 currency units higher",
                    "transaction_ids": [str(row.id) for row in current_rows],
                    "baseline_transaction_ids": [str(row.id) for month in previous
                                                 for row in by_month_category.get((month, category), [])]})
        return anomalies

    def cash_flow(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        return self.trends(user, window)

    def largest_purchases(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow(),
                          *, limit: int = 10) -> list[dict]:
        if not 1 <= limit <= 50:
            raise ValueError("limit must be between 1 and 50")
        groups = defaultdict(list)
        for row in self._transactions(user, window):
            if (currency := self._currency(row)) and row.transaction_date and row.amount < 0:
                groups[currency].append(row)
        return [{"currency": currency, "date": row.transaction_date, "spending": abs(row.amount),
                 "merchant": row.merchant_name or row.description, "category": row.category or "Uncategorized",
                 "pending": row.pending, "transaction_ids": [str(row.id)]}
                for currency, rows in sorted(groups.items())
                for row in sorted(rows, key=lambda row: (row.amount, row.transaction_date, str(row.id)))[:limit]]

    def spending_drivers(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        rows = self._transactions(user, window)
        dated = [row.transaction_date for row in rows if row.transaction_date and self._currency(row)]
        if not dated:
            return []
        current = (window.end_date or max(dated)).replace(day=1)
        prior = (current - timedelta(days=1)).replace(day=1) if current > date.min else None
        if prior is None:
            return []
        previous_month, current_month = self._month(prior), self._month(current)
        covered = defaultdict(set)
        evidence = defaultdict(list)
        for row in rows:
            currency, month = self._currency(row), self._month(row.transaction_date)
            if currency and month in (previous_month, current_month):
                covered[currency].add(month)
                if row.amount < 0:
                    for dimension, label in (("category", row.category or "Uncategorized"),
                                             ("merchant", row.merchant_name or row.description)):
                        evidence[currency, dimension, label, month].append(row)
        result = []
        for currency, dimension, label in sorted({key[:3] for key in evidence}):
            if len(covered[currency]) != 2:
                continue
            current_rows = evidence.get((currency, dimension, label, current_month), [])
            prior_rows = evidence.get((currency, dimension, label, previous_month), [])
            spending = sum((-row.amount for row in current_rows), Decimal(0))
            prior_spending = sum((-row.amount for row in prior_rows), Decimal(0))
            if spending != prior_spending:
                result.append({"currency": currency, "dimension": dimension, "label": label,
                               "month": current_month, "prior_month": previous_month,
                               "spending": spending, "prior_spending": prior_spending,
                               "change_amount": spending - prior_spending,
                               "transaction_ids": [str(row.id) for row in current_rows],
                               "baseline_transaction_ids": [str(row.id) for row in prior_rows]})
        return sorted(result, key=lambda item: (item["currency"], item["dimension"],
                                                -abs(item["change_amount"]), item["label"]))

    def cash_flow_baseline(self, user: TenantScope, window: AnalyticsWindow = AnalyticsWindow()) -> list[dict]:
        posted = AnalyticsWindow(window.start_date, window.end_date)
        months = self._trends(self._transactions(user, posted))
        if not months:
            return []
        anchor = (window.end_date or date.fromisoformat(months[-1]["month"] + "-01")).replace(day=1)
        forecast_month = (anchor.replace(day=28) + timedelta(days=4)).replace(day=1) if anchor.year < 9999 or anchor.month < 12 else None
        by_currency = defaultdict(dict)
        for item in months:
            by_currency[item["currency"]][item["month"]] = item
        result = []
        for currency, observed in sorted(by_currency.items()):
            history = []
            month = anchor
            while len(history) < 3 and month > date.min:
                month = (month - timedelta(days=1)).replace(day=1)
                item = observed.get(self._month(month))
                if item is None or (posted.start_date and month < posted.start_date):
                    break
                history.append(item)
            history.reverse()
            ready = len(history) >= 2 and forecast_month is not None
            result.append({"currency": currency, "forecast_month": self._month(forecast_month),
                           "status": "estimate" if ready else "insufficient_history",
                           "method": "Median net of 2-3 consecutive observed posted months before the as-of month; not a guarantee.",
                           "estimated_net": median([item["net"] for item in history]) if ready else None,
                           "history": history,
                           "transaction_ids": [ref for item in history for ref in item["transaction_ids"]]})
        return result

    def balances(self, user: TenantScope) -> list[dict]:
        return [{"account_id": str(account.id), "connection_id": str(account.connection_id),
                 "name": account.display_name, "currency": account.currency,
                 "current_balance": account.current_balance,
                 "available_balance": account.available_balance,
                 "balance_as_of": account.balance_as_of}
                for account in self.repository.list_accounts(user)]
