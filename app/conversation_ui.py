"""Authenticated conversational analyst UI backed by the caller's client."""
from collections.abc import Mapping

import streamlit as st

from app.api_client import APIError


def _progress(items, *, kind=None):
    # Progress values are supplied by the server; the UI does not infer totals.
    if isinstance(items, Mapping):
        items = [items]
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, Mapping):
            continue
        item_kind = kind or item.get("kind")
        if item_kind not in ("budget", "goal"):
            continue
        values = item.get("progress")
        values = values if isinstance(values, Mapping) else item
        currency = item.get("currency", values.get("currency", ""))
        target = values.get("target", values.get("target_amount", item.get("amount")))
        actual = values.get("actual", values.get("spent" if item_kind == "budget" else "saved"))
        label = item.get("label", item_kind.title())
        st.text(f"{item_kind.title()}: {label}")
        for name, value in (
            ("Spent" if item_kind == "budget" else "Saved", actual),
            ("Target", target),
            ("Remaining", values.get("remaining")),
        ):
            if value is not None:
                st.text(f"{name}: {currency} {value}".strip())
        if values.get("note"):
            st.caption(values["note"])


def _message(client, conversation_id, question, result, rendered_proposals):
    with st.chat_message("user"):
        st.text(question)
    with st.chat_message("assistant"):
        st.text(result.get("answer", ""))
        evidence = result.get("transaction_ids")
        if isinstance(evidence, list) and evidence:
            with st.expander("Transaction evidence"):
                for transaction_id in evidence:
                    st.text(str(transaction_id))
        _progress(result.get("progress"))
        _progress(result.get("budget_progress"), kind="budget")
        _progress(result.get("goal_progress"), kind="goal")

    proposal = result.get("proposal")
    if not isinstance(proposal, Mapping) or proposal.get("status", "pending") != "pending":
        return
    proposal_id = proposal.get("id")
    if not proposal_id or proposal_id in rendered_proposals:
        return
    if any(proposal.get(field) is None for field in ("kind", "label", "currency", "amount")):
        return
    rendered_proposals.add(proposal_id)
    with st.container(border=True):
        st.caption("Proposed preference")
        st.text(f"{proposal['label']}: {proposal['currency']} {proposal['amount']}")
        if st.button("Confirm and save", key=f"conversation_confirm_{conversation_id}_{proposal_id}"):
            try:
                client.confirm_proposal(conversation_id, proposal_id)
            except APIError:
                st.error("The proposal could not be confirmed. Reload the conversation and try again.")
            else:
                st.rerun()


def render_conversations(client) -> None:
    """Render through an authenticated client; do not cache financial data.

    History should omit resolved proposals or mark their status as non-pending.
    Progress can be supplied as preference rows or as result progress rows
    with a budget/goal kind, label, currency, actual, target, and remaining.
    """
    st.subheader("Financial analyst")
    try:
        conversations = client.list_conversations()
    except APIError:
        st.error("Conversations could not be loaded. Try again or sign in again.")
        return
    titles = {row["id"]: row["title"] for row in conversations}
    with st.form("conversation_new", clear_on_submit=True):
        title = st.text_input("New conversation title", max_chars=120)
        create = st.form_submit_button("New conversation")
    selected = None
    if create:
        try:
            created = client.create_conversation(title.strip() or "New conversation")
            selected = created.get("id") if isinstance(created, Mapping) else created
            titles = {row["id"]: row["title"] for row in client.list_conversations()}
        except APIError:
            st.error("The conversation list could not be updated. Reload before retrying.")
    if not titles:
        st.info("No conversations yet.")
        return

    # Only the selected ID is stored by the widget. All results are reloaded
    # through the authenticated client rather than copied to session state.
    if selected is not None and selected in titles:
        st.session_state["conversation_selection"] = selected
    conversation_id = st.selectbox(
        "Conversation", tuple(titles), format_func=titles.__getitem__, key="conversation_selection"
    )
    try:
        conversation = client.get_conversation(conversation_id)
    except APIError:
        st.error("This conversation could not be loaded.")
        return
    st.text(conversation["title"])
    with st.expander("Manage conversation"):
        if st.button("Delete conversation", key=f"conversation_delete_{conversation_id}"):
            try:
                client.delete_conversation(conversation_id)
            except APIError:
                st.error("This conversation could not be deleted.")
            else:
                st.rerun()

    with st.expander("Budgets and goals"):
        try:
            preferences = client.list_preferences()
        except APIError:
            st.warning("Saved preferences could not be loaded.")
        else:
            if preferences:
                _progress(preferences)
            else:
                st.caption("No saved budgets or goals.")

    rendered_proposals = set()
    for message in conversation["messages"]:
        _message(client, conversation_id, message["question"], message["result"], rendered_proposals)

    with st.expander("Date range"):
        left, right = st.columns(2)
        start = left.date_input("From", value=None, key=f"conversation_start_{conversation_id}")
        end = right.date_input("Through", value=None, key=f"conversation_end_{conversation_id}")
    with st.expander("Suggested questions"):
        suggestion = None
        for prompt in (
            "Why did my spending change last month?",
            "What should I review in my spending insights?",
            "What recurring expenses should I review?",
            "How is my cash flow trending?",
        ):
            if st.button(prompt, key=f"conversation_suggestion_{conversation_id}_{prompt}"):
                suggestion = prompt
    question = st.chat_input("Ask about your finances", max_chars=500, key=f"conversation_chat_{conversation_id}")
    question = (question or suggestion or "").strip()
    if start and end and start > end:
        st.warning("The start date must not be after the end date.")
        return
    if not question:
        return
    try:
        result = client.send_turn(conversation_id, question, start_date=start, end_date=end)
    except APIError:
        st.error("The question could not be answered. Reload the conversation before retrying.")
        return
    _message(client, conversation_id, question, result, rendered_proposals)
