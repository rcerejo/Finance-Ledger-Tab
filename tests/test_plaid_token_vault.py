from __future__ import annotations

import unittest
from uuid import uuid4

from integration.token_vault import EncryptedTokenVault
from integration.file_ciphertext_store import FileCiphertextStore


class MemoryCiphertextStore:
    def __init__(self) -> None:
        self.values: dict[str, bytes] = {}

    def put(self, key: str, ciphertext: bytes) -> None:
        self.values[key] = ciphertext

    def get(self, key: str) -> bytes | None:
        return self.values.get(key)

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


class EncryptedTokenVaultTests(unittest.TestCase):
    def test_ciphertext_round_trip_and_tenant_binding(self) -> None:
        store = MemoryCiphertextStore()
        vault = EncryptedTokenVault(store, key=b"k" * 32)
        user, connection = uuid4(), uuid4()
        ref = vault.put(user, connection, "sandbox-access-token")
        self.assertNotIn(b"sandbox-access-token", store.values[ref])
        self.assertEqual(vault.get(user, connection, ref), "sandbox-access-token")
        with self.assertRaises(KeyError):
            vault.get(uuid4(), connection, ref)

    def test_tampering_is_detected(self) -> None:
        store = MemoryCiphertextStore()
        vault = EncryptedTokenVault(store, key=b"k" * 32)
        user, connection = uuid4(), uuid4()
        ref = vault.put(user, connection, "sandbox-access-token")
        store.values[ref] = store.values[ref][:-1] + bytes([store.values[ref][-1] ^ 1])
        with self.assertRaisesRegex(RuntimeError, "authenticated"):
            vault.get(user, connection, ref)

    def test_file_ciphertext_store_round_trip_and_delete(self) -> None:
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as directory:
            store = FileCiphertextStore(Path(directory) / "ciphertext")
            store.put("opaque-token-ref", b"synthetic ciphertext")
            self.assertEqual(store.get("opaque-token-ref"), b"synthetic ciphertext")
            self.assertIsNone(store.get("different-ref"))
            store.delete("opaque-token-ref")
            self.assertIsNone(store.get("opaque-token-ref"))


if __name__ == "__main__":
    unittest.main()
