"""Deterministic period comparison of posted outflows."""
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from analytics.read_only import AnalyticsWindow


def comparison_windows(window: AnalyticsWindow, question: str, today: date):
    if window.start_date and window.end_date:
        width = (window.end_date - window.start_date).days + 1
        if window.start_date.toordinal() <= width:
            return None
        return (AnalyticsWindow(window.start_date, window.end_date),
                AnalyticsWindow(window.start_date - timedelta(days=width),
                                window.start_date - timedelta(days=1)))
    if window.start_date or window.end_date:
        return None
    current_month = today.replace(day=1)
    last_end = current_month - timedelta(days=1)
    last_start = last_end.replace(day=1)
    if "this month" in question.casefold():
        return (AnalyticsWindow(current_month, today),
                AnalyticsWindow(last_start, min(last_end, last_start + timedelta(days=today.day - 1))))
    prior_end = last_start - timedelta(days=1)
    return AnalyticsWindow(last_start, last_end), AnalyticsWindow(prior_end.replace(day=1), prior_end)


def compare(service, scope, current: AnalyticsWindow, prior: AnalyticsWindow) -> list[dict]:
    """One bounded read gives both periods the same set of input rows."""
    rows = service._transactions(scope, AnalyticsWindow(prior.start_date, current.end_date))
    groups = defaultdict(lambda: [[], []])
    for row in rows:
        currency = service._currency(row)
        if currency and row.transaction_date and not row.pending:
            groups[currency][row.transaction_date >= current.start_date].append(row)
    output = []
    for currency, (before, after) in sorted(groups.items()):
        if not before or not after:
            output.append({"currency": currency, "status": "insufficient_history",
                           "prior_period": _label(prior), "current_period": _label(current)})
            continue
        past = [r for r in before if r.amount < 0]
        recent = [r for r in after if r.amount < 0]
        old, new = _total(past), _total(recent)
        prior_inflow = sum((r.amount for r in before if r.amount > 0), Decimal(0))
        inflow = sum((r.amount for r in after if r.amount > 0), Decimal(0))
        avg_old = old / len(past) if past else Decimal(0)
        avg_new = new / len(recent) if recent else Decimal(0)
        volume = ((len(recent) - len(past)) * avg_old).quantize(Decimal("0.0001")) if past else None
        drivers = {}
        for dimension, label in (
            ("category", lambda r: r.category or "Uncategorized"),
            ("merchant", lambda r: r.merchant_name or "Unknown merchant"),
        ):
            by_label = defaultdict(lambda: [[], []])
            for index, side in enumerate((past, recent)):
                for row in side:
                    by_label[label(row)][index].append(row)
            ranked = []
            for name, (a, b) in by_label.items():
                change = _total(b) - _total(a)
                if change:
                    ranked.append({"label": name, "change": change,
                                   "transaction_ids": [str(r.id) for r in (*a, *b)]})
            drivers[dimension] = sorted(ranked, key=lambda r: (-abs(r["change"]), r["label"]))[:3]
        output.append({
            "currency": currency, "status": "observed", "prior_period": _label(prior),
            "current_period": _label(current), "prior_spending": old, "spending": new,
            "change_amount": new - old, "prior_count": len(past), "count": len(recent),
            "prior_average": avg_old.quantize(Decimal("0.0001")),
            "average": avg_new.quantize(Decimal("0.0001")), "volume_effect": volume,
            "purchase_size_effect": new - old - volume if volume is not None else None,
            "prior_inflow": prior_inflow, "inflow": inflow,
            "prior_net": prior_inflow - old, "net": inflow - new,
            "drivers": drivers, "transaction_ids": [str(r.id) for r in (*before, *after) if r.amount],
        })
    return output


def _total(rows):
    return sum((-row.amount for row in rows), Decimal(0))


def _label(window):
    return f"{window.start_date} through {window.end_date}"
