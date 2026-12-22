# Architecture

## Shape

```
apps/frontend      React + TypeScript + Tailwind. The whole interface.
backend/api        FastAPI routes. Validation, auth and HTTP only; no business logic.
backend/core       Orchestration: builds the context for a turn, runs the tool loop, saves it. apps.py holds MCP connections.
backend/providers  One adapter per wire format, behind the Provider protocol.
backend/database   SQLite connection helper and numbered SQL migrations.
tests              pytest (backend) and Vitest (apps/frontend/src/*.test.ts)
```

`python -m backend` serves the API and the built interface from one local process. It binds a random port on 127.0.0.1, creates an access token, and opens the page as a chromeless Edge or Chrome app window. The token travels in the URL fragment, which is never sent over the network. Closing the window stops the server. Launching again while it is running opens another window onto the same server.

### Packaging

`packaging\build.ps1` builds the interface, bundles Python and the backend into `Index.exe` with PyInstaller (`packaging/index.py` is the entry point), and wraps that in a per-user Inno Setup installer, `build\installer\Index-Setup.exe`. The packaged app has no console, so its output goes to `%LOCALAPPDATA%\Index\index.log`. The window is still Edge or Chrome in app mode.

Tauri, which the spec asked for, would replace only that window. It needs the Rust toolchain and the Visual Studio C++ build tools, which aren't installed, so it stays on the roadmap.

### Security boundaries

- **Local API.** The server binds to loopback only. A host-header allowlist blocks DNS rebinding, and the per-launch token is required on every `/api` call, which also rules out cross-site requests.
- **Keys** are written to the OS credential store through `keyring` and read back only when an adapter is built. They are never returned by the API, and provider error messages have the key redacted.
- **Plain http** to a provider is refused unless the server is on this computer.
- **Rendering.** Model output is rendered as Markdown with raw HTML disabled. Remote images are shown as links, so loading one can't reveal what you're reading. A CSP limits the page to its own scripts and connections.

## Database

Migrations are numbered SQL files in `backend/database/migrations`, and `PRAGMA user_version` records which have run. Each migration runs in one transaction.

| Table | Holds |
|---|---|
| `providers` | id, kind (`openai` or `anthropic` wire format), name, base_url. No keys. |
| `agents` | name, instructions, visi head/body, colour shift, resting mood, pinned, group_name, hidden |
| `conversations` | title, agent_id (nullable), pinned, hidden, read_at (a reply newer than this shows as unread), timestamps |
| `messages` | seq (order), id (UUID), role, content, status (`complete`/`stopped`/`error`), the provider name and model that wrote it, and token counts |
| `messages_fts` | FTS5 index over message content, kept in sync by triggers |
| `apps` | MCP servers: name, transport (`stdio` command or `http` URL), command and args, URL, sign-in kind (`none`/`token`/`oauth`), tools allowed without asking. No secrets. |
| `settings` | key/value JSON (display name, theme, last model) |

Each message stores the model that wrote it, so a conversation can mix models and still show who said what.

## Provider interface

```python
class Provider(Protocol):
    async def validate(self) -> None: ...          # raises ProviderError if the key or endpoint fails
    async def models(self) -> list[Model]: ...     # discovered from the provider, never hardcoded
    def stream(self, model, system, messages, tools=()) -> AsyncIterator[str | Usage | ToolCall]: ...
```

Every error a user might see is a `ProviderError` with a readable message. There are two adapters:

- `OpenAICompatible` covers OpenAI, xAI, Gemini, DeepSeek, Mistral, OpenRouter and any custom server. It uses `httpx` and parses server-sent events. It asks for usage figures, and if a server rejects that option it retries without it.
- `Claude` uses the official `anthropic` SDK. It reads each model's output limit from the Models API.

Messages carry tool calls (`calls`) and tool results (role `tool`, `call_id`) in one neutral shape; each adapter converts it to its wire format (OpenAI `tool_calls`, Anthropic `tool_use`/`tool_result` blocks).

