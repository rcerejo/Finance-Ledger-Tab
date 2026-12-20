"""Read-only Streamlit insights, using the caller's authenticated API session."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any
from urllib.parse import urlencode

import streamlit as st

from app.api_client import APIError


INSIGHT_VIEWS = {
    "Cash flow": ("cash-flow", "months"),
    "Spending": ("spending", "items"),
    "Largest purchases": ("largest-purchases", "purchases"),
    "Spending drivers": ("spending-drivers", "drivers"),
    "Recurring candidates": ("recurring", "candidates"),
    "Unusual spending": ("unusual-spending", "anomalies"),
    "Cash-flow baseline": ("cash-flow-baseline", "forecasts"),
    "Balances": ("balances", "accounts"),
}


def render_analytics(api_call: Callable[[str], Mapping[str, Any]]) -> None:
    """Render insights; api_call(path_with_query) performs an authenticated GET."""
    view = st.selectbox("Insight", list(INSIGHT_VIEWS), key="ledger_insight")
    endpoint, envelope = INSIGHT_VIEWS[view]
    query = {}
    if view != "Balances":
        earlier, later = st.columns(2)
        start = earlier.date_input("From", value=None, key="ledger_insight_start")
        end = later.date_input("Through", value=None, key="ledger_insight_end")
        if start and end and start > end:
            st.warning("The start date must not be after the end date.")
            return
        query = {key: value.isoformat() for key, value in (("start_date", start), ("end_date", end)) if value}
    path = f"/api/analytics/{endpoint}"
    try:
        response = api_call(f"{path}?{urlencode(query)}" if query else path)
    except APIError:
        st.error("Insights could not be loaded. Try a narrower date range or sign in again.")
        return
    rows = response.get(envelope) if isinstance(response, Mapping) else None
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        st.error("The insights response was invalid.")
        return
    if not rows:
        st.info("No matching insights for this selection.")
        return
    if view != "Balances":
        st.caption("No currency conversion. Transactions without a currency are excluded.")
    if view == "Cash-flow baseline":
        st.caption("Estimates use observed posted history only. They do not guarantee future cash flow.")
    elif view == "Spending drivers":
        st.caption("Observed transactions only; either month may have partial coverage.")
    st.dataframe([{key: value for key, value in row.items()
                   if key not in {"transaction_ids", "baseline_transaction_ids", "history"}}
                  for row in rows], hide_index=True)
    evidence = [{key: row[key] for key in ("transaction_ids", "baseline_transaction_ids", "history") if key in row}
                for row in rows]
    if any(evidence):
        with st.expander("Transaction evidence"):
            st.json([dict(row_number=index, **item) for index, item in enumerate(evidence, 1) if item])
