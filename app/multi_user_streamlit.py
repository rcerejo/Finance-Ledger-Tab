from __future__ import annotations

import os

import streamlit as st

from app.api_client import APIError, FinanceAPIClient
from app.multi_user_ui import render_auth, render_dashboard


st.set_page_config(page_title="Finance Ledger Lab", layout="wide")

if "finance_api_client" not in st.session_state:
    st.session_state.finance_api_client = FinanceAPIClient(
        os.getenv("FINANCE_API_URL", "http://127.0.0.1:8000")
    )

client = st.session_state.finance_api_client
if st.session_state.get("finance_authenticated"):
    render_dashboard(client)
else:
    try:
        client.me()
    except APIError:
        render_auth(client)
    else:
        st.session_state.finance_authenticated = True
        render_dashboard(client)
