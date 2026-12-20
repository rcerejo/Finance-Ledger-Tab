from datetime import date
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from contracts.platform import AuthenticatedUser
from security.auth import authenticated_user


def create_marts_router(repository):
    router = APIRouter(prefix="/api/analytics")

    @router.get("/mart")
    def mart(rollup: Literal["month", "category", "merchant"] = "month",
             start_date: date | None = None, end_date: date | None = None,
             user: AuthenticatedUser = Depends(authenticated_user)):
        if start_date and end_date and start_date > end_date:
            raise HTTPException(422, "Start date must not be after end date.")
        # dbt views are security_invoker; this API role still needs tenant RLS context.
        try:
            with repository.sessions() as db:
                repository._tenant(db, user)
                result = db.execute(text("""
                    SELECT currency, month_start, rollup_value, transaction_count,
                           outflow::text AS outflow, inflow::text AS inflow,
                           net_cash_flow::text AS net_cash_flow, latest_transaction_update_at
                    FROM finance_analytics.tenant_cash_flow
                    WHERE user_id = :owner AND rollup_type = :rollup
                      AND (CAST(:start AS date) IS NULL OR month_start >= date_trunc('month', CAST(:start AS timestamp)))
                      AND (CAST(:end AS date) IS NULL OR month_start <= date_trunc('month', CAST(:end AS timestamp)))
                    ORDER BY month_start DESC NULLS LAST, currency, rollup_value
                    LIMIT 501
                """), {"owner": user.user_id, "rollup": rollup, "start": start_date, "end": end_date})
                rows = [dict(row) for row in result.mappings()]
        except SQLAlchemyError:
            raise HTTPException(503, "The PostgreSQL dbt marts are unavailable.") from None
        if len(rows) > 500:
            raise HTTPException(422, "Narrow the date range and try again.")
        return {"rows": rows}

    return router
