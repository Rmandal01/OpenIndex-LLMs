"""The gateway's secrets, the password check and the session cookie.

Run `python auth.py` to make a new password and all secrets. It prints them once and stores nothing.
"""

import base64
import hashlib
import hmac
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from urllib.parse import urlsplit

from cloud import Cloud

COOKIE = "__Host-index"  # browsers accept this prefix only from this exact host, over HTTPS
SESSION = 14 * 24 * 3600
TRIES, WINDOW = 5, 15 * 60  # wrong passwords per address, and for how many seconds they count
SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 2**26}


class ConfigError(Exception):
    """The gateway isn't set up safely, so it must refuse everything."""


def _secret() -> str:
    return field(repr=False)


@dataclass(frozen=True)
class Config:
    origin: str  # the public address, such as https://index.example.com
    password_hash: str = _secret()
    cookie_key: str = _secret()  # signs the session cookie
    token_key: str = _secret()  # Index's access token is derived from it at every start
    secret_key: str = _secret()  # opens Index's file with API keys; must stay the same between starts
    cron_secret: str = _secret()

    @classmethod
    def read(cls, env: Mapping[str, str]) -> "Config":
        names = ("INDEX_ORIGIN", "INDEX_PASSWORD_HASH", "INDEX_COOKIE_KEY", "INDEX_TOKEN_KEY", "INDEX_SECRET_KEY", "CRON_SECRET")
        values = {n: env.get(n, "").strip() for n in names}
        for name in names[2:]:
            if len(values[name]) < 32:
                raise ConfigError(f"{name} is missing or shorter than 32 characters")
        if len({values[n] for n in names[1:]}) < len(names) - 1:
            raise ConfigError("Every secret must be different")
        url = urlsplit(values["INDEX_ORIGIN"])
        if url.scheme != "https" or not url.hostname or values["INDEX_ORIGIN"] != f"https://{url.netloc}" or "@" in url.netloc:
            raise ConfigError("INDEX_ORIGIN must look like https://index.example.com")
        config = cls(**dict(zip([f.name for f in fields(cls)], values.values(), strict=True)))
        try:
            matches("", config.password_hash)
        except ValueError as e:
            raise ConfigError("INDEX_PASSWORD_HASH is missing or not one that auth.py made") from e
        return config

    @property
    def host(self) -> str:
        return urlsplit(self.origin).netloc


def hashed(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    key = hashlib.scrypt(password.encode("utf-8", "replace"), salt=salt, **SCRYPT)
    return f"scrypt:{base64.b64encode(salt).decode()}:{base64.b64encode(key).decode()}"


def matches(password: str, stored: str) -> bool:
    kind, salt, _ = stored.split(":")
    if kind != "scrypt" or len(raw := base64.b64decode(salt, validate=True)) < 16:
        raise ValueError("not a hash from auth.py")
    return hmac.compare_digest(hashed(password, raw).encode(), stored.encode())


def _sign(config: Config, text: str) -> str:
    # The password is part of it, so changing the password ends every session.
    return hmac.new(config.cookie_key.encode(), f"{text}|{config.password_hash}".encode(), hashlib.sha256).hexdigest()


def session(config: Config) -> str:
    ends = str(int(time.time()) + SESSION)
    return f"{ends}.{_sign(config, 'session|' + ends)}"


def signed_in(config: Config, cookie: str | None) -> bool:
    ends, _, signature = (cookie or "").partition(".")
    if not hmac.compare_digest(_sign(config, "session|" + ends).encode(), signature.encode("utf-8", "replace")):
        return False
    return int(ends) > time.time()


class Tries:
    """Counts wrong passwords in the shared store, so the limit holds however many instances of the gateway run."""

    def __init__(self, config: Config, cloud: Cloud):
        self.config, self.cloud = config, cloud

    def _folder(self, address: str) -> str:
        return f"failed/{_sign(self.config, 'address|' + address)[:32]}/"  # no addresses in the store

    async def _recent(self, folder: str) -> int:
        return sum(s.at > time.time() - WINDOW for s in await self.cloud.names(folder))

    async def allowed(self, address: str) -> bool:
        """Notes a try before the password is checked, so many at once can't slip through together."""
        folder = self._folder(address)
        if await self._recent(folder) >= TRIES:
            return False
        await self.cloud.add(folder + secrets.token_hex(8), b"-")
        return await self._recent(folder) <= TRIES

    async def clear(self, address: str) -> None:
        await self.cloud.remove([s.name for s in await self.cloud.names(self._folder(address))])

    async def tidy(self) -> None:
        await self.cloud.remove([s.name for s in await self.cloud.names("failed/") if s.at < time.time() - WINDOW])


if __name__ == "__main__":
    password = secrets.token_urlsafe(18)
    print(f"Password, for your password manager: {password}\n\nEnvironment, Production only:")
    print(f"INDEX_PASSWORD_HASH={hashed(password)}")
    for name in ("INDEX_COOKIE_KEY", "INDEX_TOKEN_KEY", "INDEX_SECRET_KEY", "CRON_SECRET"):
        print(f"{name}={secrets.token_urlsafe(32)}")