## A chat turn

`POST /api/conversations/{id}/chat` takes `{provider_id, model, content?, from_id?}`. It covers four cases: send a message, edit one (`content` and `from_id`), regenerate a reply (`from_id`), or retry the last message (neither). The response streams NDJSON events: `start`, then `delta`s, then `done` or `error`.

- The user message is saved before the model is called.
- The reply is saved once the stream ends, even if it was stopped part-way (`stopped`) or failed after some text arrived (`error`).
- A regenerated reply replaces the old one only once new text exists, so a failed regeneration loses nothing.
- Stopping is a client disconnect, which cancels the upstream request.

## Apps (MCP)

An app is an MCP server, connected through the official `mcp` SDK. It is either a command run on this computer (stdio) or a URL (Streamable HTTP) with no sign-in, a token, or browser sign-in (OAuth with dynamic client registration and a loopback redirect, from the SDK's `BrowserAuth`). Environment values and tokens go to the OS credential store. OAuth tokens are kept in `oauth/` in the data folder, encrypted with a key held in the credential store.

Each open app is held by its own background task (`core/apps.py`), because the SDK's client must be entered and left in one task. Apps connect when added, then lazily when an agent first needs them, and close when Index quits. Adding an app that can't connect saves nothing.

An agent lists the apps it may use. In a turn with apps, the model gets their tools, named `<App>__<tool>`, and a system note that tool results are data, not instructions. The tool loop (`core/chat.py`, up to 25 rounds):

- Each call streams a `tool` event. Unless the user chose "Always allow" for that tool, it waits for `POST /api/approvals/{call_id}` with `allow`, `always` or `deny`. The server registers for the answer before it asks.
- Results go back to the model, cut to 20,000 characters. A denied call tells the model the user declined.
- The reply is saved with its calls in `messages.tools`, each with the position in the text where it happened, so the transcript shows them in place.
- Later turns get past tool calls as text inside the reply, so a conversation can change model or agent whatever tools are available.

The frontend keeps each conversation's live state outside React (`sessions.ts`), so a reply keeps streaming when you look at another page.

## Sidebar

Agents are listed like a messaging app: pinned agents as faces at the top, then the rest by group, newest activity first, each with its latest conversation's preview and an unread dot. Opening a conversation posts `/read`. Plain chats follow, grouped by date. Right-clicking an agent or chat (or its "…" button) opens `Menu.tsx`: pin, move to a group, mark as read, open in a new window (`?agent=` or `?conversation=` in the URL, read once at start), copy the ID, hide, delete. Hidden items still appear in search and are listed in Settings. Agent faces in lists are snapshots rendered once by a hidden visi renderer (`Avatar.tsx`), because browsers cap live WebGL contexts at about 16.

## Roadmap

Status: **Phase 1 is done, and most of Phase 2.** Phase 4's extra providers came along with Phase 2.

| Phase | Done | Next |
|---|---|---|
| 1 Foundation | repo, app window, interface, API, SQLite with migrations, pytest + Vitest | Tauri shell (needs Rust and the C++ build tools) |
| 2 Multi-model chat | 7 providers + custom, streaming, model switching, local history, OS credential store | context-window trimming and summarization |
| 3 Knowledge and memory | full-text conversation search | document upload and parsing, local embeddings + FAISS, memory (inspect, edit, approve), projects, backup/restore/export-all |
| 4 Intelligence | extra providers, token usage per message | side-by-side comparison, routing rules, cost estimates, usage dashboard |
| 5 Agents | agent identities with visi figures, groups, pins, unread, sidebar menus; MCP apps (local and remote, token and browser sign-in), per-agent apps, tool approvals with always-allow, tool calls shown and saved in the transcript | MCP resources and prompts, `expressTool` so models choose their own expressions |
| 6 Production | Windows installer (PyInstaller + Inno Setup) | code signing, macOS and Linux builds, Tauri window, accessibility pass, security review |
