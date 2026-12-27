"""Anthropic's Messages API, through the official SDK."""

from collections.abc import AsyncIterator

import anthropic

from .. import limits
from .base import Attached, Message, Model, ProviderError, Tool, ToolCall, Usage, too_often

MAX_OUTPUT = 64_000
DEFAULT_OUTPUT = 8192  # when the server doesn't say what the model can write


def _file(f: Attached) -> dict:
    kind = "image" if f.kind == "image" else "document"
    return {"type": kind, "source": {"type": "base64", "media_type": f.type, "data": f.base64()}}


def _wire(messages: list[Message]) -> list[dict]:
    """Our messages in the Messages API's shape. Tool results go back as user turns, several to one turn."""
    out: list[dict] = []
    for m in messages:
        if m.role == "tool":
            block = {"type": "tool_result", "tool_use_id": m.call_id, "content": m.content}
            last = out[-1] if out else None
            if last and last["role"] == "user" and isinstance(last["content"], list):
                last["content"].append(block)
            else:
                out.append({"role": "user", "content": [block]})
        elif m.calls:
            text = [{"type": "text", "text": m.content}] if m.content.strip() else []
            calls = [{"type": "tool_use", "id": c.id, "name": c.name, "input": c.args} for c in m.calls]
            out.append({"role": "assistant", "content": text + calls})
        elif m.role == "user" and out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list):
            out[-1]["content"] += [*map(_file, m.files), {"type": "text", "text": m.content}]  # results and what follows them are one message
        elif m.files:
            out.append({"role": m.role, "content": [*map(_file, m.files), {"type": "text", "text": m.content}]})
        else:
            out.append({"role": m.role, "content": m.content})
    return out


class Claude:
    def __init__(self, name: str, base_url: str, key: str | None):
        self.name, self.key = name, key
        own = {"http_client": limits.http2_client(timeout=anthropic.DEFAULT_TIMEOUT)} if limits.current.limited else {}
        self.client = anthropic.AsyncAnthropic(api_key=key or "", base_url=base_url, **own)

    def _error(self, e: anthropic.APIError) -> ProviderError:
        if isinstance(e, anthropic.AuthenticationError):
            return ProviderError(f"{self.name}: this API key isn't valid", 401)
        if isinstance(e, anthropic.RateLimitError):
            return too_often(self.name)  # the SDK has tried again already
        if isinstance(e, anthropic.APIStatusError):
            detail = e.body.get("error") if isinstance(e.body, dict) else None
            message = str((detail.get("message") if isinstance(detail, dict) else None) or f"HTTP {e.status_code}")
            if self.key:
                message = message.replace(self.key, "[key]")
            return ProviderError(f"{self.name}: {message[:500]}", e.status_code)
        return ProviderError(f"Couldn't reach {self.name}")

    async def validate(self) -> None:
        await self.models()

    async def models(self) -> list[Model]:
        try:
            return [Model(m.id, m.display_name or m.id) async for m in self.client.models.list()]
        except anthropic.APIError as e:
            raise self._error(e) from e
        except AttributeError as e:  # the SDK expects JSON and trips over anything else, like a web page
            raise ProviderError(f"{self.name} didn't return a model list. Check the base URL.") from e

    async def _max_tokens(self, model: str) -> int:
        try:
            info = await self.client.models.retrieve(model)
        except anthropic.APIStatusError as e:
            if e.status_code not in (404, 405):  # a custom server may not offer model details
                raise
            return DEFAULT_OUTPUT
        return min(MAX_OUTPUT, getattr(info, "max_tokens", None) or DEFAULT_OUTPUT)

    async def stream(
        self, model: str, system: str, messages: list[Message], tools: list[Tool] = ()
    ) -> AsyncIterator[str | Usage | ToolCall]:
        try:
            max_tokens = await self._max_tokens(model)
            async with self.client.messages.stream(
                model=model,
                max_tokens=max_tokens,
                system=system or anthropic.omit,
                messages=_wire(messages),
                tools=[{"name": t.name, "description": t.description, "input_schema": t.schema} for t in tools]
                or anthropic.omit,
                cache_control={"type": "ephemeral"},
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()
        except anthropic.APIError as e:
            raise self._error(e) from e
        u = final.usage
        cached = (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0)
        yield Usage(u.input_tokens + cached, u.output_tokens)
        for block in final.content:
            if block.type == "tool_use":
                yield ToolCall(block.id, block.name, dict(block.input or {}))
        if final.stop_reason == "refusal":
            raise ProviderError(f"{self.name}: the model declined this request")
        if final.stop_reason == "max_tokens":
            raise ProviderError(f"{self.name}: the reply hit the model's length limit")
