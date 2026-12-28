"""Every turn goes through here, from the window or the background: one at a time per conversation.

A turn runs in its own task and publishes its events, so any number of windows can follow it.
"""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import aclosing
from uuid import uuid4

from ..database.db import connect
from ..providers import shared
from . import chat, files
from .apps import Apps
from .chat import Turn, TurnError
from .context import Chain, Job
from .routines import Scheduler, note, now, stamp

APPROVAL_TIMEOUT = 30 * 60  # seconds an approval waits in a turn the user didn't send, when no window is following it
BUSY_GRACE = 2  # seconds a new message waits for the turn before it, so sending right after Stop works


class Live:
    """A turn in progress."""

    def __init__(self, sent: bool) -> None:
        self.sent = self.began = sent  # by the user, from the window. `sent` also becomes true if they write into it
        self.turn: Turn | None = None
        self.reply: dict | None = None  # the reply being written, in the shape of a saved message
        self.followers: set[asyncio.Queue[dict | None]] = set()  # None marks the end
        self.prepared = asyncio.Event()  # set once the message is saved, or the turn failed to start
        self.finished = asyncio.Event()
        self.failure: Exception | None = None  # why it couldn't start
        self.error: str | None = None
        self.task: asyncio.Task | None = None

    def follow(self) -> asyncio.Queue[dict | None]:
        queue: asyncio.Queue[dict | None] = asyncio.Queue()
        self.followers.add(queue)
        return queue

    def publish(self, event: dict) -> None:
        if event["type"] == "start":
            self.reply = {
                "id": event["id"], "role": "assistant", "content": "", "status": "complete",
                "provider_name": event["provider_name"], "model": event["model"], "input_tokens": None,
                "output_tokens": None, "tools": [], "agent_id": event["agent_id"], "agent_name": event["agent_name"],
                "source": "user", "source_name": None, "reply_to_id": None, "chosen_model": None, "switch_reason": None,
                "files": [], "left_out": None,
            }
        elif event["type"] == "left_out":
            self.reply["left_out"] = event["files"]
        elif event["type"] == "model":
            self.reply |= {k: event[k] for k in ("model", "chosen_model", "switch_reason")}
        elif event["type"] in ("queued", "user"):  # messages that the user sent during the turn
            pass
        elif event["type"] == "delta":
            self.reply["content"] += event["text"]
        elif event["type"] == "tool":
            tools = self.reply["tools"]
            at = next((i for i, t in enumerate(tools) if t["id"] == event["run"]["id"]), len(tools))
            self.reply["tools"] = [*tools[:at], event["run"], *tools[at + 1:]]  # an earlier one can change later, in its place
        else:  # done or error: it is saved now
            self.reply = None
            self.error = event.get("message")
        for queue in self.followers:
            queue.put_nowait(event)


