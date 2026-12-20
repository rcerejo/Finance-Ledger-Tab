from __future__ import annotations

from fastapi import FastAPI, Request

from api.auth_routes import create_auth_router
from api.analytics import create_analytics_router
from api.analyst import create_analyst_router
from api.connections import create_connections_router
from api.marts import create_marts_router
from api.statements import create_statements_router
from api.transactions import create_transactions_router
from api.webhooks import create_plaid_webhook_router
from auth.service import AuthService
from contracts.platform import AuthRepository, FinanceRepository, TokenVault
from integration.plaid_local import PlaidConfig, plaid_request
from integration.plaid_service import PlaidPlatformService
from security.auth import RateLimitHook


def create_app(
    *,
    auth_repository: AuthRepository,
    finance_repository: FinanceRepository,
    token_vault: TokenVault,
    plaid_config: PlaidConfig,
    rate_limiter: RateLimitHook,
    plaid_api_call=plaid_request,
    secure_cookies: bool = True,
    statement_importer=None,
    marts_repository=None,
    assistant_store=None,
) -> FastAPI:
    """Build the API from explicitly configured infrastructure; no startup DB writes."""
    if plaid_config.environment != "sandbox":
        raise ValueError("Only Plaid Sandbox is enabled.")
    if rate_limiter.callback is None:
        raise ValueError("A rate limiter must be configured before serving auth routes.")

    app = FastAPI(title="Finance Ledger Lab API", docs_url=None, redoc_url=None)
    auth = AuthService(auth_repository)
    plaid = PlaidPlatformService(plaid_config, finance_repository, token_vault, plaid_api_call)

    def get_finance_repository(request: Request) -> FinanceRepository:
        return request.app.state.finance_repository

    def get_plaid_service(request: Request) -> PlaidPlatformService:
        return request.app.state.plaid_service

    app.state.auth_service = auth
    app.state.auth_rate_limit = rate_limiter
    app.state.finance_repository = finance_repository
    app.state.plaid_service = plaid
    app.include_router(create_auth_router(secure_cookies=secure_cookies))
    app.include_router(create_connections_router(get_plaid_service))
    app.include_router(create_transactions_router(get_finance_repository))
    app.include_router(create_analytics_router(get_finance_repository))
    app.include_router(create_analyst_router(get_finance_repository))
    if assistant_store is not None:
        from api.conversations import create_conversations_router
        app.include_router(create_conversations_router(assistant_store, finance_repository))
    if statement_importer is not None:
        app.include_router(create_statements_router(lambda: statement_importer))
    if marts_repository is not None:
        app.include_router(create_marts_router(marts_repository))
    app.include_router(create_plaid_webhook_router(get_plaid_service))
    return app
