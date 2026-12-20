from __future__ import annotations

import secrets
from typing import Callable

from fastapi import Depends, HTTPException, Request

from auth.service import AuthError, AuthService
from contracts.platform import AuthenticatedUser


def auth_service(request: Request) -> AuthService:
    service = getattr(request.app.state, "auth_service", None)
    if service is None:
        raise HTTPException(503, "Authentication is not configured")
    return service


def authenticated_user(request: Request, service: AuthService = Depends(auth_service)) -> AuthenticatedUser:
    try:
        return service.authenticate(request.cookies.get("finance_session"))
    except AuthError as exc:
        raise HTTPException(exc.status_code, str(exc)) from exc


def csrf_authenticated_user(
    request: Request,
    user: AuthenticatedUser = Depends(authenticated_user),
    service: AuthService = Depends(auth_service),
) -> AuthenticatedUser:
    session = request.cookies.get("finance_session")
    csrf_cookie = request.cookies.get("finance_csrf")
    csrf_header = request.headers.get("x-csrf-token")
    if not (session and csrf_cookie and csrf_header
            and secrets.compare_digest(csrf_cookie, csrf_header)
            and service.csrf_valid_for_session(session, csrf_header)):
        raise HTTPException(403, "CSRF validation failed")
    return user


AuthenticatedUserDependency = Depends(authenticated_user)


class RateLimitHook:
    """Injectable hook; production composition must supply a shared limiter."""

    def __init__(self, callback: Callable[[str, str], bool] | None = None):
        self.callback = callback

    def check(self, request: Request, action: str) -> None:
        if self.callback is None:
            raise HTTPException(503, "Rate limiting is not configured")
        if not self.callback(action, request.client.host if request.client else "unknown"):
            raise HTTPException(429, "Too many requests")


def rate_limit(action: str):
    def dependency(request: Request) -> None:
        hook = getattr(request.app.state, "auth_rate_limit", None)
        if hook is None:
            raise HTTPException(503, "Rate limiting is not configured")
        hook.check(request, action)
    return dependency
