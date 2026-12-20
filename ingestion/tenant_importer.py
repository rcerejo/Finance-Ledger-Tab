"""Tenant-scoped statement ingestion; independent from the legacy SQLite parser."""
from __future__ import annotations

import re
import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from sqlalchemy import exists, select, text

from contracts.platform import AuthenticatedUser
from db.models import Account, Transaction, TransactionSource
from ingestion.statement_parser import (
    first_present, infer_merchant_name, make_account_id, parse_amount, parse_statement,
)

MAX_STATEMENT_BYTES = 5 * 1024 * 1024
MAX_STATEMENT_ROWS = 5_000


class StatementImportError(ValueError):
    def __init__(self, code: str, status_code: int = 422):
        super().__init__(code)
        self.status_code = status_code


@dataclass
class StatementImportResult:
    status: str
    rows: int = 0
    created: int = 0
    matched: int = 0


def _valid_amount(value: Decimal | None) -> bool:
    return (
        value is not None and value.is_finite()
        and value.copy_abs() < Decimal("100000000000000")
        and value == value.quantize(Decimal("0.01"))
    )


def _csv_records(content: bytes, currency: str) -> int:
    records = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""), strict=True)
    fields = records.fieldnames or []
    normalized = [field.strip().casefold() for field in fields]
    if not fields or len(fields) > 100 or len(set(normalized)) != len(fields):
        raise StatementImportError("INVALID_STATEMENT")
    count = 0
    for row in records:
        count += 1
        if count > MAX_STATEMENT_ROWS:
            raise StatementImportError("TOO_MANY_STATEMENT_ROWS")
        if None in row or any(value is None for value in row.values()):
            raise StatementImportError("INVALID_STATEMENT")
        declared = first_present(row, ["currency", "currency_code", "iso_currency_code"])
        if declared and declared.upper() != currency:
            raise StatementImportError("STATEMENT_CURRENCY_MISMATCH")
        for aliases in (["amount", "transaction amount"], ["debit", "withdrawal", "withdrawals"],
                        ["credit", "deposit", "deposits"]):
            raw = first_present(row, aliases)
            if len(raw) > 64:
                raise StatementImportError("INVALID_STATEMENT_AMOUNT")
            value = parse_amount(raw) if raw else None
            if value is not None and not _valid_amount(value):
                raise StatementImportError("INVALID_STATEMENT_AMOUNT")
    return count


def _norm(text: str | None) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").casefold()).strip()


def _set_tenant_context(db, user: AuthenticatedUser) -> None:
    if db.bind.dialect.name == "postgresql":
        db.execute(text("SELECT set_config('app.user_id', :uid, true)"),
                   {"uid": str(user.user_id)})


