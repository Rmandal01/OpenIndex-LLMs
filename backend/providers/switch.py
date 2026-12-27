"""When a Gemini model takes no more requests, another one answers, with the same key.

Only on Google's free tier, where that costs the user nothing. Google limits each model by itself, and says which tier it
means when it refuses. What is known about a key is only in memory. A used-up model is asked again every hour.
"""

import asyncio
import hashlib
import re
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from .base import Message, Provider, ProviderError, Tool, ToolCall, Usage

HOST = "generativelanguage.googleapis.com"
NAME = re.compile(r"(?:models/)?gemini-(\d+(?:\.\d+)?)-(flash|flash-lite)(?:-preview)?")  # no image, live or speech models
PROOF = 86400  # seconds; after that the key may have been changed to a paid one
LISTED = 3600  # seconds for which the list of models is kept
OTHERS = 3  # models that one request can go to besides the first
SWITCHES = 4  # in one reply
PAUSE = 2  # seconds before an overloaded model is asked once more
OUT = {"day": 3600, "minute": 60, "busy": 300, "gone": 86400}  # seconds for which a model isn't asked again; the key may change meanwhile
PLACEHOLDER = "skip_thought_signature_validator"  # Google's own, for calls that come from another model


@dataclass(frozen=True)
class Switched:
    """Comes before the first part that another model than the chosen one wrote."""

    model: str
    reason: Literal["limit", "busy"]


@dataclass
class _Key:
    free: float = 0  # when Google last named the free tier, unless it has named another since
    out: dict[str, tuple[float, str, str]] = field(default_factory=dict)  # until when a model isn't asked, why, and what to tell the user
    models: list[str] = field(default_factory=list)
    listed: float = 0


_keys: dict[str, _Key] = {}


def _midnight() -> float:
    """When Google resets the limits per day."""
    now = datetime.now(ZoneInfo("America/Los_Angeles"))
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()


def _unsigned(messages: list[Message]) -> list[Message]:
    """The history without the other model's signatures. Google checks the first call of each step."""
    placeholder = {"google": {"thought_signature": PLACEHOLDER}}
    return [
        replace(m, calls=tuple(replace(c, extra=None if i else placeholder) for i, c in enumerate(m.calls))) if m.calls else m
        for m in messages
    ]


class Answering:
    """The model that answers in one reply. It starts with the chosen one, and after a switch it stays with the other."""

    def __init__(self, provider: Provider, model: str):
        self.provider, self.chosen, self.model = provider, model, model
        self.reason: Literal["limit", "busy"] | None = None  # why it isn't the chosen one
        self.said, self.switches, self.placeholder = model, 0, False
        self.key: _Key | None = None
        if NAME.fullmatch(model) and urlsplit(getattr(provider, "base_url", "")).hostname == HOST:
            self.key = _keys.setdefault(hashlib.sha256((getattr(provider, "key", None) or "").encode()).hexdigest(), _Key())

    async def stream(
        self, system: str, messages: list[Message], tools: list[Tool]
    ) -> AsyncIterator[str | Usage | ToolCall | Switched]:
        """One request. It goes to another model only as long as nothing of the answer has arrived."""
        tried, asked_twice = {self.model}, False
        if self.key and self.model in self.key.out and self.key.out[self.model][0] > time.time():
            await self._switch(tried)  # if there is no other, the user's own choice is asked after all
        while True:
            arrived = False
            try:
                async for part in self.provider.stream(self.model, system, _unsigned(messages) if self.placeholder else messages, tools):
                    if self.model != self.said:
                        self.said = self.model
                        yield Switched(self.model, self.reason)
                    arrived = True
                    yield part
                return
            except ProviderError as e:
                if arrived or not self.key:
                    raise
                other = self.model != self.chosen
                if other and not self.placeholder and e.status == 400 and "signature" in str(e).lower():
                    self.placeholder = True
                    continue
                if e.refusal == "busy" and self._free() and not asked_twice:
                    asked_twice = True
                    await asyncio.sleep(PAUSE)
                    continue
                if self._refused(e, other) and len(tried) <= OTHERS and await self._switch(tried):
                    continue
                if other and (e.refusal or e.status == 400) and self.chosen in self.key.out:
                    raise ProviderError(f"{self.key.out[self.chosen][2]} Index tried other Gemini models too, but none could answer.", e.status) from e
                if e.refusal == "day" and e.free:
                    raise ProviderError(self.key.out[self.model][2], e.status) from e
                raise

    def _free(self) -> bool:
        return time.time() - self.key.free < PROOF

    def _refused(self, e: ProviderError, other: bool) -> bool:
        """Remembers what a refusal says. Returns whether another model may be asked."""
        if e.refusal in ("day", "minute"):
            self.key.free = time.time() if e.free else 0
        if not e.refusal or not self._free() or (e.refusal == "gone" and not other):
            return False
        until = time.time() + OUT[e.refusal]
        if e.refusal == "day":
            until = min(until, _midnight())
        text = f"{self.model} has used up its requests for today at {self.provider.name}. Google resets them at midnight Pacific time."
        self.key.out[self.model] = until, "busy" if e.refusal == "busy" else "limit", text if e.refusal == "day" else str(e)
        return True

    async def _switch(self, tried: set[str]) -> bool:
        """Takes the next model that may answer, if there is one."""
        if not self._free() or self.switches >= SWITCHES:
            return False
        for model in await self._others():
            if model not in tried and self.key.out.get(model, (0,))[0] <= time.time():
                tried.add(model)
                self.model, self.reason, self.switches = model, self.key.out[self.chosen][1], self.switches + 1
                return True
        return False

    async def _others(self) -> list[str]:
        """The models that could answer instead: first those of the same kind, and older ones before newer ones."""
        if time.time() - self.key.listed > LISTED:
            try:
                self.key.models = [m.id for m in await self.provider.models()]
            except ProviderError:
                return []
            self.key.listed = time.time()

        def about(model: str) -> tuple[float, str]:
            version, kind = NAME.fullmatch(model).groups()
            return float(version), kind

        version, kind = about(self.chosen)
        return sorted(
            (m for m in self.key.models if NAME.fullmatch(m) and m.removeprefix("models/") != self.chosen.removeprefix("models/")),
            key=lambda m: (about(m)[1] != kind, about(m)[0] > version, abs(about(m)[0] - version)),
        )
