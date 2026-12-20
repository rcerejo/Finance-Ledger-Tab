"""Local, read-only question routing and grounded financial explanations."""
from __future__ import annotations

import re
from datetime import date
from decimal import Decimal
from typing import TypedDict
from uuid import UUID

from analytics.comparison import compare, comparison_windows
from analytics.read_only import AnalyticsWindow, ReadOnlyAnalytics
from contracts.platform import AuthenticatedUser


class State(TypedDict, total=False):
    question: str
    intent: str
    facts: list[dict]
    answer: str
    transaction_ids: list[str]


def _route(state: State) -> State:
    question = state["question"].lower()
    rules = (
        (r"\b(save|saving|savings|reduce|cut)\b", "savings"),
        (r"\b(subscription\w*|recurring|obligations)\b", "recurring"),
        (r"\b(unusual|anomal\w*)\b", "unusual"),
        (r"\b(why|compare|change\w*|increase\w*|decrease\w*|driver\w*|more|less)\b.*\b(spend\w*|spent|expense\w*)\b|\b(spend\w*|spent|expense\w*)\b.*\b(compare|change\w*|increase\w*|decrease\w*|more|less|versus|vs)\b", "drivers"),
        (r"\b(forecast|projection|next month)\b", "forecast"),
        (r"\bbalances?\b", "balances"),
        (r"(?=.*\b(cash flow|cashflow|income|net flow)\b)(?=.*\b(chang\w*|compar\w*|vs|versus|increas\w*|decreas\w*)\b)", "cash_compare"),
        (r"\b(cash flow|income|net flow)\b", "cash_flow"),
        (r"\b(purchase\w*|biggest transaction\w*)\b", "purchases"),
        (r"\b(spend\w*|spent|categor\w*|merchant\w*)\b", "spending"),
    )
    return {"intent": next((intent for pattern, intent in rules if re.search(pattern, question)), "unknown")}


def _format(state: State) -> State:
    intent, facts = state["intent"], state["facts"]
    if not facts:
        answer = ("Ask about spending, largest purchases, cash flow, recurring charges, or unusual spending."
                  if intent == "unknown" else
                  "Specify a category (for example, dining or groceries) and optionally a percentage from 1% to 100%."
                  if intent == "savings" else
                  "There are not enough matching records to compare those periods. Select both date bounds or ask about last month."
                  if intent in {"drivers", "cash_compare"} else "There are no matching records for the selected period.")
        return {"answer": answer, "transaction_ids": []}
    headings = {
        "spending": "Posted spending totals in the selected window",
        "cash_flow": "Posted cash flow by month",
        "recurring": "Possible recurring charges, not confirmed subscriptions or payment dates",
        "unusual": "Unusual spending changes flagged by the baseline",
        "drivers": "Month-to-month spending drivers",
        "cash_compare": "Cash-flow comparison",
        "purchases": "Largest posted purchases in the selected window",
        "savings": "Illustrative savings from reducing recorded spending, not a forecast",
        "forecast": "Cash-flow baseline estimate, not a guarantee",
        "balances": "Most recently recorded account balances",
    }
    evidence: list[str] = []
    lines = [headings[intent] + ":"]
    for item in facts[:8]:
        for value in (*item.get("transaction_ids", ()), *item.get("baseline_transaction_ids", ())):
            try:
                evidence.append(str(UUID(str(value))))
            except (ValueError, TypeError):
                continue
        if intent in {"drivers", "cash_compare"}:
            currency = item["currency"]
            lines.append(f"{currency}: {item['current_period']} versus {item['prior_period']}.")
            if item["status"] != "observed":
                lines.append("One period has no observed activity; missing data is not treated as zero.")
                continue
            if intent == "cash_compare":
                lines.append(f"Net flow moved from {item['prior_net']:,.2f} to {item['net']:,.2f} "
                             f"({item['net'] - item['prior_net']:+,.2f}). "
                             f"Inflows moved from {item['prior_inflow']:,.2f} to {item['inflow']:,.2f}; "
                             f"outflows from {item['prior_spending']:,.2f} to {item['spending']:,.2f}.")
            delta = item["change_amount"]
            movement = f"rose by {abs(delta):,.2f}" if delta > 0 else f"fell by {abs(delta):,.2f}" if delta < 0 else "was unchanged"
            lines.append(f"Observed outflows {movement}, from {item['prior_spending']:,.2f} to {item['spending']:,.2f}. "
                         f"Purchase count: {item['prior_count']} to {item['count']}. "
                         f"Average outflow: {item['prior_average']:,.2f} to {item['average']:,.2f}.")
            if item["volume_effect"] is not None:
                lines.append(f"Volume contribution: {item['volume_effect']:+,.2f}; "
                             f"average-size contribution: {item['purchase_size_effect']:+,.2f}.")
            for dimension, drivers in item["drivers"].items():
                if drivers:
                    lines.append(f"Top {dimension} changes: " + ", ".join(
                        f"{driver['label']} ({driver['change']:+,.2f})" for driver in drivers) + ".")
            continue
        fields = []
        for name, value in item.items():
            if name in {"transaction_ids", "baseline_transaction_ids", "account_id", "connection_id"} or not isinstance(value, (str, int, Decimal, date)):
                continue
            fields.append(f"{name.replace('_', ' ')}: {value}")
        if fields:
            lines.append("; ".join(fields))
    if intent in {"drivers", "cash_compare"}:
        lines.append("Based on posted records by transaction date. Observed activity does not prove complete coverage; outflows can include transfers.")
    return {"answer": "\n".join(lines), "transaction_ids": list(dict.fromkeys(evidence))}


