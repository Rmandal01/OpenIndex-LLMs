"""The gateway's secrets, the password check and the session cookie.

Run `python auth.py` to make a new password and all secrets. It prints them once and stores nothing.
Friends' keys are made from INDEX_TOKEN_KEY and INDEX_SECRET_KEY, so a new INDEX_SECRET_KEY makes the saved keys and
sign-ins of everyone unreadable, not only the owner's.
"""

import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from ipaddress import ip_network
from urllib.parse import urlsplit

from cloud import Cloud

log = logging.getLogger("gateway")

COOKIE = "__Host-index"  # browsers accept this prefix only from this exact host, over HTTPS
SESSION = 14 * 24 * 3600
TRIES, WINDOW = 5, 15 * 60  # wrong passwords per address for one account, and for how many seconds they count
PER_ADDRESS = 20  # tries for all accounts together, right or wrong
PER_ACCOUNT = 20  # after so many from other addresses, each address gets one try: that slows guessing but locks nobody out
SCRYPT = {"n": 2**15, "r": 8, "p": 1, "maxmem": 2**26}


class ConfigError(Exception):
    """The gateway isn't set up safely, so it must refuse everything."""


def _secret() -> str:
    return field(repr=False)


def _derived(key: str, label: str) -> str:
    return hmac.new(key.encode(), label.encode(), hashlib.sha256).hexdigest()


def _google_client(text: str) -> bool:
    client = json.loads(text)
    return all(isinstance(client[name], str) and client[name].strip() for name in ("client_id", "client_secret"))


def _shared_provider(text: str) -> bool:
    provider = json.loads(text)
    named = isinstance(provider.get("preset"), str) or all(isinstance(provider.get(n), str) for n in ("name", "base_url"))
    return named and bool(provider["models"]) and all(isinstance(m, str) and m for m in provider["models"])


# What only friends' Index gets, if it is set. Index doesn't start with a bad value, so one is left out.
FOR_FRIENDS = {
    "INDEX_GOOGLE_CLIENT": _google_client,
    "INDEX_GOOGLE_APPS": lambda text: bool(re.fullmatch(r"[a-z]+(,[a-z]+)*", text)),
    "INDEX_SHARED_PROVIDER": _shared_provider,
}


def _for_friends(env: Mapping[str, str]) -> dict[str, str]:
    found = {}
    for name, good in FOR_FRIENDS.items():
        if text := env.get(name, "").strip():
            try:
                if not good(text):
                    raise ValueError
                found[name] = text
            except (ValueError, KeyError, TypeError, AttributeError):
                log.error("%s isn't right, so friends go without it", name)
    return found


@dataclass(frozen=True)
class Config:
    origin: str  # the public address, such as https://index.example.com
    password_hash: str = _secret()
    cookie_key: str = _secret()  # signs the session cookie
    token_key: str = _secret()  # Index's access token is derived from it at every start
    secret_key: str = _secret()  # opens Index's file with API keys; must stay the same between starts
    cron_secret: str = _secret()
    extra: Mapping[str, str] = _secret()  # given to Index at its start: INDEX_OWNER, or what is only for friends
    friends: Mapping[str, str] = _secret()
    id: str = ""  # a friend's, or empty for the owner

    def of(self, id: str, password_hash: str = "", name: str = "") -> "Config":
        """A friend's: their own password and keys instead of the owner's."""
        return replace(
            self, id=id, password_hash=password_hash, extra={**self.friends, **({"INDEX_NAME": name} if name else {})},
            token_key=_derived(self.token_key, f"friend's token|{id}"), secret_key=_derived(self.secret_key, f"friend's keys|{id}"),
        )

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
        # Without either flag, Index has the most limits, so forgetting it can't give a friend too much.
        config = cls(*values.values(), extra={"INDEX_OWNER": "1"}, friends={"INDEX_FRIEND": "1", **_for_friends(env)})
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
    """The cookie: `<end>.<signature>` for the owner, `<id>.<end>.<signature>` for a friend."""
    text = f"{config.id}.{int(time.time()) + SESSION}".removeprefix(".")
    return f"{text}.{_sign(config, 'session|' + text)}"


def signed_in(config: Config, cookie: str) -> bool:
    text, _, signature = cookie.rpartition(".")
    if not hmac.compare_digest(_sign(config, "session|" + text).encode(), signature.encode("utf-8", "replace")):
        return False
    id, _, ends = text.rpartition(".")
    return id == config.id and int(ends) > time.time()


class Tries:
    """Counts passwords in the shared store, so the limits hold however many instances of the gateway run."""

    def __init__(self, config: Config, cloud: Cloud):
        self.config, self.cloud = config, cloud

    def _folders(self, address: str, account: str) -> tuple[str, str, str]:
        """Those of the address and of the account, and how names in the second start for this address."""
        if ":" in address:
            address = str(ip_network(f"{address}/64", strict=False))  # one user has all of these
        # No addresses or names in the store.
        address, account = (_sign(self.config, text)[:32] for text in (f"address|{address}", f"account|{account}"))
        return f"failed/{address}/", f"failed/{account}/", f"failed/{account}/{address}-"

    async def _left(self, address: str, account: str) -> int:
        from_address, for_account, pair = self._folders(address, account)
        since = time.time() - WINDOW
        here = sum(s.at > since for s in await self.cloud.names(from_address))
        recent = [s.name.startswith(pair) for s in await self.cloud.names(for_account) if s.at > since]
        mine = sum(recent)
        return min(PER_ADDRESS - here, (TRIES if len(recent) - mine < PER_ACCOUNT else 1) - mine)

    async def allowed(self, address: str, account: str) -> bool:
        """Notes a try before the password is checked, so many at once can't slip through together."""
        if await self._left(address, account) <= 0:
            return False
        from_address, _, pair = self._folders(address, account)
        for folder in (from_address, pair):
            await self.cloud.add(folder + secrets.token_hex(8), b"-")
        return await self._left(address, account) >= 0

    async def clear(self, address: str, account: str) -> None:
        """After the right password. Only this account's from this address: it says nothing about tries for another."""
        await self.cloud.remove([s.name for s in await self.cloud.names(self._folders(address, account)[2])])

    async def tidy(self) -> None:
        await self.cloud.remove([s.name for s in await self.cloud.names("failed/") if s.at < time.time() - WINDOW])


if __name__ == "__main__":
    password = secrets.token_urlsafe(18)
    print(f"Password, for your password manager: {password}\n\nEnvironment, Production only:")
    print(f"INDEX_PASSWORD_HASH={hashed(password)}")
    for name in ("INDEX_COOKIE_KEY", "INDEX_TOKEN_KEY", "INDEX_SECRET_KEY", "CRON_SECRET"):
        print(f"{name}={secrets.token_urlsafe(32)}")
