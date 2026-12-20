from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Literal, Protocol, Sequence
from uuid import UUID


@dataclass(frozen=True)
class TenantScope:
    """Server-verified user scope, also usable by trusted background jobs."""

    user_id: UUID


@dataclass(frozen=True)
class AuthenticatedUser(TenantScope):
    """Identity derived from a validated server-side session."""

    session_id: UUID


class PlaidEnvironment(str, Enum):
    SANDBOX = "sandbox"


class ConnectionStatus(str, Enum):
    PENDING = "pending"
    CONNECTED = "connected"
    REAUTH_REQUIRED = "reauth_required"
    SYNC_ERROR = "sync_error"
    DISCONNECTED = "disconnected"


class SyncStatus(str, Enum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    WAITING_FOR_DATA = "waiting_for_data"
    FAILED = "failed"


class WebhookStatus(str, Enum):
    RECEIVED = "received"
    PROCESSING = "processing"
    PROCESSED = "processed"
    FAILED = "failed"


@dataclass(frozen=True)
class ConnectionRecord:
    id: UUID
    user_id: UUID
    item_id: str
    institution_id: str | None
    institution_name: str
    environment: PlaidEnvironment
    token_ref: str
    status: ConnectionStatus
    last_successful_sync_at: datetime | None
    last_error_code: str | None


@dataclass(frozen=True)
class AccountRecord:
    id: UUID
    user_id: UUID
    connection_id: UUID | None
    provider_account_id: str
    display_name: str
    mask: str | None
    account_type: str
    account_subtype: str | None
    currency: str | None
    current_balance: Decimal | None
    available_balance: Decimal | None
    balance_as_of: datetime | None


@dataclass(frozen=True)
class TransactionChange:
    provider_transaction_id: str
    provider_account_id: str
    pending_transaction_id: str | None
    transaction_date: date | None
    authorized_date: date | None
    posting_date: date | None
    description: str
    merchant_name: str | None
    amount: Decimal
    currency: str | None
    pending: bool


@dataclass(frozen=True)
class StatementTransactionInput:
    statement_file_hash: str
    source_row_reference: str
    account_match_key: str
    bank_name: str
    transaction_date: date | None
    authorized_date: date | None
    posting_date: date | None
    description: str
    merchant_name: str | None
    amount: Decimal
    currency: str | None
    pending: bool = False


TransactionSort = Literal[
    "transaction_date", "authorized_date", "posting_date", "amount",
    "merchant_name", "category", "description", "date", "merchant",
]


@dataclass(frozen=True)
class TransactionFilter:
    start_date: date | None = None
    end_date: date | None = None
    account_id: UUID | None = None
    category: str | None = None
    include_pending: bool = True
    limit: int = 100
    offset: int = 0
    q: str | None = None
    merchant: str | None = None
    min_amount: Decimal | None = None
    max_amount: Decimal | None = None
    status: Literal["all", "posted", "pending"] = "all"
    sort: TransactionSort = "transaction_date"
    direction: Literal["asc", "desc"] = "desc"


@dataclass(frozen=True)
class TransactionView:
    id: UUID
    account_id: UUID
    transaction_date: date | None
    authorized_date: date | None
    posting_date: date | None
    description: str
    merchant_name: str | None
    amount: Decimal
    currency: str | None
    pending: bool
    category: str
    source_references: tuple[str, ...]


@dataclass(frozen=True)
class UserRecord:
    id: UUID
    email: str
    status: str


@dataclass(frozen=True)
class SessionRecord:
    id: UUID
    user_id: UUID
    expires_at: datetime


class AuthRepository(Protocol):
    """Authentication persistence. Raw passwords and session tokens are forbidden."""

    def create_user(self, email: str, password_hash: str) -> UserRecord: ...

    def get_user_with_password_hash(self, email: str) -> tuple[UserRecord, str] | None: ...

    def create_session(
        self,
        user_id: UUID,
        session_token_hash: str,
        csrf_token_hash: str,
        expires_at: datetime,
    ) -> SessionRecord: ...

    def get_active_session(self, session_token_hash: str, now: datetime) -> SessionRecord | None: ...

    def verify_csrf_token(self, session_token_hash: str, csrf_token_hash: str) -> bool: ...

    def revoke_session(self, session_token_hash: str, revoked_at: datetime) -> None: ...


@dataclass(frozen=True)
class SyncResult:
    connection_id: UUID
    status: SyncStatus
    added: int = 0
    modified: int = 0
    removed: int = 0
    completed_at: datetime | None = None
    safe_error_code: str | None = None


@dataclass(frozen=True)
class SyncCursor:
    cursor: str | None
    revision: int


@dataclass(frozen=True)
class WebhookEventRecord:
    id: UUID
    connection_id: UUID
    status: WebhookStatus


class TokenVault(Protocol):
    """Encrypted token storage, keyed by owner and connection; never log values."""

    def put(self, user_id: UUID, connection_id: UUID, access_token: str) -> str: ...

    def get(self, user_id: UUID, connection_id: UUID, token_ref: str) -> str: ...

    def delete(self, user_id: UUID, connection_id: UUID, token_ref: str) -> None: ...


class FinanceRepository(Protocol):
    """Tenant-aware persistence contract. Implementations must scope every method."""

    def get_connection(self, user: TenantScope, connection_id: UUID) -> ConnectionRecord | None: ...

    def list_connections(self, user: TenantScope) -> Sequence[ConnectionRecord]: ...

    def create_connection(
        self,
        user: TenantScope,
        connection_id: UUID,
        item_id: str,
        institution_id: str | None,
        institution_name: str,
        token_ref: str,
        environment: PlaidEnvironment,
    ) -> ConnectionRecord: ...

    def set_connection_status(
        self,
        user: TenantScope,
        connection_id: UUID,
        status: ConnectionStatus,
        safe_error_code: str | None = None,
    ) -> None: ...

    def update_connection_token_ref(
        self,
        user: TenantScope,
        connection_id: UUID,
        token_ref: str,
    ) -> None: ...

    def upsert_accounts(
        self,
        user: AuthenticatedUser,
        connection_id: UUID,
        accounts: Sequence[AccountRecord],
    ) -> None: ...

    def list_accounts(self, user: TenantScope) -> Sequence[AccountRecord]: ...

    def create_statement_account(self, user: AuthenticatedUser, name: str, currency: str) -> AccountRecord: ...

    def list_transactions(
        self,
        user: TenantScope,
        filters: TransactionFilter,
    ) -> Sequence[TransactionView]: ...

    def get_transaction(
        self, user: TenantScope, transaction_id: UUID,
    ) -> TransactionView | None: ...

    def apply_transaction_sync(
        self,
        user: TenantScope,
        connection_id: UUID,
        added: Sequence[TransactionChange],
        modified: Sequence[TransactionChange],
        removed_provider_ids: Sequence[str],
        next_cursor: str,
        completed_at: datetime,
        expected_cursor_revision: int,
    ) -> SyncResult: ...

    def get_sync_cursor(self, user: TenantScope, connection_id: UUID) -> SyncCursor: ...

    def resolve_webhook_connection(
        self,
        environment: PlaidEnvironment,
        item_id: str,
    ) -> tuple[TenantScope, ConnectionRecord] | None: ...

    def claim_webhook_event(
        self,
        user: TenantScope,
        connection_id: UUID,
        event_digest: str,
        event_type: str,
        received_at: datetime,
    ) -> WebhookEventRecord | None: ...

    def set_webhook_event_status(
        self,
        user: TenantScope,
        event_id: UUID,
        status: WebhookStatus,
        occurred_at: datetime,
        safe_error_code: str | None = None,
    ) -> bool: ...

    def record_sync_failure(
        self,
        user: TenantScope,
        connection_id: UUID,
        safe_error_code: str,
        occurred_at: datetime,
    ) -> None: ...
