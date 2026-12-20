from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth_routes import create_auth_router
from auth.service import AuthError, AuthService
from contracts.platform import SessionRecord, UserRecord
from security.auth import RateLimitHook


class MemoryAuthRepository:
    def __init__(self):
        self.users = {}
        self.sessions = {}

    def create_user(self, email, password_hash):
        if email in self.users:
            raise ValueError("duplicate")
        user = UserRecord(uuid4(), email, "active")
        self.users[email] = (user, password_hash)
        return user

    def get_user_with_password_hash(self, email):
        return self.users.get(email)

    def create_session(self, user_id, session_token_hash, csrf_token_hash, expires_at):
        row = SessionRecord(uuid4(), user_id, expires_at)
        self.sessions[session_token_hash] = [row, csrf_token_hash, None]
        return row

    def get_active_session(self, session_token_hash, now):
        item = self.sessions.get(session_token_hash)
        return item[0] if item and item[2] is None and item[0].expires_at > now else None

    def verify_csrf_token(self, session_token_hash, csrf_token_hash):
        item = self.sessions.get(session_token_hash)
        return bool(item and item[1] == csrf_token_hash and item[2] is None)

    def revoke_session(self, session_token_hash, revoked_at):
        if session_token_hash in self.sessions:
            self.sessions[session_token_hash][2] = revoked_at


@pytest.fixture
def client():
    app = FastAPI()
    repository = MemoryAuthRepository()
    app.state.auth_service = AuthService(repository)
    app.state.auth_rate_limit = RateLimitHook(lambda action, ip: True)
    app.include_router(create_auth_router(secure_cookies=False))
    return TestClient(app), repository


def test_register_login_me_logout_revokes_session(client):
    client, _ = client
    created = client.post("/auth/register", json={"email": "Person@example.com", "password": "very-long-password"})
    assert created.status_code == 201
    assert "user_id" in created.json()
    cookie = client.cookies.get("finance_session")
    assert cookie and len(cookie) > 32
    assert client.get("/auth/me").json()["user_id"] == created.json()["user_id"]
    assert client.cookies.get("finance_csrf")
    csrf = client.cookies.get("finance_csrf")
    assert client.post("/auth/logout", headers={"x-csrf-token": csrf}).json() == {"logged_out": True}
    assert client.get("/auth/me").status_code == 401


def test_requires_csrf_and_rejects_client_user_id(client):
    client, _ = client
    response = client.post("/auth/register", json={"email": "p@example.com", "password": "very-long-password", "user_id": str(uuid4())})
    assert response.status_code == 422
    assert client.post("/auth/register", json={"email": "p@example.com", "password": "very-long-password"}).status_code == 201
    assert client.post("/auth/logout").status_code == 403


def test_csrf_repository_verification_success_failure_and_expiry(client):
    client, repository = client
    assert client.post("/auth/register", json={"email": "csrf@example.com", "password": "very-long-password"}).status_code == 201
    token = client.cookies["finance_session"]
    csrf = client.cookies["finance_csrf"]
    service = client.app.state.auth_service
    assert service.csrf_valid_for_session(token, csrf)
    assert not service.csrf_valid_for_session(token, "wrong-csrf-token")

    token_hash = service._digest(token)
    repository.sessions[token_hash][0] = SessionRecord(
        repository.sessions[token_hash][0].id,
        repository.sessions[token_hash][0].user_id,
        datetime.now(timezone.utc) - timedelta(seconds=1),
    )
    assert not service.csrf_valid_for_session(token, csrf)
    assert client.post("/auth/logout", headers={"x-csrf-token": csrf}).status_code == 401


def test_rate_limiter_missing_fails_closed():
    app = FastAPI()
    app.state.auth_service = AuthService(MemoryAuthRepository())
    app.include_router(create_auth_router(secure_cookies=False))
    response = TestClient(app).post("/auth/register", json={"email": "rl@example.com", "password": "very-long-password"})
    assert response.status_code == 503


def test_login_invalid_credentials_and_duplicate_registration(client):
    client, _ = client
    payload = {"email": "p@example.com", "password": "very-long-password"}
    assert client.post("/auth/register", json=payload).status_code == 201
    assert client.post("/auth/register", json=payload).status_code == 409
    assert client.post("/auth/login", json={**payload, "password": "wrong-password"}).status_code == 401


def test_expired_session_is_not_authenticated():
    repo = MemoryAuthRepository()
    service = AuthService(repo)
    user = repo.create_user("test@example.com", service.hasher.hash("very-long-password"))
    expired_token = "opaque"
    repo.create_session(user.id, service._digest(expired_token), service._digest("csrf"), datetime.now(timezone.utc) - timedelta(seconds=1))
    with pytest.raises(AuthError):
        service.authenticate(expired_token)
