"""Authenticated encryption adapter for tenant-scoped Plaid tokens.

The backing store must be a secret provider or protected database adapter. Only
ciphertext is passed to it; the encryption key is supplied at runtime.
"""
from __future__ import annotations

import base64
import hashlib
import os
from typing import Protocol
from uuid import UUID

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class CiphertextStore(Protocol):
    def put(self, key: str, ciphertext: bytes) -> None: ...
    def get(self, key: str) -> bytes | None: ...
    def delete(self, key: str) -> None: ...


class EncryptedTokenVault:
    """TokenVault implementation; no plaintext fallback or key persistence."""

    def __init__(self, store: CiphertextStore, key: bytes | None = None) -> None:
        self._store = store
        self._key = key if key is not None else self._runtime_key()
        if len(self._key) not in (16, 24, 32):
            raise ValueError("PLAID_TOKEN_VAULT_KEY must decode to 16, 24, or 32 bytes.")
        self._cipher = AESGCM(self._key)

    @staticmethod
    def _runtime_key() -> bytes:
        value = os.environ.get("PLAID_TOKEN_VAULT_KEY", "")
        if not value:
            raise RuntimeError("Token vault key is not configured in the runtime environment.")
        try:
            key = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        except Exception as exc:
            raise RuntimeError("Token vault key is malformed.") from exc
        return key

    @staticmethod
    def _aad(user_id: UUID, connection_id: UUID, token_ref: str) -> bytes:
        return f"{user_id}:{connection_id}:{token_ref}".encode("ascii")

    @staticmethod
    def _reference(user_id: UUID, connection_id: UUID) -> str:
        digest = hashlib.sha256(f"{user_id}:{connection_id}".encode("ascii")).hexdigest()
        return f"plaid-token:{digest}"

    def put(self, user_id: UUID, connection_id: UUID, access_token: str) -> str:
        if not access_token:
            raise ValueError("Cannot store an empty access token.")
        reference = self._reference(user_id, connection_id)
        nonce = os.urandom(12)
        encrypted = nonce + self._cipher.encrypt(
            nonce, access_token.encode("utf-8"), self._aad(user_id, connection_id, reference)
        )
        self._store.put(reference, encrypted)
        return reference

    def get(self, user_id: UUID, connection_id: UUID, token_ref: str) -> str:
        expected = self._reference(user_id, connection_id)
        if token_ref != expected:
            raise KeyError("Token reference does not belong to this user and connection.")
        encrypted = self._store.get(token_ref)
        if not encrypted or len(encrypted) < 29:
            raise KeyError("Token reference is unavailable.")
        nonce, ciphertext = encrypted[:12], encrypted[12:]
        try:
            return self._cipher.decrypt(
                nonce, ciphertext, self._aad(user_id, connection_id, token_ref)
            ).decode("utf-8")
        except Exception as exc:
            raise RuntimeError("Encrypted token could not be authenticated.") from exc

    def delete(self, user_id: UUID, connection_id: UUID, token_ref: str) -> None:
        if token_ref != self._reference(user_id, connection_id):
            raise KeyError("Token reference does not belong to this user and connection.")
        self._store.delete(token_ref)