def ask(service: ReadOnlyAnalytics, scope: AuthenticatedUser, question: str, window: AnalyticsWindow,
        *, today: date | None = None) -> dict:
    today = today or date.today()
    def lookup(state: State) -> State:
        intent = state["intent"]
        operations = {
            "recurring": service.recurring_candidates, "unusual": service.unusual_spending,
            "cash_flow": service.cash_flow, "purchases": service.largest_purchases,
            "forecast": service.cash_flow_baseline,
        }
        if intent in {"drivers", "cash_compare"}:
            periods = comparison_windows(window, question, today)
            return {"facts": compare(service, scope, *periods) if periods else []}
        if intent == "balances":
            return {"facts": service.balances(scope)}
        selected = window
        if not window.start_date and not window.end_date:
            if "last month" in question.casefold():
                selected, _ = comparison_windows(window, "last month", today)
            elif "this month" in question.casefold():
                selected, _ = comparison_windows(window, "this month", today)
        if intent in operations:
            rows = operations[intent](scope, selected)
            if intent == "recurring":
                rows = [r for r in rows if r["direction"] == "expense"]
            return {"facts": rows[-8:] if intent == "cash_flow" else rows[:8]}
        if intent not in {"spending", "savings"}:
            return {"facts": []}
        groups: dict[tuple, dict] = {}
        match = re.search(r"(?<![\w.])(-?\d{1,3}(?:\.\d{1,2})?)\s*(?:%|percent\b)", question, re.I)
        if intent == "savings" and not match and re.search(r"%|\bpercent\b", question, re.I):
            return {"facts": []}
        percent = Decimal(match[1]) if match else Decimal(10)
        if intent == "savings" and not Decimal(1) <= percent <= Decimal(100):
            return {"facts": []}
        dimension = "merchant" if intent == "spending" and "merchant" in question.casefold() else "category"
        for row in service.spending(scope, selected):
            category, currency = row["category"], row.get("currency")
            if intent == "savings":
                query = question.casefold()
                dining = re.search(r"\b(dining|restaurants?|eating out)\b", query)
                if category == "Uncategorized" or not (
                    re.search(r"\b" + re.escape(category.casefold()) + r"\b", query)
                    or (dining and re.search(r"dining|restaurant|eating out", category, re.I))
                ):
                    continue
            label = row[dimension]
            result = groups.setdefault((label, currency), {
                dimension: label, "currency": currency or "unknown",
                "spending": Decimal(0), "transaction_ids": [],
            })
            result["spending"] += Decimal(str(row["spending"]))
            result["transaction_ids"].extend(row["transaction_ids"])
        rows = sorted(groups.values(), key=lambda item: (item["currency"], -item["spending"], item[dimension]))
        if intent == "savings":
            for row in rows:
                row["assumed_reduction_percent"] = percent
                row["illustrative_savings"] = (row["spending"] * percent / 100).quantize(Decimal("0.01"))
        return {"facts": rows}

    initial: State = {"question": question}
    try:
        from langgraph.graph import END, START, StateGraph
        from langsmith import tracing_context
    except ImportError:
        routed = _route(initial)
        result = _format({**routed, **lookup(routed)})
        engine = "deterministic"
    else:
        graph = StateGraph(State)
        graph.add_node("route", _route).add_node("lookup", lookup).add_node("explain", _format)
        graph.add_edge(START, "route").add_edge("route", "lookup").add_edge("lookup", "explain").add_edge("explain", END)
        with tracing_context(enabled=False):
            result = graph.compile().invoke(initial)
        engine = "langgraph-local"
    return {"answer": result["answer"], "transaction_ids": result["transaction_ids"], "engine": engine}
