"""Explicit planning actions; conversation proposals have their own approval route."""
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from analytics.conversation import _alias
from analytics.read_only import AnalyticsLimitError, AnalyticsWindow
from contracts.platform import AuthenticatedUser
from security.auth import csrf_authenticated_user


class PlanningInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    currency: str = Field(pattern=r"^[A-Z]{3}$")


class PreferenceInput(PlanningInput):
    id: UUID | None = None
    kind: Literal["budget", "goal"]
    label: str = Field(min_length=1, max_length=200)
    amount: Decimal = Field(gt=0, lt=Decimal("1e18"), max_digits=22, decimal_places=4)
    target_date: date | None = None

    @model_validator(mode="after")
    def check_target(self):
        if self.kind != "goal" and self.target_date is not None:
            raise ValueError("Only goals accept a target date.")
        return self


class ScenarioInput(PlanningInput):
    category: str = Field(min_length=1, max_length=200)
    percent: Decimal | None = Field(default=None, ge=-100, le=10000, decimal_places=4)
    adjustment: Decimal | None = Field(default=None, gt=Decimal("-1e18"), lt=Decimal("1e18"), decimal_places=4)
    start_date: date | None = None
    end_date: date | None = None

    @model_validator(mode="after")
    def check_scenario(self):
        if (self.percent is None) == (self.adjustment is None):
            raise ValueError("Provide exactly one of percent or adjustment.")
        if self.start_date and self.end_date and self.start_date > self.end_date:
            raise ValueError("Start date must not follow end date.")
        return self


class ScenarioResult(BaseModel):
    baseline: Decimal
    adjusted: Decimal
    change: Decimal
    currency: str
    transaction_ids: list[str]


def create_planning_router(store, service):
    router = APIRouter()

    @router.post("/preferences")
    def save_preference(body: PreferenceInput, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        try:
            return store.save_preference(user, **body.model_dump(),
                                         preserve_target_date="target_date" not in body.model_fields_set)
        except LookupError:
            raise HTTPException(404, "Preference not found.") from None
        except ValueError:
            raise HTTPException(409, "A preference with this label and currency already exists.") from None

    @router.delete("/preferences/{id}")
    def delete_preference(id: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        try:
            store.delete_preference(user, id)
        except LookupError:
            raise HTTPException(404, "Preference not found.") from None
        return {"deleted": True}

    @router.post("/scenarios", response_model=ScenarioResult)
    def scenario(body: ScenarioInput, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        try:
            rows = service.spending(user, AnalyticsWindow(body.start_date, body.end_date))
        except AnalyticsLimitError:
            raise HTTPException(422, "Narrow the date range and try again.") from None
        matched = [row for row in rows if row["currency"] == body.currency and _alias(row["category"], body.category)]
        baseline = sum((row["spending"] for row in matched), Decimal(0))
        delta = body.adjustment if body.percent is None else (baseline * body.percent / 100).quantize(
            Decimal("0.0001"), rounding=ROUND_HALF_EVEN)
        adjusted = max(Decimal(0), baseline + delta)
        return ScenarioResult(baseline=baseline, adjusted=adjusted, change=adjusted - baseline,
                              currency=body.currency, transaction_ids=list(dict.fromkeys(
                                  ref for row in matched for ref in row["transaction_ids"])))

    return router
