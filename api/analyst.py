from datetime import date

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from analytics.analyst import ask
from analytics.read_only import AnalyticsLimitError, AnalyticsWindow, ReadOnlyAnalytics
from contracts.platform import AuthenticatedUser
from security.auth import csrf_authenticated_user


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    start_date: date | None = None
    end_date: date | None = None


def create_analyst_router(repository_dependency):
    router = APIRouter(prefix="/api/analyst")

    @router.post("/ask")
    def answer(body: Question, scope: AuthenticatedUser = Depends(csrf_authenticated_user),
               repository=Depends(repository_dependency)):
        if body.start_date and body.end_date and body.start_date > body.end_date:
            raise HTTPException(422, "Start date must not be after end date.")
        try:
            window = AnalyticsWindow(start_date=body.start_date, end_date=body.end_date)
            return ask(ReadOnlyAnalytics(repository), scope, body.question, window)
        except AnalyticsLimitError:
            raise HTTPException(422, "Narrow the date range and try again.") from None

    return router
