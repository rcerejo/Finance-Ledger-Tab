from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from contracts.platform import AuthenticatedUser, TransactionFilter, TransactionSort, TransactionView
from security.auth import authenticated_user


def _serialize(row: TransactionView) -> dict:
    return {
        "id": str(row.id),
        "account_id": str(row.account_id),
        "transaction_date": row.transaction_date,
        "authorized_date": row.authorized_date,
        "posting_date": row.posting_date,
        "description": row.description,
        "merchant_name": row.merchant_name,
        "amount": row.amount,
        "currency": row.currency,
        "pending": row.pending,
        "category": row.category,
        "source_references": list(row.source_references),
    }


def create_transactions_router(repository_dependency) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["transactions"])

    @router.get("/transactions")
    def transactions(
        start_date: date | None = None,
        end_date: date | None = None,
        account_id: UUID | None = None,
        category: str | None = Query(default=None, max_length=128),
        include_pending: bool = True,
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0, le=1_000_000),
        q: str | None = Query(default=None, max_length=256),
        merchant: str | None = Query(default=None, max_length=256),
        min_amount: Decimal | None = Query(default=None, max_digits=18, decimal_places=4),
        max_amount: Decimal | None = Query(default=None, max_digits=18, decimal_places=4),
        status: Literal["all", "posted", "pending"] = Query(
            default="all", description="Posted or pending takes precedence over include_pending.",
        ),
        sort: TransactionSort = "transaction_date",
        direction: Literal["asc", "desc"] = "desc",
        user: AuthenticatedUser = Depends(authenticated_user),
        repository=Depends(repository_dependency),
    ):
        if start_date and end_date and start_date > end_date:
            raise HTTPException(422, "start_date must not be after end_date")
        if min_amount is not None and max_amount is not None and min_amount > max_amount:
            raise HTTPException(422, "min_amount must not exceed max_amount")
        if any(value and "\x00" in value for value in (q, merchant, category)):
            raise HTTPException(422, "Text filters must not contain a null character")
        rows = repository.list_transactions(
            user,
            TransactionFilter(
                start_date=start_date, end_date=end_date, account_id=account_id,
                category=category, include_pending=include_pending, limit=limit, offset=offset,
                q=(q or "").strip() or None,
                merchant=(merchant or "").strip() or None,
                min_amount=min_amount, max_amount=max_amount,
                status=status, sort=sort, direction=direction,
            ),
        )
        return {"transactions": [_serialize(row) for row in rows]}

    @router.get("/transactions/{transaction_id}")
    def transaction(
        transaction_id: UUID,
        user: AuthenticatedUser = Depends(authenticated_user),
        repository=Depends(repository_dependency),
    ):
        row = repository.get_transaction(user, transaction_id)
        if row is None:
            raise HTTPException(404, "Transaction not found")
        return {"transaction": _serialize(row)}

    return router
