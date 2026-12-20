from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError, VerifyMismatchError

from contracts.platform import AuthenticatedUser, AuthRepository, SessionRecord, UserRecord


class AuthError(Exception):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


class AuthService:
    def __init__(self, repository: AuthRepository, *, session_hours: int = 12):
        self.repository = repository
        self.session_hours = session_hours
        self.hasher = PasswordHasher()

    @staticmethod
    def _digest(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def normalize_email(email: str) -> str:
        normalized = email.strip().casefold()
        if len(normalized) > 254 or normalized.count("@") != 1:
            raise AuthError("Invalid email or password")
        local, domain = normalized.split("@")
        if not local or not domain or "." not in domain or any(c.isspace() for c in normalized):
            raise AuthError("Invalid email or password")
        return normalized

    @staticmethod
    def validate_password(password: str) -> None:
        if len(password) < 12 or len(password) > 1024:
            raise AuthError("Password must be between 12 and 1024 characters")

    def register(self, email: str, password: str) -> tuple[UserRecord, str, str, SessionRecord]:
        email = self.normalize_email(email)
        self.validate_password(password)
        try:
            user = self.repository.create_user(email, self.hasher.hash(password))
        except (ValueError, KeyError) as exc:
            raise AuthError("An account with this email may already exist", 409) from exc
        return (user, *self._new_session(user.id))

    def login(self, email: str, password: str) -> tuple[UserRecord, str, str, SessionRecord]:
        try:
            email = self.normalize_email(email)
        except AuthError:
            email = "invalid@invalid.invalid"
        row = self.repository.get_user_with_password_hash(email)
        if row is None:
            raise AuthError("Invalid email or password", 401)
        user, password_hash = row
        try:
            valid = self.hasher.verify(password_hash, password)
        except (VerifyMismatchError, VerificationError):
            valid = False
        if not valid or user.status != "active":
            raise AuthError("Invalid email or password", 401)
        return (user, *self._new_session(user.id))

    def _new_session(self, user_id: UUID) -> tuple[str, str, SessionRecord]:
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        expires = datetime.now(timezone.utc) + timedelta(hours=self.session_hours)
        session = self.repository.create_session(user_id, self._digest(token), self._digest(csrf), expires)
        return token, csrf, session

    def authenticate(self, token: str | None) -> AuthenticatedUser:
        if not token or len(token) > 256:
            raise AuthError("Authentication required", 401)
        session = self.repository.get_active_session(self._digest(token), datetime.now(timezone.utc))
        if session is None or session.expires_at <= datetime.now(timezone.utc):
            raise AuthError("Authentication required", 401)
        return AuthenticatedUser(user_id=session.user_id, session_id=session.id)

    def csrf_valid_for_session(self, token: str, csrf: str) -> bool:
        now = datetime.now(timezone.utc)
        token_hash, csrf_hash = self._digest(token), self._digest(csrf)
        session = self.repository.get_active_session(token_hash, now)
        return bool(
            session
            and session.expires_at > now
            and self.repository.verify_csrf_token(token_hash, csrf_hash)
        )

    def logout(self, token: str) -> None:
        self.repository.revoke_session(self._digest(token), datetime.now(timezone.utc))

