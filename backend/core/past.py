"""What earlier replies look like to the model: their steps are real calls with results, never text that it could imitate."""

import json
import re

from ..providers.base import Message, ToolCall

MAX_RESULT = 2000
CUT_OFF = "Only the start of this result is kept."
# How earlier versions wrote past steps into an agent's own words. Models learned to write that instead of calling a tool
CALL_AS_TEXT = '[Tool call: {"app": "'
NOT_DONE = "This step wasn't carried out."
FENCE = "```"


class Lines:
    """Passes on a reply's text as it arrives, but ends it where a line begins like CALL_AS_TEXT, outside of a code block."""

    def __init__(self) -> None:
        self.held, self.line, self.mid, self.fenced = "", "", False, False
        self.fake = False  # whether there was such a line

    def feed(self, part: str) -> str:
        """The text that can be shown by now."""
        self.held += part
        out = ""
        while self.held and not self.fake:
            if self.mid:
                line, end, rest = self.held.partition("\n")
                out, self.held, self.mid, self.line = out + line + end, rest, not end, self.line + line
                if end:
                    if self.line.lstrip(" \t").startswith(FENCE) and self.line.count(FENCE) == 1:  # not ```code``` in one line
                        self.fenced = not self.fenced
                    self.line = ""
                continue
            begins = self.held.lstrip(" \t")
            if any(whole != begins and whole.startswith(begins) for whole in (FENCE, "" if self.fenced else CALL_AS_TEXT)):
                break  # more has to arrive before it is clear
            self.fake = not self.fenced and begins.startswith(CALL_AS_TEXT)
            self.mid = True
        return out

    def rest(self) -> str:
        """What was held back until the end."""
        return "" if self.fake else self.held


def _said(text: str) -> str:
    """The text of a saved reply, without calls that were only written down, and what the agent made up after them."""
    lines = Lines()
    said = lines.feed(text)
    return f"{said.rstrip()}\n\n{NOT_DONE}".strip() if lines.fake else said + lines.rest()


def _made(row: dict) -> list[dict]:
    return [r for r in row["tools"] if r.get("name") != "connect"]  # that one is Index's own, for an app it couldn't open


def _outcome(run: dict) -> dict:
    result = run.get("result") or ""
    return {"status": run["status"], "untrusted_result": result[:MAX_RESULT], **({"note": CUT_OFF} if len(result) > MAX_RESULT else {})}


def steps(row: dict) -> list[dict]:
    return [{"app": r["app"], "tool": r["tool"], "args": r["args"], **_outcome(r)} for r in _made(row)]


def said(row: dict) -> str:
    """All the text of a reply."""
    parts, at = [], 0
    for end in [*(r["at"] for r in _made(row)), None]:
        parts.append(_said(row["text"][at:end]))
        at = end
    return "".join(parts)


def replay(row: dict) -> list[Message]:
    """A saved reply of the agent's own, with each step as a call and its result."""
    out, at = [], 0
    for r in _made(row):
        # Unique in the chat, which the model's own ids may not be, and in the shortest form that a provider asks for
        id = r["id"].replace("-", "")[:9]
        name = re.sub(r"[^a-zA-Z0-9_-]", "_", r.get("name") or r["tool"])[:64] or "tool"
        out.append(Message("assistant", _said(row["text"][at:r["at"]]), (ToolCall(id, name, r["args"]),)))
        out.append(Message("tool", json.dumps(_outcome(r)), call_id=id))
        at = r["at"]
    if last := _said(row["text"][at:]):
        out.append(Message("assistant", last))
    return out


def record(steps: list[dict]) -> str:
    """The steps as a note, for providers that don't take calls from earlier replies. It is JSON, so nothing in it can end it."""
    return f"[Index's record of your steps in the reply before: {json.dumps(steps)}]"
