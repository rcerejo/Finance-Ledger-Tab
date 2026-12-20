"""Composable statement upload panel for the authenticated Streamlit app."""
from __future__ import annotations

import json
from pathlib import PurePath
from urllib.error import HTTPError
from urllib.request import Request
from uuid import UUID

import streamlit as st

from app.api_client import APIError, FinanceAPIClient
from ingestion.tenant_importer import MAX_STATEMENT_BYTES


def upload_statement(client: FinanceAPIClient, account_id: str, filename: str, content: bytes) -> dict:
    media_type = {".pdf": "application/pdf", ".csv": "text/csv"}.get(PurePath(filename).suffix.lower())
    if media_type is None or not content or len(content) > MAX_STATEMENT_BYTES:
        raise APIError("Select a nonempty PDF or CSV file no larger than 5 MiB.")
    try:
        account_id = str(UUID(account_id))
    except ValueError:
        raise APIError("Select a valid destination account.") from None
    # Reuse the authenticated, per-session transport without modifying the shared API client.
    csrf = next((cookie.value for cookie in client._cookies if cookie.name == "finance_csrf"), None)
    if not csrf:
        raise APIError("Your session has expired. Log in again.")
    request = Request(
        f"{client.base_url}/api/accounts/{account_id}/statements", data=content, method="POST",
        headers={"Content-Type": media_type, "Accept": "application/json", "X-CSRF-Token": csrf},
    )
    try:
        with client._opener.open(request, timeout=client.timeout) as response:
            result = json.loads(response.read(8192)).get("statement")
            if (not isinstance(result, dict) or result.get("status") not in {"duplicate", "imported"}
                    or any(type(result.get(key)) is not int or result[key] < 0
                           for key in ("rows", "created", "matched"))):
                raise ValueError("Unexpected statement result")
            return result
    except HTTPError as exc:
        messages = {
            "STATEMENT_ALREADY_MAPPED": "This file was already imported to a different account.",
            "MULTIPLE_STATEMENT_ACCOUNTS": "Upload a separate file for each account.",
            "ACCOUNT_CURRENCY_REQUIRED": "Set the account currency before importing.",
            "STATEMENT_CURRENCY_MISMATCH": "The statement currency does not match the selected account.",
            "INCOMPLETE_STATEMENT": "Not all transactions could be read. Check the file and try again.",
        }
        try:
            code = json.loads(exc.read(8192)).get("detail", {}).get("code")
            message = messages.get(code)
        except (ValueError, AttributeError, TypeError, OSError):
            message = None
        finally:
            exc.close()
        raise APIError(message or f"Statement upload failed (HTTP {exc.code}). Check the file and try again.") from None
    except (OSError, ValueError, AttributeError):
        raise APIError("The statement result could not be confirmed. Retrying the same file is safe.") from None


def render_statement_upload(client: FinanceAPIClient, *, key: str = "statement_upload") -> None:
    st.subheader("Import statement")
    try:
        accounts = client.accounts()
    except APIError as exc:
        st.error(str(exc))
        return
    if not accounts:
        st.info("Add a destination account before importing a statement.")
        return
    labels = {
        str(account["id"]): (
            f"{account['display_name']} ({account.get('mask') or str(account['id'])[-6:]})"
        ) for account in accounts
    }
    with st.form(key):
        account_id = st.selectbox("Destination account", list(labels), format_func=labels.__getitem__, index=None)
        uploaded = st.file_uploader("Statement (PDF or CSV, up to 5 MiB)", type=["pdf", "csv"])
        submitted = st.form_submit_button("Import statement", type="primary")
    if not submitted:
        return
    if account_id is None or uploaded is None or not 0 < uploaded.size <= MAX_STATEMENT_BYTES:
        st.error("Select a destination account and a nonempty PDF or CSV up to 5 MiB.")
        return
    try:
        result = upload_statement(client, account_id, uploaded.name, uploaded.getvalue())
    except APIError as exc:
        st.error(str(exc))
        return
    if result["status"] == "duplicate":
        st.info("This statement was already imported. No transactions were added.")
    else:
        st.success(f"Added {result['created']} transactions; matched {result['matched']} existing transactions.")
