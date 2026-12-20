from __future__ import annotations

from datetime import datetime, timezone
import secrets

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field

from auth.service import AuthError, AuthService
from contracts.platform import AuthenticatedUser
from security.auth import auth_service, authenticated_user, rate_limit


class Credentials(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=1024)


def create_auth_router(*, secure_cookies: bool = True) -> APIRouter:
    router = APIRouter(prefix="/auth", tags=["authentication"])

    def set_session(response: Response, session_token: str, csrf_token: str, expires_at: datetime) -> None:
        max_age = max(0, int((expires_at - datetime.now(timezone.utc)).total_seconds()))
        response.set_cookie("finance_session", session_token, max_age=max_age, httponly=True,
                            secure=secure_cookies, samesite="lax", path="/")
        response.set_cookie("finance_csrf", csrf_token, max_age=max_age, httponly=False,
                            secure=secure_cookies, samesite="lax", path="/")

    def csrf_check(request: Request, service: AuthService) -> None:
        session = request.cookies.get("finance_session")
        csrf_cookie = request.cookies.get("finance_csrf")
        csrf_header = request.headers.get("x-csrf-token")
        if not (session and csrf_cookie and csrf_header and secrets.compare_digest(csrf_cookie, csrf_header)
                and service.csrf_valid_for_session(session, csrf_header)):
            raise HTTPException(403, "CSRF validation failed")

    @router.post("/register", status_code=201, dependencies=[Depends(rate_limit("register"))])
    def register(body: Credentials, response: Response, service: AuthService = Depends(auth_service)):
        try:
            user, token, csrf, session = service.register(body.email, body.password)
        except AuthError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        set_session(response, token, csrf, session.expires_at)
        return {"user_id": str(user.id), "email": user.email}

    @router.post("/login", dependencies=[Depends(rate_limit("login"))])
    def login(body: Credentials, response: Response, service: AuthService = Depends(auth_service)):
        try:
            user, token, csrf, session = service.login(body.email, body.password)
        except AuthError as exc:
            raise HTTPException(exc.status_code, str(exc)) from exc
        set_session(response, token, csrf, session.expires_at)
        return {"user_id": str(user.id), "email": user.email}

    @router.get("/me")
    def me(user: AuthenticatedUser = Depends(authenticated_user)):
        return {"user_id": str(user.user_id)}

    @router.post("/logout", dependencies=[Depends(rate_limit("logout"))])
    def logout(request: Request, response: Response, service: AuthService = Depends(auth_service),
               user: AuthenticatedUser = Depends(authenticated_user)):
        csrf_check(request, service)
        token = request.cookies["finance_session"]
        service.logout(token)
        response.delete_cookie("finance_session", path="/", secure=secure_cookies,
                               httponly=True, samesite="lax")
        response.delete_cookie("finance_csrf", path="/", secure=secure_cookies, samesite="lax")
        return {"logged_out": True}

    return router
