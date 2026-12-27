"""The contract every model provider implements."""

from base64 import b64encode
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]
    extra: dict[str, Any] | None = None  # the provider's own data, sent back unchanged with the call (Gemini's signature)


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    schema: dict[str, Any]  # JSON Schema for the arguments


@dataclass(frozen=True)
class Attached:
    """An image or a PDF that goes to the model as it is."""

    kind: Literal["image", "pdf"]
    type: str
    name: str
    data: bytes = field(repr=False)

    def base64(self) -> str:
        return b64encode(self.data).decode()

    def url(self) -> str:
        return f"data:{self.type};base64,{self.base64()}"


@dataclass(frozen=True)
class Message:
    role: Literal["user", "assistant", "tool"]
    content: str
    calls: tuple[ToolCall, ...] = ()  # tools an assistant message asked to run
    call_id: str | None = None  # which call a "tool" message answers
    files: tuple[Attached, ...] = ()  # of a user message


@dataclass(frozen=True)
class Model:
    id: str
    name: str


@dataclass(frozen=True)
class Usage:
    input_tokens: int
    output_tokens: int
    total: int = field(default=0, compare=False)  # as the provider says; it may count more, such as thinking


class ProviderError(Exception):
    """A failure with a message that is safe and useful to show the user."""

    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status
        # Why a model didn't take the request, if it wasn't the request's fault: its limit per day or per minute, too much
        # demand, or it isn't there for this key. `free` is whether the provider said that the limit is its free tier's.
        self.refusal: Literal["day", "minute", "busy", "gone"] | None = None
        self.free = False


def too_often(name: str) -> ProviderError:
    return ProviderError(f"{name} is limiting how often you can ask. Wait a minute and try again.", 429)


class Provider(Protocol):
    async def validate(self) -> None:
        """Raise ProviderError if the endpoint or key does not work."""
        ...

    async def models(self) -> list[Model]: ...

    def stream(
        self, model: str, system: str, messages: list[Message], tools: list[Tool] = ()
    ) -> AsyncIterator[str | Usage | ToolCall]:
        """Yield text as it arrives, each tool call the model makes, and Usage when the provider reports it."""
        ...
