from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from contracts.platform import AuthenticatedUser
from integration.plaid_service import PlaidPlatformService, PlaidServiceError
from security.auth import authenticated_user, csrf_authenticated_user


class ExchangeBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    public_token: str = Field(min_length=1, max_length=4096)
    institution_id: str | None = Field(default=None, max_length=128)
    institution_name: str = Field(default="Financial institution", max_length=120)


class StatementAccountBody(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=120)
    currency: str = Field(pattern=r"^[A-Z]{3}$")


def _raise(exc: PlaidServiceError) -> None:
    raise HTTPException(exc.status_code, detail={"code": exc.code}) from exc


def create_connections_router(service_dependency) -> APIRouter:
    router = APIRouter(prefix="/api", tags=["financial connections"])

    @router.post("/connections/link-token")
    def link_token(user: AuthenticatedUser = Depends(csrf_authenticated_user),
                   service: PlaidPlatformService = Depends(service_dependency)):
        try:
            return {"link_token": service.create_link_token(user)}
        except PlaidServiceError as exc:
            _raise(exc)

    @router.post("/connections/exchange", status_code=201)
    def exchange(body: ExchangeBody, user: AuthenticatedUser = Depends(csrf_authenticated_user),
                 service: PlaidPlatformService = Depends(service_dependency)):
        try:
            connection = service.exchange(user, body.public_token, body.institution_id, body.institution_name)
            return {"connection": connection, "sync": {"status": "not_started"}}
        except PlaidServiceError as exc:
            _raise(exc)

    @router.get("/connections")
    def connections(user: AuthenticatedUser = Depends(authenticated_user),
                    service: PlaidPlatformService = Depends(service_dependency)):
        return {"connections": [{"id": str(c.id), "institution_name": c.institution_name,
                 "status": c.status.value, "last_successful_sync_at": c.last_successful_sync_at,
                 "last_error_code": c.last_error_code}
                for c in service.repo.list_connections(user)]}

    @router.post("/connections/{connection_id}/update-link-token")
    def update_link_token(connection_id: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user),
                          service: PlaidPlatformService = Depends(service_dependency)):
        try:
            return {"link_token": service.create_link_token(user, connection_id)}
        except PlaidServiceError as exc:
            _raise(exc)

    @router.post("/connections/{connection_id}/update-complete")
    def update_complete(connection_id: UUID,
                        user: AuthenticatedUser = Depends(csrf_authenticated_user),
                        service: PlaidPlatformService = Depends(service_dependency)):
        try:
            return {"status": "connected", "sync": service.complete_update(user, connection_id)}
        except PlaidServiceError as exc:
            _raise(exc)

    @router.get("/accounts")
    def accounts(user: AuthenticatedUser = Depends(authenticated_user),
                 service: PlaidPlatformService = Depends(service_dependency)):
        return {"accounts": [{"id": str(a.id), "connection_id": str(a.connection_id) if a.connection_id else None,
                 "display_name": a.display_name, "mask": a.mask, "type": a.account_type,
                 "subtype": a.account_subtype, "currency": a.currency,
                 "current_balance": a.current_balance, "available_balance": a.available_balance,
                 "balance_as_of": a.balance_as_of}
                for a in service.repo.list_accounts(user)]}

    @router.post("/accounts/statement", status_code=201)
    def add_statement_account(body: StatementAccountBody,
                              user: AuthenticatedUser = Depends(csrf_authenticated_user),
                              service: PlaidPlatformService = Depends(service_dependency)):
        account = service.repo.create_statement_account(user, body.name, body.currency)
        return {"account_id": str(account.id)}

    @router.post("/connections/{connection_id}/accounts/refresh")
    def refresh_accounts(connection_id: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user),
                         service: PlaidPlatformService = Depends(service_dependency)):
        try:
            service.refresh_accounts(user, connection_id)
            return {"status": "refreshed"}
        except PlaidServiceError as exc:
            _raise(exc)

    @router.post("/connections/{connection_id}/sync")
    def sync(connection_id: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user),
             service: PlaidPlatformService = Depends(service_dependency)):
        try:
            return service.sync(user, connection_id)
        except PlaidServiceError as exc:
            _raise(exc)

    @router.delete("/connections/{connection_id}")
    def disconnect(connection_id: UUID, user: AuthenticatedUser = Depends(csrf_authenticated_user),
                    service: PlaidPlatformService = Depends(service_dependency)):
        try:
            service.disconnect(user, connection_id)
            return {"disconnected": True, "local_data_retained": True}
        except PlaidServiceError as exc:
            _raise(exc)

    return router
