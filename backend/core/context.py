"""What a built-in tool knows about the reply it is called from."""

from dataclasses import dataclass, field
from datetime import datetime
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
    tried_routine: bool = False  # whether the agent has started one of its routines in it
    declined: dict[str, str] = field(default_factory=dict)  # what got no yes (see _declines), and what the agent is told


@dataclass
class Job:
    """One run of a routine."""

    apps: list[str] | None = None  # ids of the only apps it may use; None: as for any other reply
    asked_again: bool = False  # the user is there, and wants to be asked for what got no answer
    timezone: str = "UTC"
    planned: datetime | None = None  # when it was due, unless somebody started it
    last: datetime | None = None  # when the last run began that got to its end, unless this one asks again
    unanswered: bool = False  # it needed the user's OK, and they weren't there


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
    job: Job | None = None  # until the user writes into the run
