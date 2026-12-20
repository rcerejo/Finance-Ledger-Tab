from __future__ import annotations

import hashlib
import os
from pathlib import Path
from uuid import uuid4


class FileCiphertextStore:
    """Local Sandbox adapter; files contain ciphertext only and live outside the repo."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory).expanduser().resolve()
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self.directory / (hashlib.sha256(key.encode("utf-8")).hexdigest() + ".bin")

    def put(self, key: str, ciphertext: bytes) -> None:
        if not ciphertext:
            raise ValueError("Ciphertext cannot be empty.")
        target = self._path(key)
        temporary = target.with_name(target.name + "." + uuid4().hex + ".tmp")
        try:
            with temporary.open("xb") as output:
                output.write(ciphertext)
                output.flush()
                os.fsync(output.fileno())
            if os.name != "nt":
                temporary.chmod(0o600)
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, key: str) -> bytes | None:
        try:
            return self._path(key).read_bytes()
        except FileNotFoundError:
            return None

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)
