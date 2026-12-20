"""Multi-user Streamlit views. All finance data is obtained through the scoped API."""
from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

import streamlit as st
import streamlit.components.v1 as components
import os
from pathlib import Path

from app.api_client import APIError, FinanceAPIClient
from app.conversation_ui import render_conversations
from app.multi_user_analytics import render_analytics
from app.statement_upload_ui import render_statement_upload

_plaid_link_component = components.declare_component(
    "finance_ledger_plaid_link", path=str(Path(__file__).with_name("plaid_link_component"))
)


def _launch_link(link_token: str, *, key: str) -> dict[str, Any] | None:
    # Refuse to launch if the UI is not explicitly configured for Sandbox.
    if os.getenv("PLAID_ENV", "sandbox").strip().lower() != "sandbox":
        st.error("Bank linking is disabled: this prototype supports Plaid Sandbox only.")
        return None
    return _plaid_link_component(token=link_token, environment="sandbox", key=key, default=None)


def _client() -> FinanceAPIClient:
    if "finance_api_client" not in st.session_state:
        import os
        st.session_state.finance_api_client = FinanceAPIClient(os.getenv("FINANCE_API_URL", "http://127.0.0.1:8000"))
    return st.session_state.finance_api_client


def render_auth(client: Any | None = None) -> bool:
    client = client or _client()
    st.title("Finance Ledger Lab")
    register_tab, login_tab = st.tabs(["Create account", "Log in"])
    with register_tab:
        with st.form("register_form"):
            email = st.text_input("Email", key="register_email")
            password = st.text_input("Password", type="password", key="register_password")
            submitted = st.form_submit_button("Create account", type="primary")
        if submitted:
            try:
                client.register(email.strip(), password)
                st.success("Account created. Log in to continue.")
            except APIError as exc:
                st.error(str(exc))
    with login_tab:
        with st.form("login_form"):
            email = st.text_input("Email", key="login_email")
            password = st.text_input("Password", type="password", key="login_password")
            submitted = st.form_submit_button("Log in", type="primary")
        if submitted:
            try:
                client.login(email.strip(), password)
                st.session_state.finance_authenticated = True
                st.rerun()
            except APIError as exc:
                st.error(str(exc))
    return False


def _money(value: Any, currency: str | None) -> str:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError):
        return "Unavailable"
    return f"{currency or 'USD'} {amount:,.2f}"


def _freshness(value: str | None) -> str:
    if not value:
        return "No successful sync yet"
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone().strftime("%b %d, %Y %I:%M %p %Z")
    except ValueError:
        return "Timestamp unavailable"


def render_dashboard(client: Any | None = None) -> None:
    client = client or _client()
    try:
        me = client.me()
    except APIError as exc:
        st.session_state.finance_authenticated = False
        st.warning("Your session may have expired. Please log in again.")
        st.caption(str(exc))
        render_auth(client)
        return

    email = me.get("email", "Signed-in user")
    st.title("Your Finance Dashboard")
    st.caption(f"Signed in as {email}")
    if st.button("Log out", key="multi_user_logout"):
        try:
            client.logout()
        except APIError as exc:
            st.error(str(exc))
        st.session_state.finance_authenticated = False
        st.rerun()

    accounts, statements, transactions, insights, analyst = st.tabs(
        ["Accounts", "Statements", "Transactions", "Insights", "Analyst"]
    )
    with accounts:
        render_connections(client)
        render_accounts(client)
    with statements:
        with st.form("new_statement_account"):
            name = st.text_input("Statement account name", max_chars=120)
            currency = st.text_input("Currency", "USD", max_chars=3)
            if st.form_submit_button("Add statement account"):
                try:
                    client.create_statement_account(name.strip(), currency.strip().upper())
                except APIError as exc:
                    st.error(str(exc))
                else:
                    st.success("Statement account added.")
        render_statement_upload(client)
    with transactions:
        render_transactions(client)
    with insights:
        render_analytics(client.get_analytics)
        with st.expander("dbt monthly reconciliation"):
            if st.button("Load dbt monthly totals"):
                try:
                    result = client.get_analytics("/api/analytics/mart")
                    st.dataframe(result["rows"], hide_index=True)
                except APIError:
                    st.warning("Build the PostgreSQL dbt marts, then try again.")
    with analyst:
        render_conversations(client)
        with st.form("financial_analyst"):
            question = st.text_input("Question", max_chars=500, placeholder="What did I spend the most on?")
            start = st.date_input("From", value=None)
            end = st.date_input("Through", value=None)
            if st.form_submit_button("Ask") and question.strip():
                try:
                    result = client.ask_analyst(question, start, end)
                except APIError as exc:
                    st.error(str(exc))
                else:
                    st.text(result["answer"])
                    if result["transaction_ids"]:
                        with st.expander("Transaction evidence"):
                            st.text("\n".join(result["transaction_ids"]))


