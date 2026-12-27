"""Where a hosted Index keeps its keys: one encrypted file, because a server has no OS credential store.

The secret that opens it is never written to disk, so a copy of the disk doesn't give the keys away. It can't protect
them from someone who controls the machine while Index runs.
"""

import ctypes
import json
import os
import sys
from pathlib import Path
from threading import Lock

import keyring
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from keyring.backend import KeyringBackend
from keyring.errors import KeyringError, PasswordDeleteError

NONCE = 12  # bytes


class FileKeyring(KeyringBackend):
    priority = 0  # never picked by itself, only by `install`

    def __init__(self, path: Path, secret: str):
        super().__init__()
        if len(secret) < 32:
            raise ValueError("The secret for the key file must have at least 32 characters")
        self.path, self.lock = path, Lock()
        self.cipher = AESGCM(HKDF(SHA256(), 32, None, b"index keys").derive(secret.encode()))
        self._load()  # a wrong secret must stop the start, not surface later

    def _load(self) -> dict[str, str]:
        try:
            data = self.path.read_bytes()
        except FileNotFoundError:
            return {}
        except OSError as e:
            raise KeyringError(f"The key file can't be read: {e.strerror}") from e
        try:
            return json.loads(self.cipher.decrypt(data[:NONCE], data[NONCE:], None))
        except (InvalidTag, ValueError) as e:
            raise KeyringError("The key file is damaged, or INDEX_SECRET_KEY isn't the one it was made with") from e

    def _save(self, keys: dict[str, str]) -> None:
        nonce = os.urandom(NONCE)
        new = self.path.with_name(self.path.name + ".new")
        try:
            new.unlink(missing_ok=True)
            with os.fdopen(os.open(new, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                f.write(nonce + self.cipher.encrypt(nonce, json.dumps(keys).encode(), None))
                f.flush()
                os.fsync(f.fileno())
            new.replace(self.path)  # all or nothing, so being stopped here loses no keys
        except OSError as e:
            raise KeyringError(f"The key file can't be written: {e.strerror}") from e

    def get_password(self, service: str, username: str) -> str | None:
        with self.lock:
            return self._load().get(f"{service}:{username}")

    def set_password(self, service: str, username: str, password: str) -> None:
        with self.lock:
            self._save({**self._load(), f"{service}:{username}": password})

    def delete_password(self, service: str, username: str) -> None:
        with self.lock:
            keys = self._load()
            if keys.pop(f"{service}:{username}", None) is None:
                raise PasswordDeleteError("There is no such key")
            self._save(keys)


def hide_memory() -> None:
    """Keeps other programs of this user, such as an agent's commands, out of this process's memory and the environment
    it was started with, which Linux still shows after os.environ is changed. Root can always look."""
    if sys.platform == "linux":
        ctypes.CDLL(None).prctl(4, 0, 0, 0, 0)  # PR_SET_DUMPABLE


def install(path: Path, secret: str) -> None:
    hide_memory()
    keyring.set_keyring(FileKeyring(path, secret))
