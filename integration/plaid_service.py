from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any, Callable
from uuid import uuid4

from sqlalchemy.exc import IntegrityError

from contracts.platform import (
    AccountRecord, AuthenticatedUser, ConnectionStatus, FinanceRepository,
    PlaidEnvironment, SyncResult, SyncStatus, TenantScope, TokenVault,
    TransactionChange, WebhookStatus,
)
from integration.plaid_local import PlaidAPIError, PlaidConfig, plaid_request

MAX_SYNC_ATTEMPTS = 3
MAX_SYNC_PAGES = 200
PAGINATION_MUTATION = "TRANSACTIONS_SYNC_MUTATION_DURING_PAGINATION"


class PlaidServiceError(RuntimeError):
    def __init__(self, code: str, status_code: int = 502) -> None:
        self.code, self.status_code = code, status_code
        super().__init__(code)


class PlaidPlatformService:
    """Tenant-scoped Plaid operations; persistence is delegated to contracts."""

    def __init__(self, config: PlaidConfig, repo: FinanceRepository, vault: TokenVault,
                 api_call: Callable = plaid_request) -> None:
        if config.environment != "sandbox":
            raise ValueError("Only Plaid Sandbox is enabled.")
        self.config, self.repo, self.vault, self.api_call = config, repo, vault, api_call

    def _call(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        try:
            return self.api_call(self.config, path, payload)
        except PlaidAPIError as exc:
            raise PlaidServiceError(exc.code) from None
        except Exception:
            raise PlaidServiceError("PLAID_UNAVAILABLE") from None

    def _access_token(self, user: TenantScope, connection) -> str:
        try:
            return self.vault.get(user.user_id, connection.id, connection.token_ref)
        except Exception:
            raise PlaidServiceError("TOKEN_UNAVAILABLE", 503) from None

    def create_link_token(self, user: AuthenticatedUser, connection_id=None) -> str:
        if not self.config.configured:
            raise PlaidServiceError("PLAID_NOT_CONFIGURED", 503)
        body: dict[str, Any] = {
            "client_name": "Finance Ledger Lab", "language": "en", "country_codes": ["US"],
            "user": {"client_user_id": str(user.user_id)},
        }
        if connection_id:
            connection = self.repo.get_connection(user, connection_id)
            if connection is None or connection.status == ConnectionStatus.DISCONNECTED:
                raise PlaidServiceError("CONNECTION_NOT_FOUND", 404)
            token = self._access_token(user, connection)
            body.update({"access_token": token, "link_customization_name": "default"})
        else:
            body["products"] = ["transactions"]
        if self.config.redirect_uri:
            body["redirect_uri"] = self.config.redirect_uri
        result = self._call("/link/token/create", body)
        token = result.get("link_token")
        if not isinstance(token, str) or not token:
            raise PlaidServiceError("PLAID_INVALID_RESPONSE")
        return token

    def exchange(self, user: AuthenticatedUser, public_token: str,
                 institution_id: str | None, institution_name: str) -> dict[str, str]:
        if not public_token or len(public_token) > 4096:
            raise PlaidServiceError("INVALID_PUBLIC_TOKEN", 400)
        exchanged = self._call("/item/public_token/exchange", {"public_token": public_token})
        item_id, access_token = exchanged.get("item_id"), exchanged.get("access_token")
        if not isinstance(item_id, str) or not isinstance(access_token, str):
            raise PlaidServiceError("PLAID_INVALID_RESPONSE")
        connection_id = uuid4()
        token_ref = self.vault.put(user.user_id, connection_id, access_token)
        try:
            self.repo.create_connection(user, connection_id, item_id,
                institution_id[:128] if institution_id else None,
                (institution_name or "Financial institution")[:120], token_ref,
                PlaidEnvironment.SANDBOX)
        except Exception as exc:
            self.vault.delete(user.user_id, connection_id, token_ref)
            if isinstance(exc, IntegrityError):
                raise PlaidServiceError("CONNECTION_ALREADY_EXISTS", 409) from None
            raise
        return {"connection_id": str(connection_id), "status": "connected"}

    def complete_update(self, user: AuthenticatedUser, connection_id) -> SyncResult:
        connection = self.repo.get_connection(user, connection_id)
        if connection is None or connection.status == ConnectionStatus.DISCONNECTED:
            raise PlaidServiceError("CONNECTION_NOT_FOUND", 404)
        self.repo.set_connection_status(user, connection_id, ConnectionStatus.CONNECTED)
        try:
            self.refresh_accounts(user, connection_id)
        except PlaidServiceError as exc:
            self.repo.record_sync_failure(user, connection_id, exc.code, datetime.now(timezone.utc))
            raise
        return self.sync(user, connection_id)

    def refresh_accounts(self, user: AuthenticatedUser, connection_id) -> list[AccountRecord]:
        connection = self.repo.get_connection(user, connection_id)
        if connection is None:
            raise PlaidServiceError("CONNECTION_NOT_FOUND", 404)
        token = self._access_token(user, connection)
        response = self._call("/accounts/balance/get", {"access_token": token})
        now = datetime.now(timezone.utc)
        accounts = []
        for account in response.get("accounts", []):
            balances = account.get("balances") or {}
            accounts.append(AccountRecord(
                id=uuid4(), user_id=user.user_id, connection_id=connection.id,
                provider_account_id=str(account["account_id"]),
                display_name=str(account.get("name") or "Account")[:120],
                mask=str(account["mask"]) if account.get("mask") else None,
                account_type=str(account.get("type") or "unknown"),
                account_subtype=str(account["subtype"]) if account.get("subtype") else None,
                currency=(balances.get("iso_currency_code") or balances.get("unofficial_currency_code")),
                current_balance=Decimal(str(balances["current"])) if balances.get("current") is not None else None,
                available_balance=Decimal(str(balances["available"])) if balances.get("available") is not None else None,
                balance_as_of=now,
            ))
        self.repo.upsert_accounts(user, connection.id, accounts)
        return accounts

    @staticmethod
    def _change(tx: dict[str, Any]) -> TransactionChange:
        def parsed(field: str):
            value = tx.get(field)
            return date.fromisoformat(value) if value else None
        amount = Decimal(str(tx["amount"]))
        return TransactionChange(
            provider_transaction_id=str(tx["transaction_id"]),
            provider_account_id=str(tx["account_id"]),
            pending_transaction_id=tx.get("pending_transaction_id"),
            transaction_date=parsed("date"), authorized_date=parsed("authorized_date"),
            posting_date=parsed("date") if tx.get("authorized_date") else None,
            description=str(tx.get("original_description") or tx.get("name") or "Transaction")[:500],
            merchant_name=(str(tx["merchant_name"])[:300] if tx.get("merchant_name") else None),
            amount=-amount, currency=tx.get("iso_currency_code"), pending=bool(tx.get("pending")),
        )

    def _sync_pages(self, token: str, cursor: str) -> tuple[list[dict], list[dict], list[str], str]:
        added: list[dict] = []
        modified: list[dict] = []
        removed: list[str] = []
        seen = {cursor}
        for _ in range(MAX_SYNC_PAGES):
            page = self._call("/transactions/sync", {"access_token": token, "cursor": cursor})
            added.extend(page.get("added") or [])
            modified.extend(page.get("modified") or [])
            removed.extend(str(row["transaction_id"]) for row in page.get("removed") or [])
            next_cursor = page.get("next_cursor")
            if not isinstance(next_cursor, str) or (not next_cursor and (cursor or page.get("has_more"))):
                raise PlaidServiceError("PLAID_INVALID_CURSOR")
            if not page.get("has_more"):
                return added, modified, removed, next_cursor
            if next_cursor in seen:
                raise PlaidServiceError("PLAID_CURSOR_CYCLE")
            seen.add(next_cursor)
            cursor = next_cursor
        raise PlaidServiceError("PLAID_PAGE_LIMIT")

    def sync(self, user: TenantScope, connection_id) -> SyncResult:
        connection = self.repo.get_connection(user, connection_id)
        if connection is None:
            raise PlaidServiceError("CONNECTION_NOT_FOUND", 404)
        cursor_state = self.repo.get_sync_cursor(user, connection_id)
        try:
            token = self._access_token(user, connection)
            for attempt in range(MAX_SYNC_ATTEMPTS):
                try:
                    added, modified, removed, cursor = self._sync_pages(token, cursor_state.cursor or "")
                    break
                except PlaidServiceError as exc:
                    if exc.code != PAGINATION_MUTATION or attempt + 1 == MAX_SYNC_ATTEMPTS:
                        raise
            return self.repo.apply_transaction_sync(
                user, connection_id, [self._change(tx) for tx in added],
                [self._change(tx) for tx in modified], removed, cursor,
                datetime.now(timezone.utc), expected_cursor_revision=cursor_state.revision,
            )
        except Exception as exc:
            safe_code = exc.code if isinstance(exc, PlaidServiceError) else "SYNC_FAILED"
            self.repo.record_sync_failure(user, connection_id, safe_code, datetime.now(timezone.utc))
            if isinstance(exc, PlaidServiceError):
                raise
            raise PlaidServiceError(safe_code) from None

    def disconnect(self, user: AuthenticatedUser, connection_id) -> None:
        connection = self.repo.get_connection(user, connection_id)
        if connection is None:
            raise PlaidServiceError("CONNECTION_NOT_FOUND", 404)
        token = self._access_token(user, connection)
        self._call("/item/remove", {"access_token": token})
        self.vault.delete(user.user_id, connection.id, connection.token_ref)
        self.repo.set_connection_status(user, connection.id, ConnectionStatus.DISCONNECTED)

    def webhook_key(self, key_id: str) -> dict[str, Any]:
        result = self._call("/webhook_verification_key/get", {"key_id": key_id})
        key = result.get("key")
        if not isinstance(key, dict):
            raise PlaidServiceError("WEBHOOK_KEY_UNAVAILABLE")
        return key

    def handle_webhook(self, event: dict[str, Any], delivery_digest: str) -> bool:
        item_id = event.get("item_id")
        if not isinstance(item_id, str) or not item_id:
            raise PlaidServiceError("INVALID_WEBHOOK", 400)
        resolved = self.repo.resolve_webhook_connection(PlaidEnvironment.SANDBOX, item_id)
        if resolved is None:
            return False
        tenant, connection = resolved
        record = self.repo.claim_webhook_event(
            tenant, connection.id, delivery_digest,
            f"{event.get('webhook_type', '')}.{event.get('webhook_code', '')}"[:120],
            datetime.now(timezone.utc),
        )
        if record is None or record.status in {WebhookStatus.PROCESSED, WebhookStatus.PROCESSING}:
            return False
        started = self.repo.set_webhook_event_status(tenant, record.id, WebhookStatus.PROCESSING,
                                                     datetime.now(timezone.utc))
        if started is False:
            return False
        try:
            if event.get("webhook_type") == "TRANSACTIONS" and event.get("webhook_code") in {
                "SYNC_UPDATES_AVAILABLE", "HISTORICAL_UPDATE", "INITIAL_UPDATE", "DEFAULT_UPDATE"
            }:
                self.sync(tenant, connection.id)
            self.repo.set_webhook_event_status(tenant, record.id, WebhookStatus.PROCESSED,
                                               datetime.now(timezone.utc))
        except Exception:
            self.repo.set_webhook_event_status(tenant, record.id, WebhookStatus.FAILED,
                                               datetime.now(timezone.utc), "WEBHOOK_PROCESSING_FAILED")
            raise
        return True