class Runs:
    def __init__(self, apps: Apps) -> None:
        self.apps = apps
        self.live: dict[str, Live] = {}
        self.failed: dict[str, str] = {}  # why a conversation's last turn failed, for a window that wasn't following it
        self.background: set[asyncio.Task] = set()
        self.scheduler: Scheduler | None = None  # sets this itself
        self.declined: dict[str, dict[str, str]] = {}  # what the user said no to in a conversation since they last wrote

    async def stream(
        self, conversation_id: str, provider_id: str, model: str, content: str | None = None, from_id: str | None = None,
        seen: int = 0, reply_to_id: str | None = None, attached: list[dict] | None = None,
    ) -> AsyncIterator[dict]:
        """Starts a turn for the window and returns its events. The turn goes on if the iterator is closed; `stop` ends it.

        Takes what chat.prepare takes. Raises TurnError if it can't start; nothing is saved then.
        """
        try:
            async with asyncio.timeout(BUSY_GRACE):
                await self._free(conversation_id)
        except TimeoutError:
            raise TurnError("This chat is still busy. Wait for the reply to finish, or stop it.") from None

        def prepare() -> Turn:
            if any(self.holds(f["id"]) for f in attached or []):
                raise files.FileError("A file was sent already.")
            turn = chat.prepare(conversation_id, provider_id, model, content, from_id, seen=seen, reply_to_id=reply_to_id, attached=attached)
            self.declined.pop(conversation_id, None)
            return turn

        live = self._begin(conversation_id, True, prepare)
        queue = live.follow()
        await live.prepared.wait()
        if live.failure:
            raise live.failure

        async def events() -> AsyncIterator[dict]:
            try:
                while event := await queue.get():
                    yield event
            finally:
                live.followers.discard(queue)

        return events()

    async def add(self, conversation_id: str, message_id: str, content: str, reply_to_id: str | None = None, attached: list[dict] | None = None) -> bool:
        """Gives a message by the user to the turn in progress, which reads it before its next step. False if there is
        none that can still take it. A card that waits is closed: the message is no yes. Raises TurnError if it replies to
        a message that isn't in this chat."""
        if (live := self.live.get(conversation_id)) and not live.prepared.is_set():
            await live.prepared.wait()
        # No await from here on, so nothing can end in between.
        if self._has(conversation_id, live, message_id):
            return True
        if not live or not live.turn or live.turn.closed or live.finished.is_set():
            return False
        with connect() as db:
            if reply_to_id:
                chat.replied_to(db, conversation_id, reply_to_id)
            given = files.check(db, attached or [])
        if any(self.holds(f["id"]) for f in given):
            raise files.FileError("A file was sent already.")
        message = {
            "id": message_id, "conversation_id": conversation_id, "role": "user", "content": content, "status": "complete",
            "provider_name": None, "model": None, "input_tokens": None, "output_tokens": None, "tools": [], "agent_id": None,
            "agent_name": None, "source": "user", "source_name": None, "reply_to_id": reply_to_id,
            "chosen_model": None, "switch_reason": None, "files": given, "left_out": None, "created_at": stamp(now()),
        }
        live.turn.pending.append(message)
        live.sent = True
        live.publish({"type": "queued", "message": message})
        for run in live.reply["tools"] if live.reply else []:
            if run["status"] == "waiting":
                self.apps.answer(run["id"], "skipped")
            elif sign_in := run.get("sign_in"):
                self.apps.cancel_sign_ins(lambda s: s.id == sign_in["id"])  # noqa: B023 - it's called at once
        return True

    def holds(self, file_id: str) -> bool:
        """Whether the file belongs to a message that the agent at work hasn't read yet, so it isn't saved."""
        return any(f["id"] == file_id for live in [*self.live.values()] if live.turn for m in live.turn.pending for f in m["files"])

    def _has(self, conversation_id: str, live: Live | None, message_id: str) -> bool:
        if live and live.turn and any(m["id"] == message_id for m in live.turn.pending):
            return True
        with connect() as db:
            return bool(db.execute(
                "SELECT 1 FROM messages WHERE id = ? AND conversation_id = ?", (message_id, conversation_id)
            ).fetchone())

    def start(
        self, conversation_id: str, content: str, source: str, source_name: str | None, hops: int = 0,
        chain: Chain | None = None, job: Job | None = None,
    ) -> asyncio.Task[str | None]:
        """Runs a turn without a window, once the conversation is free. The task returns None or an error text.

        `source` is 'routine' or 'agent'. `job` is for a routine, and the turn notes in it what happened. The message is saved
        when its turn begins: saved any earlier, it would land in the middle of the turn before it.
        """
        task = asyncio.create_task(self._in_background(conversation_id, content, source, source_name, hops, chain or Chain(), job))
        self.background.add(task)
        task.add_done_callback(self.background.discard)
        return task

    async def _in_background(
        self, conversation_id: str, content: str, source: str, source_name: str | None, hops: int, chain: Chain, job: Job | None = None
    ) -> str | None:
        def prepare() -> Turn:
            turn = chat.prepare(conversation_id, *_model(conversation_id), content, None, source, source_name)
            turn.hops, turn.chain, turn.job = hops, chain, job
            if job:
                turn.rows[-1]["text"] = note(source_name, content, job)
            chain.declined.update(self.declined.get(conversation_id, {}))
            return turn

        await self._free(conversation_id)
        live = self._begin(conversation_id, False, prepare)
        try:
            await live.finished.wait()
        except asyncio.CancelledError:
            live.task.cancel()
            raise
        return live.error

    async def _free(self, conversation_id: str) -> None:
        while live := self.live.get(conversation_id):
            await live.finished.wait()

    def _begin(self, conversation_id: str, sent: bool, prepare: Callable[[], Turn]) -> Live:
        """Takes the conversation. Call it right after _free, with no await between them."""
        live = self.live[conversation_id] = Live(sent)
        self.failed.pop(conversation_id, None)
        live.task = asyncio.create_task(self._run(conversation_id, live, prepare))
        # Not in _run, which never gets to its cleanup if it is cancelled before it starts.
        live.task.add_done_callback(lambda _: self._end(conversation_id, live))
        return live

    async def _run(self, conversation_id: str, live: Live, prepare: Callable[[], Turn]) -> None:
        try:
            live.turn = await asyncio.to_thread(prepare)
            live.prepared.set()
            async with aclosing(chat.run(live.turn, self.apps, self, lambda call_id: self._ask(live, call_id))) as events:
                async for event in events:
                    live.publish(event)
        except asyncio.CancelledError:
            live.error = "Stopped"
            raise
        except Exception as e:  # noqa: BLE001 - nobody awaits this task, so every failure is passed on here
            if not live.prepared.is_set():
                live.failure, live.error = e, str(e) if isinstance(e, (TurnError, files.FileError)) else "The turn couldn't start"
            else:
                live.publish({"type": "error", "message": "Something went wrong while replying"})
            if not isinstance(e, (TurnError, files.FileError)):
                logging.getLogger(__name__).exception("A turn failed")

    def _end(self, conversation_id: str, live: Live) -> None:
        del self.live[conversation_id]
        if live.error and not live.failure and not live.task.cancelled():
            self.failed[conversation_id] = live.error
        live.prepared.set()
        live.finished.set()
        for queue in live.followers:
            queue.put_nowait(None)

    async def _ask(self, live: Live, call_id: str) -> str:
        """The user's answer to an approval request, or 'expired' if it took too long in a turn nobody sent or follows."""
        answer = asyncio.create_task(self.apps.ask(call_id))
        try:
            while not (await asyncio.wait([answer], timeout=APPROVAL_TIMEOUT))[0]:
                if not live.sent and not live.followers:
                    return "expired"
            return answer.result()
        finally:
            answer.cancel()

    def state(self, conversation_id: str) -> str | None:
        """'waiting' for an approval, 'working', or None."""
        live = self.live.get(conversation_id)
        if not live:
            return None
        reply = live.reply
        return "waiting" if reply and any(t["status"] == "waiting" for t in reply["tools"]) else "working"

    def exhausted(self, conversation_id: str) -> str | None:
        """Why a background turn here couldn't get an answer today, or None."""
        return shared.exhausted() if _model(conversation_id)[0] == shared.SHARED else None

    def user_is_there(self, conversation_id: str) -> bool:
        """Whether the user asked for the reply in progress, by a message or Regenerate. A window may not show it at the
        moment: a hidden tab doesn't follow, and shows what waits for an answer when the user comes back."""
        live = self.live.get(conversation_id)
        return bool(live and live.sent)

    def user_began(self, conversation_id: str) -> bool:
        """Whether the user's own message, or Regenerate, started the turn in progress."""
        live = self.live.get(conversation_id)
        return bool(live and live.began)

    async def watch(self, conversation_id: str) -> AsyncIterator[dict]:
        """A snapshot of the conversation, then the events of the turn in progress until it ends.

        The snapshot's `messages` are the saved ones, with the unfinished reply last, in the shape GET /messages
        returns. A stopped turn ends without a done or error event. With no turn in progress, an error event follows the
        snapshot if the last one failed.
        """
        live = self.live.get(conversation_id)
        if live:
            await live.prepared.wait()
        # No await from here to the first yield, so no event falls between the snapshot and the queue.
        queue = live.follow() if live and not live.finished.is_set() else None
        cut = live.turn.replace_from if queue and live.turn else None
        with connect() as db:
            rows = db.execute(
                "SELECT * FROM messages WHERE conversation_id = ? AND (? IS NULL OR seq < ?) ORDER BY seq",
                (conversation_id, cut, cut),
            ).fetchall()
            attached = files.of(db, conversation_id)
        messages = [files.message_out(r, attached) for r in rows]
        if queue and live.reply:
            messages.append({**live.reply})
        pending = [*live.turn.pending] if queue and live.turn else []
        try:
            yield {"type": "snapshot", "messages": messages, "pending": pending}
            while queue and (event := await queue.get()):
                yield event
            if not queue and (error := self.failed.get(conversation_id)):
                yield {"type": "error", "message": error}
        finally:
            if queue:
                live.followers.discard(queue)

    async def stop(self, conversation_id: str) -> None:
        """Stops the turn in progress, if any. The partial reply is saved when this returns."""
        if live := self.live.get(conversation_id):
            live.task.cancel()
            await live.finished.wait()

    async def close(self) -> None:
        """Stops everything, including turns that are still waiting to start."""
        tasks = [*self.background, *(live.task for live in self.live.values())]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def agent_conversation(self, agent_id: str) -> str:
        """The agent's latest one-to-one conversation, created if it has none. TurnError if the agent is gone."""
        with connect() as db:
            if not db.execute("SELECT 1 FROM agents WHERE id = ?", (agent_id,)).fetchone():
                raise TurnError("This agent no longer exists")
            found = db.execute(
                "SELECT id FROM conversations WHERE agent_id = ? ORDER BY updated_at DESC LIMIT 1", (agent_id,)
            ).fetchone()
            if found:
                return found["id"]
            conversation_id = str(uuid4())
            db.execute("INSERT INTO conversations (id, agent_id) VALUES (?, ?)", (conversation_id, agent_id))
            return conversation_id


def _model(conversation_id: str) -> tuple[str, str]:
    """The provider id and model for a turn without a window: the agent's own, or the last one the user picked."""
    with connect() as db:
        agent = db.execute(
            "SELECT a.provider_id, a.model FROM conversations c JOIN agents a ON a.id = c.agent_id WHERE c.id = ?",
            (conversation_id,),
        ).fetchone()
        last = db.execute("SELECT value FROM settings WHERE key = 'last_model'").fetchone()
    if agent and agent["provider_id"] and agent["model"]:
        return agent["provider_id"], agent["model"]
    if last:
        choice = json.loads(last["value"])
        return choice["provider_id"], choice["id"]
    raise TurnError("Choose a model first")
