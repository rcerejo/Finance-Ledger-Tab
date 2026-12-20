"""Auth boundary tests: tenant identity always comes from the server session."""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.auth_routes import create_auth_router
from auth.service import AuthService
from security.auth import RateLimitHook
from tests.test_auth import MemoryAuthRepository


def test_two_users_receive_independent_server_derived_identities():
    app = FastAPI()
    app.state.auth_service = AuthService(MemoryAuthRepository())
    app.state.auth_rate_limit = RateLimitHook(lambda action, ip: True)
    app.include_router(create_auth_router(secure_cookies=False))
    user_a, user_b = TestClient(app), TestClient(app)
    pa = {"email": "a@example.com", "password": "very-long-password-A"}
    pb = {"email": "b@example.com", "password": "very-long-password-B"}
    assert user_a.post("/auth/register", json=pa).status_code == 201
    assert user_b.post("/auth/register", json=pb).status_code == 201
    id_a = user_a.get("/auth/me").json()["user_id"]
    id_b = user_b.get("/auth/me").json()["user_id"]
    assert id_a != id_b
    assert user_a.get("/auth/me", params={"user_id": id_b}).json()["user_id"] == id_a
    assert user_b.get("/auth/me", params={"user_id": id_a}).json()["user_id"] == id_b
