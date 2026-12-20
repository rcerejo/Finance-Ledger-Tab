"""Read-only conversational workflow; approval is a separate API operation."""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal
from typing import TypedDict
from uuid import uuid4

from analytics.analyst import _route, ask
from analytics.comparison import compare, comparison_windows
from analytics.read_only import AnalyticsWindow, ReadOnlyAnalytics


class Turn(TypedDict, total=False):
    intent: str
    original_intent: str
    result: dict
    checkpoint: dict


def _reply(answer: str, evidence=(), **extra) -> dict:
    return {"answer": answer, "transaction_ids": list(dict.fromkeys(evidence)), **extra}


def _period(window: AnalyticsWindow) -> list[str]:
    return [window.start_date.isoformat(), window.end_date.isoformat()]


def _checkpoint_period(context: dict, key: str) -> AnalyticsWindow:
    start, end = context[key]
    return AnalyticsWindow(date.fromisoformat(start), date.fromisoformat(end))


def _alias(category: str, requested: str) -> bool:
    dining = {"dining", "restaurants", "restaurant", "eating out", "food and drink"}
    a, b = category.casefold(), requested.casefold()
    return a == b or (a in dining and b in dining)


def _search(service, scope, question, window):
    phrase = re.search(r'["\u201c]([^"\u201d]{1,100})["\u201d]', question)
    if not phrase:
        phrase = re.search(r"\b(?:at|from|for|matching)\s+(.+?)(?=\s+(?:over|under|last month|this month)\b|[?.!]*$)", question, re.I)
    if not phrase or not phrase[1].strip():
        return _reply('Name a merchant or description, for example: Find transactions at "Market".')
    needle = phrase[1].strip().casefold()
    threshold = re.search(r"\b(over|under)\s+\$?(\d{1,12}(?:\.\d{1,2})?)\b", question, re.I)
    rows = service._transactions(scope, window)
    matches = []
    for row in reversed(rows):
        if needle not in (row.merchant_name or "").casefold() and needle not in row.description.casefold():
            continue
        if threshold:
            if row.currency != "USD":
                continue
            amount = Decimal(threshold[2])
            if (threshold[1].lower() == "over" and abs(row.amount) <= amount
                    or threshold[1].lower() == "under" and abs(row.amount) >= amount):
                continue
        matches.append(row)
        if len(matches) == 20:
            break
    if not matches:
        return _reply("No posted transactions match that search.")
    lines = ["Matching posted transactions (up to 20, newest first)."]
    if threshold:
        lines.append("Amount filters apply to absolute USD amounts only.")
    for row in matches:
        lines.append(f"{row.transaction_date or 'Unknown date'}: {(row.merchant_name or row.description)[:100]} | {row.currency or 'Unknown currency'} {row.amount:,.2f}")
    return _reply("\n".join(lines), (str(row.id) for row in matches))


