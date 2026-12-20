from datetime import date
from decimal import Decimal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from analytics.conversation import _alias, run_turn
from analytics.local_intent import health
from analytics.read_only import AnalyticsLimitError, AnalyticsWindow, ReadOnlyAnalytics
from api.analyst import Question
from api.planning import create_planning_router
from contracts.platform import AuthenticatedUser
from security.auth import authenticated_user, csrf_authenticated_user


class NewConversation(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=120)


def create_conversations_router(store, repository):
    router = APIRouter(prefix="/api/analyst")
    service = ReadOnlyAnalytics(repository)
    router.include_router(create_planning_router(store, service))

    def persisted(operation, *args):
        try:
            return operation(*args)
        except LookupError:
            raise HTTPException(404, "Conversation or proposal not found.") from None
        except ValueError:
            raise HTTPException(409, "The conversation changed or the proposal is no longer available.") from None

    @router.get("/model-health")
    def model_health(user: AuthenticatedUser = Depends(authenticated_user)):
        return health()

    @router.get("/conversations")
    def list_conversations(user: AuthenticatedUser = Depends(authenticated_user)):
        return {"conversations": store.list(user)}

    @router.post("/conversations", status_code=201)
    def create(body: NewConversation, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        return persisted(store.create, user, body.title)

    @router.get("/conversations/{identifier}")
    def read(identifier: UUID, user: AuthenticatedUser = Depends(authenticated_user)):
        record = persisted(store.read, user, identifier)
        return {k: record[k] for k in ("id", "title", "revision", "messages", "created_at", "updated_at")}

    @router.delete("/conversations/{identifier}")
    def delete(identifier: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        persisted(store.delete, user, identifier)
        return {"deleted": True}

    @router.post("/conversations/{identifier}/turns")
    def send(identifier: UUID, body: Question, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        if not body.question.strip() or (body.start_date and body.end_date and body.start_date > body.end_date):
            raise HTTPException(422, "Provide a question and a valid date range.")
        record = persisted(store.read, user, identifier)
        try:
            result, checkpoint = run_turn(service, user, body.question.strip(),
                                            AnalyticsWindow(body.start_date, body.end_date), record["context"])
        except AnalyticsLimitError:
            raise HTTPException(422, "Narrow the date range and try again.") from None
        proposal = result.get("proposal")
        if proposal and proposal["kind"] == "saved":
            if not any(item["kind"] == "goal" and item["currency"] == proposal["currency"]
                       and item["label"].casefold() == proposal["label"].casefold()
                       for item in store.list_preferences(user)):
                result = {"answer": "Create a savings goal with that label and currency before recording progress.",
                          "transaction_ids": []}
        persisted(store.append, user, identifier, record["revision"], body.question.strip(), result, checkpoint)
        return result

    @router.post("/conversations/{identifier}/proposals/{proposal_id}/confirm")
    def confirm(identifier: UUID, proposal_id: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user)):
        return persisted(store.confirm, user, identifier, proposal_id)

    @router.get("/preferences")
    def preferences(user: AuthenticatedUser = Depends(authenticated_user)):
        items = [dict(item) for item in store.list_preferences(user)]
        saved_by_label = {(item["label"].casefold(), item["currency"]): Decimal(item["amount"])
                          for item in reversed(items) if item["kind"] == "saved"}
        items = [item for item in items if item["kind"] != "saved"]
        today = date.today()
        if any(item["kind"] == "budget" for item in items):
            try:
                activity = service.spending(user, AnalyticsWindow(today.replace(day=1), today))
            except AnalyticsLimitError:
                activity = None
        else:
            activity = []
        for item in items:
            if item["kind"] == "goal":
                saved = saved_by_label.get((item["label"].casefold(), item["currency"]))
                item["progress"] = ({"status": "not_tracked", "note": "No progress reported."} if saved is None else
                                    {"status": "self_reported", "saved": str(saved),
                                     "remaining": str(max(Decimal(0), Decimal(item["amount"]) - saved)),
                                     "note": "User-reported savings; no funds moved."})
                continue
            if activity is None:
                item["progress"] = {"status": "unavailable"}
                continue
            matched = [row for row in activity if row["currency"] == item["currency"]
                       and _alias(row["category"], item["label"])]
            spent = sum((row["spending"] for row in matched), Decimal(0))
            item["progress"] = {"month": today.isoformat()[:7], "as_of": today.isoformat(), "spent": str(spent),
                                "remaining": str(Decimal(item["amount"]) - spent),
                                "status": "observed" if matched else "no_matching_records",
                                "note": "Posted imported outflows only; statement coverage may be incomplete.",
                                "transaction_ids": [ref for row in matched for ref in row["transaction_ids"]]}
        return {"preferences": items}

    return router
