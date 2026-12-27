"""The contract every model provider implements."""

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
class Message:
    role: Literal["user", "assistant", "tool"]
    content: str
    calls: tuple[ToolCall, ...] = ()  # tools an assistant message asked to run
    call_id: str | None = None  # which call a "tool" message answers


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