def run_turn(service: ReadOnlyAnalytics, scope, question: str, window: AnalyticsWindow,
             context: dict, *, today: date | None = None) -> tuple[dict, dict]:
    today = today or date.today()
    query = question.casefold()

    def interpret(_state):
        if re.search(r"\b(confirm|approve)\b", query) and not re.search(r"\b(budget|goal)\b", query):
            intent = "approval"
        elif re.search(r"\b(?:make|save|set|create|propose|change|update|record)\b.*\b(?:budget|goal|saved)\b", query):
            intent = "preference"
        elif re.search(r"\b(find|search|show|list)\b.*\b(transactions?|payments?|charges?)\b", query):
            intent = "search"
        elif re.search(r"\b(which|what)\b.*\b(restaurants?|merchants?|stores?)\b", query) and "current" in context:
            intent = "drilldown"
        elif re.search(r"\b(insights?|anything unusual|what should i review)\b", query):
            intent = "insights"
        else:
            intent = _route({"question": question})["intent"]
            original = intent
            if intent == "unknown":
                from analytics.local_intent import plan_intent
                suggested = plan_intent(question)
                if suggested in {"spending", "cash_flow", "drivers", "cash_compare", "purchases",
                                 "unusual", "recurring", "balances", "forecast", "search", "insights"}:
                    intent = suggested
            return {"intent": intent, "original_intent": original}
        return {"intent": intent}

    def investigate(state: Turn) -> Turn:
        intent = state["intent"]
        saved_context = dict(context)
        if intent == "approval":
            return {"result": _reply("Use the confirmation button on the proposal. Chat text does not save financial preferences."),
                    "checkpoint": saved_context}
        if intent == "preference":
            scenario = context.get("scenario")
            if "budget" in query and scenario and re.search(r"\b(that|those|it)\b", query):
                remaining = Decimal(scenario["remaining"])
                if remaining <= 0:
                    return {"result": _reply("The scenario leaves a zero budget. Give a positive monthly target instead."),
                            "checkpoint": saved_context}
                label, currency, amount, kind = scenario["category"], scenario["currency"], remaining, "budget"
            else:
                # Explicit targets use a fixed syntax rather than guessing labels or currencies.
                match = re.search(r'\b(budget|goal|saved)\s+"([^"\r\n]{1,80})"\s+(?:to\s+)?([A-Z]{3})\s+(\d{1,12}(?:\.\d{1,2})?)(?=$|[\s?!]|\.$)', question, re.I)
                if not match or not match[2].strip() or (Decimal(match[4]) == 0 and match[1].lower() != "saved"):
                    return {"result": _reply('Specify an amount, for example: Set budget "Dining" USD 150, Create goal "Emergency fund" USD 1000, or Record saved "Emergency fund" USD 250.'),
                            "checkpoint": saved_context}
                kind, label, currency, amount = match[1].lower(), match[2].strip(), match[3].upper(), Decimal(match[4])
            proposal = {"id": str(uuid4()), "kind": kind, "label": label, "currency": currency, "amount": format(amount, "f")}
            display_kind = "reported goal savings (no transfer)" if kind == "saved" else kind
            return {"result": _reply(f"Proposed {display_kind}: {label}, {currency} {amount:,.2f}. Confirm to save it.", proposal=proposal),
                    "checkpoint": saved_context}

        if intent in {"drivers", "cash_compare", "insights"}:
            periods = comparison_windows(window, question, today)
            if periods:
                current, prior = periods
                saved_context = {"current": _period(current), "prior": _period(prior)}
                if intent == "insights":
                    changes = compare(service, scope, current, prior)
                    lines = ["Spending review: posted outflows, by currency."]
                    evidence = []
                    for change in changes[:8]:
                        if change["status"] != "observed":
                            continue
                        evidence.extend(change["transaction_ids"])
                        lines.append(f"{change['currency']}: {change['change_amount']:+,.2f} versus the prior period.")
                        if change["drivers"]["category"]:
                            driver = change["drivers"]["category"][0]
                            lines.append(f"Review {driver['label']}: {driver['change']:+,.2f}.")
                    if not evidence:
                        lines.append("Not enough observed history for a comparison.")
                    else:
                        lines.append("Changes may reflect incomplete statement coverage or transfers.")
                    return {"result": _reply("\n".join(lines), evidence), "checkpoint": saved_context}
        if intent == "drilldown":
            current = _checkpoint_period(context, "current")
            prior = _checkpoint_period(context, "prior")
            rows = service._transactions(scope, AnalyticsWindow(prior.start_date, current.end_date))
            category = "Dining" if re.search(r"\brestaurants?\b", query) else context.get("category")
            relevant = [r for r in rows if r.amount < 0 and service._currency(r) and
                        (not category or _alias(r.category, category))]
            if not relevant:
                return {"result": _reply("No matching categorized outflows. Try the account's actual category name or a merchant search."),
                        "checkpoint": saved_context}
            by_merchant = defaultdict(lambda: [Decimal(0), Decimal(0), []])
            for row in relevant:
                item = by_merchant[(service._currency(row), row.merchant_name or "Unknown merchant")]
                item[row.transaction_date >= current.start_date] += -row.amount
                item[2].append(str(row.id))
            ranked = sorted(by_merchant.items(), key=lambda item: (item[0][0], -abs(item[1][1] - item[1][0]), item[0][1]))[:12]
            header = f"{category or 'All categories'} merchants: {current.start_date} to {current.end_date} versus {prior.start_date} to {prior.end_date}."
            lines = [header, "Changes reflect recorded outflows; statement coverage may differ."]
            for (ccy, merchant), (old, new, _) in ranked:
                lines.append(f"{merchant[:100]}: {ccy} {new:,.2f} versus {old:,.2f} ({new-old:+,.2f}).")
            saved_context = {k: context[k] for k in ("current", "prior")}
            if category:
                saved_context["category"] = category
            return {"result": _reply("\n".join(lines), [ref for _, (_, _, ids) in ranked for ref in ids]),
                    "checkpoint": saved_context}
        if intent == "savings" and context.get("category") and re.search(r"\b(that|those|it)\b", query):
            match = re.search(r"(?<![\w.])(-?\d{1,3}(?:\.\d{1,2})?)\s*(?:%|percent\b)", query)
            if not match or not 1 <= Decimal(match[1]) <= 100:
                return {"result": _reply("What percentage, from 1% to 100%, should I use?"), "checkpoint": saved_context}
            current = _checkpoint_period(context, "current")
            category = context["category"]
            groups = defaultdict(lambda: [Decimal(0), []])
            for row in service.spending(scope, current):
                if _alias(row["category"], category):
                    item = groups[row["currency"]]
                    item[0] += row["spending"]
                    item[1].extend(row["transaction_ids"])
            if not groups:
                return {"result": _reply("No matching spending in the selected period."), "checkpoint": saved_context}
            lines, evidence = [], []
            saved_context.pop("scenario", None)
            for currency, (total, ids) in sorted(groups.items()):
                remaining = (total * (100 - Decimal(match[1])) / 100).quantize(Decimal("0.01"))
                saved = total - remaining
                lines.append(f"A {match[1]}% cut to {category} outflows would save {currency} {saved:,.2f} over {current.start_date} to {current.end_date}, leaving {currency} {remaining:,.2f}.")
                evidence.extend(ids)
                complete_month = current.start_date.day == 1 and (current.end_date < date.max and
                                 (current.end_date + timedelta(days=1)).day == 1 and
                                 current.start_date.month == current.end_date.month and current.start_date.year == current.end_date.year)
                if len(groups) == 1 and complete_month:
                    saved_context["scenario"] = {"category": category, "currency": currency, "remaining": str(remaining)}
            lines.append("This is an estimate, not a forecast.")
            if "scenario" not in saved_context:
                lines.append("To set a budget, specify a monthly amount and currency.")
            return {"result": _reply("\n".join(lines), evidence), "checkpoint": saved_context}
        if intent == "search":
            if not window.start_date and not window.end_date and ("last month" in query or "this month" in query):
                return {"result": _search(service, scope, question, comparison_windows(window, question, today)[0]), "checkpoint": saved_context}
            return {"result": _search(service, scope, question, window), "checkpoint": saved_context}

        original = state.get("original_intent")
        aliases = {"spending": "Show my spending", "cash_flow": "Show cash flow", "drivers": "Compare spending",
                   "cash_compare": "Compare cash flow", "purchases": "Largest purchases", "unusual": "Unusual spending",
                   "recurring": "Show recurring expenses", "balances": "Show balances", "forecast": "Cash-flow forecast"}
        result = ask(service, scope, aliases.get(intent, question) if original == "unknown" else question, window, today=today)
        return {"result": result, "checkpoint": saved_context}

    try:
        from langgraph.graph import END, START, StateGraph
        from langsmith import tracing_context
    except ImportError:
        result = investigate(interpret({}))
    else:
        graph = StateGraph(Turn).add_node("interpret", interpret).add_node("investigate", investigate)
        graph.add_edge(START, "interpret").add_edge("interpret", "investigate").add_edge("investigate", END)
        with tracing_context(enabled=False):
            result = graph.compile().invoke({}, {"recursion_limit": 5})
    answer = result["result"]
    evidence = answer.get("transaction_ids", [])
    if len(evidence) > 200:
        answer = {**answer, "transaction_ids": evidence[:200], "evidence_count": len(evidence),
                  "answer": answer["answer"] + f"\nShowing 200 of {len(evidence)} supporting transaction references."}
    return answer, result["checkpoint"]
