"""A model provider that the owner of a hosted Index pays for, with limits per day.

Its address and key are only in memory. The row in `providers` is there for agents to refer to, and says nothing about
where requests go.
"""

import json
import sqlite3
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .. import limits
from ..database.db import connect
from .base import Message, Model, ProviderError, Tool, ToolCall, Usage
from .openai_compat import TIMEOUT, OpenAICompatible

SHARED = "shared"  # the id of its row
IMAGE = 5000  # characters that an image counts as, which is more than its tokens. PDFs aren't taken here
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


# The most that a guest gets: anyone with the link can be one
GUEST = {"requests_per_day": 40, "input_tokens_per_day": 400_000, "output_tokens_per_day": 60_000, "input_characters": 100_000, "output_tokens": 8192}


class SharedProvider(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    name: Text
    base_url: Annotated[str, StringConstraints(pattern=r"^https://[^/?#@\s]+(/[^?#\s]*)?$")]
    key: Annotated[str, StringConstraints(strip_whitespace=True, pattern=r"^[\x21-\x7e]*$")] = Field("", repr=False)  # none if something outside adds it
    models: Annotated[list[Text], Field(min_length=1, max_length=50)]
    default_model: str = ""
    requests_per_day: Annotated[int, Field(gt=0)] = 200
    input_tokens_per_day: Annotated[int, Field(gt=0)] = 2_000_000
    output_tokens_per_day: Annotated[int, Field(gt=0)] = 300_000  # with the models' thinking, which costs the same
    input_characters: Annotated[int, Field(gt=0)] = 400_000  # of one request, with the whole chat so far
    output_tokens: Annotated[int, Field(gt=0)] = 16_384  # of one request; for some models this includes their thinking

    @model_validator(mode="before")
    @classmethod
    def _preset(cls, value):
        from .registry import PRESETS  # it imports this module

        if isinstance(value, dict) and "preset" in value:
            found = next((p for p in PRESETS if p["name"] == value["preset"] and p["kind"] == "openai"), None)
            if not found or "base_url" in value:
                raise ValueError("unknown preset")
            value = {"name": found["name"], "base_url": found["base_url"], **{k: v for k, v in value.items() if k != "preset"}}
        return value

    @model_validator(mode="after")
    def _known_default(self):
        if self.default_model and self.default_model not in self.models:
            raise ValueError("default_model isn't one of the models")
        if self.output_tokens_per_day < self.output_tokens:
            raise ValueError("output_tokens_per_day can't be less than output_tokens")
        return self

    def for_guest(self) -> "SharedProvider":
        """With less per day, however much the owner gives friends."""
        return self.model_copy(update={name: min(getattr(self, name), most) for name, most in GUEST.items()})

    @property
    def first_model(self) -> str:
        return self.default_model or self.models[0]


def set_up(provider: SharedProvider | None) -> None:
    """Makes the database fit: with the provider, it can be chosen, and is until the user chooses another."""
    with connect() as db:
        saved = db.execute("SELECT value FROM settings WHERE key = 'last_model'").fetchone()
        last = json.loads(saved["value"]) if saved else None
        if not provider:
            if db.execute("DELETE FROM providers WHERE id = ?", (SHARED,)).rowcount and last and last["provider_id"] == SHARED:
                db.execute("DELETE FROM settings WHERE key = 'last_model'")
            return
        db.execute(
            "INSERT INTO providers (id, kind, name, base_url) VALUES (?, 'openai', ?, '') "
            "ON CONFLICT (id) DO UPDATE SET kind = 'openai', name = excluded.name, base_url = ''", (SHARED, provider.name),
        )
        if not last or (last["id"] not in provider.models if last["provider_id"] == SHARED else only_shared()):
            model = provider.first_model
            db.execute("INSERT OR REPLACE INTO settings (key, value) VALUES ('last_model', ?)",
                       (json.dumps({"provider_id": SHARED, "id": model, "name": _shown(model)}),))


# What agents read in Google's apps goes to the owner's provider only: Google's rules forbid passing it on to others that
# may train on it. It can be in any chat or memory, so once there may be some, it stays like this for good.

ONLY_SHARED = (
    "This Index has Google apps, or had them, so it can only use the AI that comes with it. "
    "For a provider of your own, ask the owner for an Index without Google apps."
)


GUESTS_ONLY_SHARED = "Guests can only use the AI that comes with this Index."


def why_only_shared() -> str:
    return GUESTS_ONLY_SHARED if limits.current.guest else ONLY_SHARED


def mark_google_used() -> None:
    """Data from an Index without limits has no such mark, so a friend's Index must always start with an empty folder."""
    with connect() as db:
        db.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('google_used', 'true')")


def only_shared() -> bool:
    if not limits.current.limited:
        return False
    if limits.current.guest:
        return True
    with connect() as db:
        return bool(limits.current.google_apps or db.execute("SELECT 1 FROM settings WHERE key = 'google_used'").fetchone())


class NotHere:
    """Stands for a saved provider that may not be used. It makes no request."""

    def __init__(self, name: str):
        self.name = name

    async def models(self) -> list[Model]:
        raise ProviderError(why_only_shared())

    async def stream(self, *_) -> AsyncIterator[str]:
        raise ProviderError(why_only_shared())
        yield  # makes this a generator, like the others


def _or_own(text: str) -> str:
    return text if only_shared() else f"{text} You can also use a provider of your own."


def _shown(model: str) -> str:
    return model.removeprefix("models/")


# The count. It only goes up during a day, and nothing the user can do changes it


def _now() -> datetime:
    return datetime.now(UTC)


def _midnight() -> datetime:
    return (_now() + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def usage() -> dict:
    """Today's requests, for the page. `reached` can be true before `limit` is, because tokens are limited too."""
    with connect() as db:
        row = db.execute("SELECT requests FROM shared_usage WHERE day = ?", (f"{_now():%Y-%m-%d}",)).fetchone()
    return {
        "used": row["requests"] if row else 0, "limit": limits.current.provider.requests_per_day,
        "resets_at": _midnight().isoformat().replace("+00:00", "Z"), "reached": exhausted() is not None,
    }


def _reached(p: SharedProvider, what: str) -> str:
    left = _midnight() - _now()
    hours, minutes = divmod(int(left.total_seconds()) // 60 + 1, 60)
    return _or_own(f"You've used today's {what} for {p.name}. Replies that you stopped count too. It works again at 00:00 UTC, in {hours} h {minutes} min.")


def exhausted() -> str | None:
    """Why no request can be made today, or None."""
    p = limits.current.provider
    with connect() as db:
        used = db.execute("SELECT * FROM shared_usage WHERE day = ?", (f"{_now():%Y-%m-%d}",)).fetchone()
    if not p or not used:
        return None
    if used["requests"] >= p.requests_per_day:
        return _reached(p, f"{p.requests_per_day} requests")
    full = used["input_tokens"] >= p.input_tokens_per_day or used["output_tokens"] + p.output_tokens > p.output_tokens_per_day
    return _reached(p, "tokens") if full else None


def _take(p: SharedProvider, tokens: int) -> str:
    """Counts a request before it is sent, with about `tokens` of input and the most output it may have. Returns its day."""
    day = f"{_now():%Y-%m-%d}"
    try:
        with connect() as db:
            db.execute("INSERT OR IGNORE INTO shared_usage (day) VALUES (?)", (day,))
            taken = db.execute(  # one statement, so requests at the same moment can't pass the limit together
                "UPDATE shared_usage SET requests = requests + 1, input_tokens = input_tokens + ?, output_tokens = output_tokens + ? "
                "WHERE day = ? AND requests < ? AND input_tokens + ? <= ? AND output_tokens + ? <= ?",
                (tokens, p.output_tokens, day, p.requests_per_day, tokens, p.input_tokens_per_day, p.output_tokens, p.output_tokens_per_day),
            ).rowcount
    except sqlite3.Error as e:
        raise ProviderError(f"{p.name} can't be used now, because the request couldn't be counted.") from e
    if not taken:
        raise ProviderError(exhausted() or _reached(p, "tokens"))
    return day


def _settle(day: str, input_tokens: int, output_tokens: int) -> None:
    """Corrects what `_take` counted by the difference to what the request did use."""
    try:
        with connect() as db:
            db.execute(
                "UPDATE shared_usage SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ? WHERE day = ?",
                (input_tokens, output_tokens, day),
            )
    except sqlite3.Error:
        pass  # then the higher number stays


class _Counted(httpx.AsyncBaseTransport):
    """Counts every request that is really sent, and sends none but to the owner's provider."""

    def __init__(self, p: SharedProvider, inner: httpx.AsyncBaseTransport | None):
        self.p, self.inner = p, inner or httpx.AsyncHTTPTransport()
        self.images, self.hidden = 0, 0  # in the request that comes next, and how many characters they take in it
        self.taken: tuple[str, int] | None = None  # by the latest request, until it is settled. A reply that is stopped never is

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if not str(request.url).startswith(self.p.base_url.rstrip("/") + "/"):
            raise httpx.UnsupportedProtocol("Not the owner's provider", request=request)
        images = self.images * IMAGE
        size = len(request.content.decode()) - self.hidden + images  # with the tools, which an app of the user's describes
        if size > self.p.input_characters:
            raise ProviderError(_or_own(
                f"This chat is too long for {self.p.name} here: {size:,} characters, and {self.p.input_characters:,} are allowed. "
                "Start a new chat."
            ))
        guess = (len(request.content) - self.hidden + images) // 3  # rather too high; corrected afterwards
        self.taken = (_take(self.p, guess), guess)
        response = await self.inner.handle_async_request(request)
        if response.status_code != 200:
            self.settle(0, 0)  # refused, so nothing was used
        return response

    def settle(self, input_tokens: int, output_tokens: int) -> None:
        if self.taken:
            day, guess = self.taken
            _settle(day, input_tokens - guess, output_tokens - self.p.output_tokens)
            self.taken = None

    async def aclose(self) -> None:
        await self.inner.aclose()


class Shared(OpenAICompatible):
    def __init__(self, p: SharedProvider, transport: httpx.AsyncBaseTransport | None = None):
        super().__init__(p.name, p.base_url, p.key or None, transport)
        self.p, self.max_output = p, p.output_tokens
        self.images = self.hidden = 0

    def _client(self) -> httpx.AsyncClient:
        self.counted = _Counted(self.p, self.transport)
        self.counted.images, self.counted.hidden = self.images, self.hidden
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        return httpx.AsyncClient(headers=headers, timeout=TIMEOUT, transport=self.counted, follow_redirects=False)

    async def validate(self) -> None:
        pass

    async def models(self) -> list[Model]:
        return [Model(m, _shown(m)) for m in self.p.models]

    def _error(self, status: int, body: bytes) -> ProviderError:
        e = super()._error(status, body)
        shown = self._without_the_owners(e, status, body)
        shown.refusal, shown.free = e.refusal, e.free
        return shown

    def _without_the_owners(self, e: ProviderError, status: int, body: bytes) -> ProviderError:
        """Without what only concerns the owner, such as the project the key belongs to."""
        if status == 429 or '"RESOURCE_EXHAUSTED"' in body.decode("utf-8", "replace"):
            return ProviderError(_or_own(
                f"{self.name} itself accepts no more requests at the moment. This isn't your own daily limit, so Index "
                "can't say when it works again. Try later."
            ), 429)
        if status in (404, 413, 422) or (status == 400 and "key" not in str(e).lower()):
            return e
        if status >= 500 or status == 200:
            return ProviderError(f"{self.name} has a problem at the moment. Try again later.", status)
        return ProviderError(f"{self.name} refused this Index's access. Only the owner of this Index can fix that.", status)

    async def stream(
        self, model: str, system: str, messages: list[Message], tools: list[Tool] = ()
    ) -> AsyncIterator[str | Usage | ToolCall]:
        if model not in self.p.models:
            raise ProviderError(f"{self.name} can only be used here with: {', '.join(map(_shown, self.p.models))}. Choose one of them.")
        files = [f for m in messages for f in m.files]
        self.images, self.hidden = len(files), sum(len(f.url()) for f in files)
        async for part in super().stream(model, system, messages, tools):
            if isinstance(part, Usage):
                self.counted.settle(part.input_tokens, max(part.total - part.input_tokens, part.output_tokens))
            yield part
