"""Any endpoint that speaks the OpenAI chat completions API."""

import json
import uuid
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import httpx

from .base import Message, Model, ProviderError, Tool, ToolCall, Usage

TIMEOUT = httpx.Timeout(30, read=600)  # reasoning models can be silent for minutes
# ponytail: name heuristic, since /models does not say what a model is for. Any hidden model can still be typed by ID.
NOT_CHAT = ("embed", "whisper", "tts", "dall-e", "moderation", "realtime", "transcribe", "sora", "image", "audio")
REASONING = "reasoning_content"  # DeepSeek answers 400 if this isn't sent back with the tool calls it led to


def _wire(m: Message) -> dict:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.call_id, "content": m.content}
    if m.calls:
        calls = [
            {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": json.dumps(c.args)},
             **({"extra_content": c.extra} if c.extra and REASONING not in c.extra else {})}
            for c in m.calls
        ]
        reasoning = next((c.extra[REASONING] for c in m.calls if c.extra and REASONING in c.extra), None)
        return {"role": "assistant", "content": m.content or None, "tool_calls": calls,
                **({REASONING: reasoning} if reasoning else {})}
    return {"role": m.role, "content": m.content}


class OpenAICompatible:
    def __init__(self, name: str, base_url: str, key: str | None, transport: httpx.AsyncBaseTransport | None = None):
        self.name, self.base_url, self.key, self.transport = name, base_url.rstrip("/"), key, transport

    def _client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        return httpx.AsyncClient(headers=headers, timeout=TIMEOUT, transport=self.transport)

    def _error(self, status: int, body: bytes) -> ProviderError:
        try:
            data = json.loads(body)
            if isinstance(data, list):  # Gemini wraps errors in a list
                data = data[0]
            detail = data.get("error", data)
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
        except (ValueError, AttributeError, IndexError):
            message = None
        message = str(message or f"HTTP {status}")
        if self.key:
            message = message.replace(self.key, "[key]")
        return ProviderError(f"{self.name}: {message[:500]}", status)

    async def _get(self, path: str) -> dict | list:
        try:
            async with self._client() as client:
                res = await client.get(self.base_url + path)
        except httpx.HTTPError as e:
            raise ProviderError(f"Couldn't reach {self.name} at {self.base_url}") from e
        if res.status_code != 200:
            raise self._error(res.status_code, res.content)
        try:
            return res.json()
        except ValueError as e:
            raise ProviderError(f"{self.name} didn't return JSON. Check the base URL.") from e

    async def validate(self) -> None:
        # OpenRouter's model list is public, so it would accept any key.
        await self._get("/key" if urlsplit(self.base_url).hostname == "openrouter.ai" else "/models")

    async def models(self) -> list[Model]:
        data = await self._get("/models")
        rows = (data.get("data") if isinstance(data, dict) else data) or []
        ids = [(m["id"], m.get("name")) for m in rows if isinstance(m, dict) and m.get("id")]
        return sorted(
            (Model(i, name or i.removeprefix("models/")) for i, name in ids if not any(x in i.lower() for x in NOT_CHAT)),
            key=lambda m: m.name.lower(),
        )

    async def stream(
        self, model: str, system: str, messages: list[Message], tools: list[Tool] = ()
    ) -> AsyncIterator[str | Usage | ToolCall]:
        body: dict = {
            "model": model,
            "stream": True,
            "stream_options": {"include_usage": True},
            "messages": ([{"role": "system", "content": system}] if system else [])
            + [_wire(m) for m in messages],
        }
        if tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
                for t in tools
            ]
        try:
            async with self._client() as client:
                while True:
                    async with client.stream("POST", f"{self.base_url}/chat/completions", json=body) as res:
                        if res.status_code != 200:
                            raw = await res.aread()
                            # Some servers reject the usage option; they stream fine without it.
                            if res.status_code in (400, 422) and b"stream_options" in raw and "stream_options" in body:
                                del body["stream_options"]
                                continue
                            raise self._error(res.status_code, raw)
                        async for part in self._parse(res):
                            yield part
                        return
        except httpx.HTTPError as e:
            raise ProviderError(f"Lost the connection to {self.name}") from e

    async def _parse(self, res: httpx.Response) -> AsyncIterator[str | Usage | ToolCall]:
        usage: Usage | None = None
        finish: str | None = None
        reasoning = ""
        keep_reasoning = urlsplit(self.base_url).hostname == "api.deepseek.com"
        calls: dict[int, dict] = {}  # tool calls arrive in pieces: an id and name, then the arguments in fragments
        async for line in res.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                break
            try:
                chunk = json.loads(data)
            except ValueError:
                continue
            if not isinstance(chunk, dict):
                continue
            if chunk.get("error"):
                raise self._error(200, data.encode())
            for choice in chunk.get("choices") or []:
                delta = choice.get("delta") or {}
                finish = choice.get("finish_reason") or finish
                for piece in delta.get("tool_calls") or []:
                    call = calls.setdefault(piece.get("index", len(calls)), {"id": "", "name": "", "args": "", "extra": None})
                    fn = piece.get("function") or {}
                    call["id"] = call["id"] or piece.get("id") or ""
                    call["name"] = call["name"] or fn.get("name") or ""
                    call["args"] += fn.get("arguments") or ""
                    call["extra"] = call["extra"] or piece.get("extra_content")
                if keep_reasoning:
                    reasoning += delta.get(REASONING) or ""
                text = delta.get("content")
                if isinstance(text, list):  # Mistral's reasoning models send typed parts
                    text = "".join(p.get("text", "") for p in text if p.get("type") == "text")
                if text:
                    yield text
            if u := chunk.get("usage"):  # some servers send a running total with every chunk
                usage = Usage(u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0)
        if usage:
            yield usage
        # Checked before the tool calls: one that was cut off may have lost some of its arguments.
        if not finish:  # an overloaded server can end the stream early without an error
            raise ProviderError(f"{self.name}: the reply was cut off. Try again.")
        if finish == "length":
            raise ProviderError(f"{self.name}: the reply hit the model's length limit")
        if finish == "content_filter":
            raise ProviderError(f"{self.name}: the reply was blocked by the provider's content filter")
        for call in calls.values():
            try:
                args = json.loads(call["args"] or "{}")
            except ValueError:
                args = {}  # the tool will report the missing arguments, and the model can try again
            yield ToolCall(
                call["id"] or f"call_{uuid.uuid4().hex[:12]}", call["name"], args if isinstance(args, dict) else {},
                {REASONING: reasoning} if reasoning else call["extra"],
            )