def render_connections(client: Any) -> None:
    st.header("Bank connections")
    if st.button("Connect a bank", key="connect_bank"):
        try:
            result = client.link_token()
            token = result.get("link_token")
            if token:
                st.session_state.plaid_link_token = token
                st.session_state.plaid_link_attempt = st.session_state.get("plaid_link_attempt", 0) + 1
            else:
                st.error("The service did not provide a connection session.")
        except APIError as exc:
            st.error(str(exc))
    if st.session_state.get("plaid_link_token"):
        event = _launch_link(st.session_state.plaid_link_token,
                             key=f"plaid_link_{st.session_state.get('plaid_link_attempt', 0)}")
        if isinstance(event, dict):
            kind = event.get("type")
            st.session_state.pop("plaid_link_token", None)
            if kind == "success":
                public_token = event.get("public_token")
                if not isinstance(public_token, str) or not public_token:
                    st.error("Plaid Link returned an invalid result. Please try again.")
                else:
                    try:
                        result = client.exchange(public_token, event.get("institution_id"), event.get("institution_name"))
                        connection = result.get("connection", {})
                        connection_id = connection.get("connection_id")
                        if not connection_id:
                            raise APIError("The service did not confirm the new bank connection.")
                        try:
                            client.refresh_accounts(connection_id)
                            sync = client.sync(connection_id)
                            st.session_state["multi_user_link_notice"] = f"Bank connected. Sync status: {sync.get('status', 'completed')}."
                        except APIError as exc:
                            st.session_state["multi_user_link_notice"] = f"Bank connected, but the first sync needs attention: {exc}"
                        st.rerun()
                    except APIError as exc:
                        st.error(str(exc))
            elif kind == "cancel":
                st.info("Bank connection cancelled.")
            elif kind == "error":
                if event.get("code") in {"LINK_TOKEN_EXPIRED", "INVALID_LINK_TOKEN"}:
                    st.warning("This Plaid Link session expired. Start a new connection to retry.")
                else:
                    st.error("Plaid Link could not complete. Start again to retry.")
    notice = st.session_state.pop("multi_user_link_notice", None)
    if notice:
        st.success(notice)
    try:
        connections = client.connections()
    except APIError as exc:
        st.error(str(exc))
        return
    if not connections:
        st.caption("No bank connections yet.")
    for connection in connections:
        cid = str(connection.get("id", ""))
        with st.container(border=True):
            st.subheader(connection.get("institution_name") or "Bank connection")
            st.write(f"Status: {connection.get('status', 'unknown')}")
            st.caption(f"Last successful sync: {_freshness(connection.get('last_successful_sync_at'))}")
            error_code = connection.get("last_error_code")
            if error_code:
                st.warning(f"Connection needs attention ({error_code}).")
            left, right = st.columns(2)
            if left.button("Reconnect", key=f"reconnect_{cid}"):
                try:
                    result = client.update_link_token(cid)
                    st.session_state[f"update_link_token_{cid}"] = result.get("link_token")
                    st.session_state[f"update_link_attempt_{cid}"] = st.session_state.get(f"update_link_attempt_{cid}", 0) + 1
                except APIError as exc:
                    st.error(str(exc))
            update_token = st.session_state.get(f"update_link_token_{cid}")
            if update_token:
                attempt = st.session_state.get(f"update_link_attempt_{cid}", 0)
                event = _launch_link(update_token, key=f"plaid_update_{cid}_{attempt}")
                if isinstance(event, dict):
                    st.session_state.pop(f"update_link_token_{cid}", None)
                    if event.get("type") == "success":
                        try:
                            result = client.complete_update(cid)
                            st.success(f"Bank connection updated. Sync status: {result.get('sync', {}).get('status', 'completed')}.")
                            st.rerun()
                        except APIError as exc:
                            st.error(str(exc))
                    elif event.get("type") == "cancel":
                        st.info("Reconnection cancelled.")
                    else:
                        if event.get("code") in {"LINK_TOKEN_EXPIRED", "INVALID_LINK_TOKEN"}:
                            st.warning("This reconnection session expired. Select Reconnect to try again.")
                        else:
                            st.error("Plaid Link could not complete. Start again to retry.")
            if right.button("Sync now", key=f"sync_{cid}"):
                try:
                    result = client.sync(cid)
                    status = result.get("status", "completed")
                    st.success(f"Sync status: {status}") if status in {"succeeded", "waiting_for_data"} else st.warning(f"Sync status: {status}")
                except APIError as exc:
                    st.error(str(exc))
            if st.button("Disconnect", key=f"disconnect_{cid}"):
                st.session_state[f"confirm_disconnect_{cid}"] = True
            if st.session_state.get(f"confirm_disconnect_{cid}"):
                st.warning("Disconnecting revokes bank access. Previously imported transactions are retained.")
                if st.button("Confirm disconnect", key=f"confirm_disconnect_button_{cid}"):
                    try:
                        client.disconnect(cid)
                        st.session_state[f"confirm_disconnect_{cid}"] = False
                        st.success("Bank disconnected. Local transaction history was not deleted.")
                        st.rerun()
                    except APIError as exc:
                        st.error(str(exc))


