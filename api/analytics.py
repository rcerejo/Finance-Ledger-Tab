from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder

from analytics.read_only import AnalyticsLimitError, AnalyticsWindow, ReadOnlyAnalytics
from contracts.platform import AuthenticatedUser
from security.auth import authenticated_user


def create_analytics_router(repository_dependency) -> APIRouter:
    router = APIRouter(prefix="/api/analytics", tags=["read-only analytics"])

    def get_analytics(repository=Depends(repository_dependency)) -> ReadOnlyAnalytics:
        return ReadOnlyAnalytics(repository)

    def window(start_date: date | None, end_date: date | None, include_pending: bool) -> AnalyticsWindow:
        if start_date and end_date and start_date > end_date:
            raise HTTPException(422, "start_date must not be after end_date")
        return AnalyticsWindow(start_date, end_date, include_pending)

    def bounded(call):
        try:
            return jsonable_encoder(call(), custom_encoder={Decimal: lambda value: format(value, "f")})
        except AnalyticsLimitError as exc:
            raise HTTPException(422, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @router.get("/spending")
    def spending(start_date: date | None = None, end_date: date | None = None,
                 include_pending: bool = False,
                 user: AuthenticatedUser = Depends(authenticated_user),
                 service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, include_pending)
        return {"items": bounded(lambda: service.spending(user, selected))}

    @router.get("/trends")
    def trends(start_date: date | None = None, end_date: date | None = None,
               include_pending: bool = False,
               user: AuthenticatedUser = Depends(authenticated_user),
               service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, include_pending)
        return {"months": bounded(lambda: service.trends(user, selected))}

    @router.get("/recurring")
    def recurring(start_date: date | None = None, end_date: date | None = None,
                  user: AuthenticatedUser = Depends(authenticated_user),
                  service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, False)
        return {"candidates": bounded(lambda: service.recurring_candidates(user, selected))}

    @router.get("/unusual-spending")
    def unusual_spending(start_date: date | None = None, end_date: date | None = None,
                         user: AuthenticatedUser = Depends(authenticated_user),
                         service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, False)
        return {"anomalies": bounded(lambda: service.unusual_spending(user, selected))}

    @router.get("/cash-flow")
    def cash_flow(start_date: date | None = None, end_date: date | None = None,
                  include_pending: bool = False,
                  user: AuthenticatedUser = Depends(authenticated_user),
                  service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, include_pending)
        return {"months": bounded(lambda: service.cash_flow(user, selected))}

    @router.get("/balances")
    def balances(user: AuthenticatedUser = Depends(authenticated_user),
                 service: ReadOnlyAnalytics = Depends(get_analytics)):
        return {"accounts": bounded(lambda: service.balances(user))}

    @router.get("/largest-purchases")
    def largest_purchases(start_date: date | None = None, end_date: date | None = None,
                          include_pending: bool = False, limit: int = Query(10, ge=1, le=50),
                          user: AuthenticatedUser = Depends(authenticated_user),
                          service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, include_pending)
        return {"purchases": bounded(lambda: service.largest_purchases(user, selected, limit=limit))}

    @router.get("/spending-drivers")
    def spending_drivers(start_date: date | None = None, end_date: date | None = None,
                         user: AuthenticatedUser = Depends(authenticated_user),
                         service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, False)
        return {"drivers": bounded(lambda: service.spending_drivers(user, selected))}

    @router.get("/cash-flow-baseline")
    def cash_flow_baseline(start_date: date | None = None, end_date: date | None = None,
                           user: AuthenticatedUser = Depends(authenticated_user),
                           service: ReadOnlyAnalytics = Depends(get_analytics)):
        selected = window(start_date, end_date, False)
        return {"forecasts": bounded(lambda: service.cash_flow_baseline(user, selected))}

    return router
