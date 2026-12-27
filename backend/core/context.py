"""What a built-in tool knows about the reply it is called from."""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from ..providers.base import Provider

if TYPE_CHECKING:
    from .runs import Runs


# How a tool call ends that wasn't made because the user wrote something new
SKIPPED = {"status": "stopped", "skipped": True, "result": "This wasn't run, because the user wrote a new message first."}


@dataclass
class Chain:
    """Everything that follows from one message by the user or a routine. Its turns all share this object."""

    messages: int = 0  # sent between agents so far
    not_connected: set[str] = field(default_factory=set)  # apps the user was asked to connect, and didn't
    declined: dict[str, str] = field(default_factory=dict)  # what got no yes (see _declines), and what the agent is told


@dataclass(frozen=True)
class Context:
    conversation_id: str
    agent_id: str
    agent_name: str
    provider: Provider
    model: str
    runs: "Runs"
    hops: int  # how many agents have messaged each other in a row to get here; 0 when the user or a routine wrote
    chain: Chain = field(default_factory=Chain)
