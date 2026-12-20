from __future__ import annotations

import os
import threading
import time
from collections import defaultdict, deque
from pathlib import Path

import uvicorn

from api.application import create_app
from db.repositories import PostgresRepositories
from db.assistant_store import AssistantStore
from ingestion.tenant_importer import TenantStatementImporter
from integration.file_ciphertext_store import FileCiphertextStore
from integration.plaid_local import PlaidConfig
from integration.token_vault import EncryptedTokenVault
from security.auth import RateLimitHook


class ProcessLocalLimiter:
    """Small local-development limiter; not suitable for multiple server workers."""

    def __init__(self, limit: int = 10, period_seconds: int = 60) -> None:
        self.limit = limit
        self.period_seconds = period_seconds
        self._events: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, action: str, client: str) -> bool:
        now = time.monotonic()
        key = (action, client)
        with self._lock:
            events = self._events[key]
            while events and now - events[0] >= self.period_seconds:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(now)
            return True


def build_app():
    database_url = os.environ.get("FINANCE_DATABASE_URL", "").strip()
    if not database_url.startswith(("postgresql://", "postgresql+psycopg://")):
        raise RuntimeError("Set FINANCE_DATABASE_URL to a PostgreSQL database for multi-user mode.")
    plaid = PlaidConfig.from_env()
    vault_directory = Path(os.environ.get(
        "FINANCE_TOKEN_VAULT_DIR",
        str(Path(os.environ.get("LOCALAPPDATA", Path.home())) / "FinanceLedgerLab" / "plaid-vault"),
    ))
    repository = PostgresRepositories(database_url)
    vault = EncryptedTokenVault(FileCiphertextStore(vault_directory))
    limiter = ProcessLocalLimiter()
    return create_app(
        auth_repository=repository,
        finance_repository=repository,
        token_vault=vault,
        plaid_config=plaid,
        rate_limiter=RateLimitHook(limiter.allow),
        secure_cookies=False,
        statement_importer=TenantStatementImporter(repository.sessions),
        marts_repository=repository,
        assistant_store=AssistantStore(repository.sessions),
    )


def main() -> None:
    app = build_app()
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("FINANCE_API_PORT", "8000")))


if __name__ == "__main__":
    main()