def render_accounts(client: Any) -> None:
    st.header("Accounts and balances")
    try:
        accounts = client.accounts()
    except APIError as exc:
        st.error(str(exc))
        return
    if not accounts:
        st.caption("Accounts appear after you connect and sync a bank.")
        return
    for account in accounts:
        title = account.get("display_name") or account.get("account_type") or "Account"
        mask = account.get("mask")
        st.subheader(f"{title}{f' •••• {mask}' if mask else ''}")
        c1, c2, c3 = st.columns(3)
        c1.metric("Current balance", _money(account.get("current_balance"), account.get("currency")))
        c2.metric("Available balance", _money(account.get("available_balance"), account.get("currency")))
        c3.caption(f"Balance as of {_freshness(account.get('balance_as_of'))}")


def render_transactions(client: Any) -> None:
    st.header("Transaction history")
    accounts = []
    try:
        accounts = client.accounts()
    except APIError:
        pass
    with st.form("transaction_filters"):
        start = st.date_input("From", value=None)
        end = st.date_input("Through", value=date.today())
        try:
            categories = sorted({str(t.get("category", "Uncategorized")) for t in client.transactions(limit=200)})
        except APIError:
            categories = []
        category = st.selectbox("Category", ["All categories", *categories])
        include_pending = st.checkbox("Include pending", value=True)
        submitted = st.form_submit_button("Apply filters")
    kwargs: dict[str, Any] = {"include_pending": include_pending, "limit": 100, "offset": 0}
    if submitted:
        kwargs.update(start_date=start, end_date=end, category=None if category == "All categories" else category)
    try:
        rows = client.transactions(**kwargs)
    except APIError as exc:
        st.error(str(exc))
        return
    if rows:
        st.dataframe([{
            "Date": row.get("transaction_date") or "—",
            "Merchant": row.get("merchant_name") or row.get("description") or "—",
            "Category": row.get("category") or "Uncategorized",
            "Amount": _money(row.get("amount"), row.get("currency")),
            "Status": "Pending" if row.get("pending") else "Posted",
            "Reference": ", ".join(row.get("source_references", [])),
        } for row in rows], use_container_width=True, hide_index=True)
    else:
        st.caption("No transactions match these filters.")
