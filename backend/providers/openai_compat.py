"""Any endpoint that speaks the OpenAI chat completions API."""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import httpx

from .. import limits
from .base import Attached, Message, Model, ProviderError, Tool, ToolCall, Usage, too_often

TIMEOUT = httpx.Timeout(30, read=600)  # reasoning models can be silent for minutes
# ponytail: name heuristic, since /models does not say what a model is for. Any hidden model can still be typed by ID.
NOT_CHAT = ("embed", "whisper", "tts", "dall-e", "moderation", "realtime", "transcribe", "sora", "image", "audio")
# Google lists these too, but serves them through other APIs, or they make pictures and music
NOT_CHAT_GEMINI = ("live", "streaming", "genie", "omni", "decision", "deep-research", "antigravity", "nano-banana", "lyria")
RETRIES = 2  # after "too many requests"
MAX_WAIT = 60  # seconds before each; most limits are per minute
GEMINI = "generativelanguage.googleapis.com"
REASONING = "reasoning_content"  # DeepSeek answers 400 if this isn't sent back with the tool calls it led to


def _file(f: Attached, host: str | None) -> dict:
    if host == "api.mistral.ai":  # its own way for both
        kind = "image_url" if f.kind == "image" else "document_url"
        return {"type": kind, kind: f.url()}
    if f.kind == "image":
        return {"type": "image_url", "image_url": {"url": f.url()}}
    return {"type": "file", "file": {"filename": f.name, "file_data": f.url()}}


def _wire(m: Message, host: str | None = None) -> dict:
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
    if m.files:
        return {"role": m.role, "content": [*(_file(f, host) for f in m.files), {"type": "text", "text": m.content}]}
    return {"role": m.role, "content": m.content}


def _wait(headers: httpx.Headers, body: str) -> float | None:
    """How many seconds a "too many requests" says to wait, or None if waiting a little doesn't help."""
    if _used_up(body):
        return None
    found = re.search(r'"retryDelay":\s*"([\d.]+)s"', body) or re.search(r"retry in ([\d.]+)s", body)  # Gemini's two ways
    try:
        seconds = float(headers.get("retry-after") or found[1])
    except (TypeError, ValueError):
        return None
    return seconds + 1 if 0 <= seconds <= MAX_WAIT else None


def _used_up(body: str) -> bool:
    """Whether the limit isn't one per minute: credit at OpenAI, a day's requests at Gemini, or a model that the key can't use."""
    return "insufficient_quota" in body or re.search(r"per ?day|limit: 0\b", body, re.I) is not None


class OpenAICompatible:
    max_output: int | None = None  # tokens

    def __init__(self, name: str, base_url: str, key: str | None, transport: httpx.AsyncBaseTransport | None = None):
        self.name, self.base_url, self.key, self.transport = name, base_url.rstrip("/"), key, transport
        # DeepSeek answers 400 to calls from earlier replies without the reasoning of that time, which isn't saved
        self.host = urlsplit(self.base_url).hostname
        self.takes_past_calls = self.host != "api.deepseek.com"
        self.takes_pdf = self.host != GEMINI  # Google documents only images for this kind of address

    def _client(self) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {self.key}"} if self.key else {}
        return limits.http_client(headers=headers, timeout=TIMEOUT, transport=self.transport)

    def _error(self, status: int, body: bytes) -> ProviderError:
        try:
            data = json.loads(body)
            if isinstance(data, list):  # Gemini wraps errors in a list
                data = data[0]
            detail = data.get("error", data)
            message = detail.get("message") if isinstance(detail, dict) else str(detail)
        except (ValueError, AttributeError, IndexError):
            message = None
        text = body.decode("utf-8", "replace")
        limited, used_up = status == 429 or '"RESOURCE_EXHAUSTED"' in text, _used_up(text)
        if limited and not used_up:
            e = too_often(self.name)
        else:
            message = str(message or f"HTTP {status}")
            if self.key:
                message = message.replace(self.key, "[key]")
            e = ProviderError(f"{self.name}: {message[:500]}", status)
        if limited:
            refusal = "minute" if not used_up else "gone" if re.search(r"limit: 0\b", text) else "day"
            free = "free_tier" in text and not re.search(r"paid_?tier", text, re.I)
            if self.host == GEMINI and refusal == "day" and not free and re.search(r"per ?day", text, re.I):
                e = ProviderError(f"{self.name} doesn't take more requests with this key today. Google AI Studio shows your limits.", status)
            e.refusal, e.free = refusal, free
        elif status == 503 or '"UNAVAILABLE"' in text:
            e.refusal = "busy"
        elif status == 404:
            e.refusal = "gone"
        return e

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
        hidden = NOT_CHAT + NOT_CHAT_GEMINI if self.host == GEMINI else NOT_CHAT
        return sorted(
            (Model(i, name or i.removeprefix("models/")) for i, name in ids if not any(x in i.lower() for x in hidden)),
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
            + [_wire(m, self.host) for m in messages],
        }
        if self.host == "openrouter.ai" and any(f.kind == "pdf" for m in messages for f in m.files):
            # Otherwise it has the PDF read by a paid service for models that can't
            body["plugins"] = [{"id": "file-parser", "pdf": {"engine": "native"}}]
        if self.max_output:
            body["max_tokens"] = self.max_output
        if tools:
            body["tools"] = [
                {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.schema}}
                for t in tools
            ]
        waits = 0
        try:
            async with self._client() as client:
                while True:
                    wait = None
                    async with client.stream("POST", f"{self.base_url}/chat/completions", json=body) as res:
                        if res.status_code != 200:
                            raw = await res.aread()
                            # Some servers reject the usage option; they stream fine without it.
                            if res.status_code in (400, 422) and b"stream_options" in raw and "stream_options" in body:
                                del body["stream_options"]
                                continue
                            if res.status_code == 429 and waits < RETRIES:
                                wait = _wait(res.headers, raw.decode("utf-8", "replace"))
                            if wait is None:
                                raise self._error(res.status_code, raw)
                        else:
                            async for part in self._parse(res):
                                yield part
                            return
                    waits += 1
                    logging.getLogger(__name__).warning("Too many requests for %s: waiting %d seconds", model, wait)
                    await asyncio.sleep(wait)
        except httpx.HTTPError as e:
            raise ProviderError(f"Lost the connection to {self.name}") from e

    async def _parse(self, res: httpx.Response) -> AsyncIterator[str | Usage | ToolCall]:
        usage: Usage | None = None
        finish: str | None = None
        reasoning, done, length = "", False, 0
        keep_reasoning = urlsplit(self.base_url).hostname == "api.deepseek.com"
        calls: dict[int, dict] = {}  # tool calls arrive in pieces: an id and name, then the arguments in fragments
        async for line in res.aiter_lines():
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                done = True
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
                    length += len(text)
                    yield text
            if u := chunk.get("usage"):  # some servers send a running total with every chunk
                usage = Usage(u.get("prompt_tokens") or 0, u.get("completion_tokens") or 0, u.get("total_tokens") or 0)
        if usage:
            yield usage
        # Checked before the tool calls: one that was cut off may have lost some of its arguments.
        if not finish:  # an overloaded server can end the stream early without an error
            logging.getLogger(__name__).warning(  # without any of the reply
                "A stream ended without a finish reason: done %s, usage %s, %d characters, %d tool calls", done, usage is not None, length, len(calls),
            )
            raise ProviderError(f"{self.name}: the reply was cut off. Try again.")
        if finish == "length":
            if self.max_output:
                raise ProviderError(f"This reply was cut off: it reached this Index's limit of {self.max_output:,} tokens. Ask for the rest.")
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