class TenantStatementImporter:
    def __init__(self, session_factory):
        self.sessions = session_factory

    def import_statement(self, user: AuthenticatedUser, account_id: UUID,
                         file_format: str, content: bytes) -> StatementImportResult:
        if file_format not in {"pdf", "csv"}:
            raise StatementImportError("UNSUPPORTED_STATEMENT_FORMAT", 415)
        if len(content) > MAX_STATEMENT_BYTES:
            raise StatementImportError("STATEMENT_TOO_LARGE", 413)
        if not content:
            raise StatementImportError("EMPTY_STATEMENT")
        with self.sessions.begin() as db:
            _set_tenant_context(db, user)
            account = self._account(db, user, account_id)
            currency = account.currency
        if not currency or not re.fullmatch(r"[A-Z]{3}", currency):
            raise StatementImportError("ACCOUNT_CURRENCY_REQUIRED")

        try:
            if file_format == "pdf" and not content.startswith(b"%PDF-"):
                raise StatementImportError("INVALID_STATEMENT")
            expected = _csv_records(content, currency) if file_format == "csv" else None
            with TemporaryDirectory(prefix="finance-statement-") as directory:
                path = Path(directory) / f"statement.{file_format}"
                path.write_bytes(content)
                statement = parse_statement(path, ai_fallback=False, ai_only=False)
            if not statement.rows or (expected is not None and len(statement.rows) != expected):
                raise StatementImportError("INCOMPLETE_STATEMENT")
            if len(statement.rows) > MAX_STATEMENT_ROWS:
                raise StatementImportError("TOO_MANY_STATEMENT_ROWS")
            if len({make_account_id(row) for row in statement.rows}) != 1:
                raise StatementImportError("MULTIPLE_STATEMENT_ACCOUNTS")
            rows = []
            for row in statement.rows:
                amount = parse_amount(row.amount)
                if not _valid_amount(amount):
                    raise StatementImportError("INVALID_STATEMENT_AMOUNT")
                description = row.description.strip()
                if not description or len(description) > 4096 or "\x00" in description:
                    raise StatementImportError("INVALID_STATEMENT_DESCRIPTION")
                rows.append({
                    "transaction_date": date.fromisoformat(row.transaction_date),
                    "posting_date": date.fromisoformat(row.posting_date) if row.posting_date else None,
                    "description": description, "merchant_name": infer_merchant_name(description)[:256],
                    "amount": amount, "currency": currency,
                })
        except StatementImportError:
            raise
        except Exception:
            # Parser errors can contain uploaded data or temporary paths.
            raise StatementImportError("INVALID_STATEMENT") from None

        digest = sha256(content).hexdigest()
        prefix = f"upload:{digest}:"
        with self.sessions.begin() as db:
            _set_tenant_context(db, user)
            account = self._account(db, user, account_id)
            if account.currency != currency:
                raise StatementImportError("ACCOUNT_CURRENCY_CHANGED", 409)
            if db.bind.dialect.name == "postgresql":
                # Serialize statement uploads within a tenant, including competing account mappings.
                lock = int.from_bytes(sha256(user.user_id.bytes).digest()[:8], "big", signed=True)
                db.execute(text("SELECT pg_advisory_xact_lock(:lock)"), {"lock": lock})
            prior_account = db.scalar(
                select(Transaction.account_id).join(
                    TransactionSource, TransactionSource.transaction_id == Transaction.id
                ).where(Transaction.user_id == user.user_id, TransactionSource.user_id == user.user_id,
                        TransactionSource.source_type == "statement",
                        TransactionSource.source_id.startswith(prefix)).limit(1)
            )
            if prior_account is not None:
                if prior_account != account_id:
                    raise StatementImportError("STATEMENT_ALREADY_MAPPED", 409)
                return StatementImportResult("duplicate", len(rows))
            created, matched = self._write_rows(db, user, account_id, rows, prefix, plaid_only=True)
            return StatementImportResult("imported", len(rows), created, matched)

    @staticmethod
    def _account(db, user, account_id):
        account = db.scalar(select(Account).where(Account.user_id == user.user_id, Account.id == account_id))
        if account is None:
            raise LookupError("Account not found")
        return account

    def import_rows(self, user: AuthenticatedUser, account_id, file_hash: str, rows: list[dict]):
        """Import normalized rows; unique source IDs make retries idempotent.

        Exact single-candidate Plaid overlap attaches statement lineage to that
        transaction. Zero or multiple candidates retain a separate transaction.
        """
        with self.sessions.begin() as db:
            _set_tenant_context(db, user)
            self._account(db, user, account_id)
            created, _ = self._write_rows(db, user, account_id, rows, f"{file_hash}:")
            return created

    @staticmethod
    def _write_rows(db, user, account_id, rows, prefix, *, plaid_only=False):
        created = matched = 0
        source = TransactionSource
        for index, row in enumerate(rows):
            source_id = str(row.get("source_row_id") or f"{prefix}{index}")
            if not plaid_only and db.scalar(select(exists().where(
                source.user_id == user.user_id, source.source_type == "statement", source.source_id == source_id
            ))):
                continue
            amount = Decimal(str(row["amount"]))
            candidates = select(Transaction).where(
                Transaction.user_id == user.user_id, Transaction.account_id == account_id,
                Transaction.transaction_date == row.get("transaction_date"), Transaction.amount == amount,
                Transaction.currency == row.get("currency"), Transaction.pending.is_(False),
                Transaction.removed_at.is_(None),
            )
            tx_sources = exists().where(source.user_id == user.user_id, source.transaction_id == Transaction.id)
            if plaid_only:
                candidates = candidates.where(tx_sources.where(source.source_type == "plaid"))
            desc = _norm(row.get("merchant_name") or row.get("description"))
            matches = [tx for tx in db.scalars(candidates) if desc and _norm(tx.merchant_name or tx.description) == desc]
            tx = matches[0] if len(matches) == 1 else None
            if tx is not None and db.scalar(select(exists().where(
                source.user_id == user.user_id, source.transaction_id == tx.id, source.source_type == "statement"
            ))):
                tx = None
            if tx is None:
                tx = Transaction(
                    id=uuid4(), user_id=user.user_id, account_id=account_id,
                    transaction_date=row.get("transaction_date"), authorized_date=row.get("authorized_date"),
                    posting_date=row.get("posting_date"), description=row["description"],
                    merchant_name=row.get("merchant_name"), amount=amount, currency=row.get("currency"),
                    pending=bool(row.get("pending", False)), category=row.get("category") or "Uncategorized",
                )
                db.add(tx)
                db.flush()
                created += 1
                method = "ambiguous_preserved" if len(matches) > 1 else "statement_source"
                confidence = None
            else:
                matched += 1
                method, confidence = "exact_unique_overlap", Decimal("1.0000")
            db.add(source(id=uuid4(), user_id=user.user_id, transaction_id=tx.id, source_type="statement",
                          source_id=source_id, match_method=method, match_confidence=confidence))
        return created, matched
