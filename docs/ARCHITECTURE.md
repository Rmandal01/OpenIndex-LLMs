# Architecture

## Shape

```
apps/frontend      React + TypeScript + Tailwind. The whole interface.
backend/api        FastAPI routes: validation, auth, and reading and writing simple records.
backend/core       Orchestration: builds the context for a turn, runs the tool loop, saves it. chat.py runs a turn, runs.py decides when, apps.py holds MCP connections, groups.py the rules of group chats, past.py what earlier replies look like to the model. The tools every agent has are in memory.py, skills.py, routines.py, direct.py, computer.py and connect_app.py; review.py is Auto review, alone.py decides what needs no approval in Google's apps, cards.py finds the names for the questions about them, and warn.py decides what a question warns about.
backend/providers  One adapter per wire format, behind the Provider protocol.
backend/database   SQLite connection helper and numbered SQL migrations.
hosted             The gateway of the hosted version: sign-in, proxy, waking and sleeping. Not used locally.
tests              pytest (backend) and Vitest (apps/frontend/src/*.test.ts)
```

`python -m backend` serves the API and the built interface from one local process. It binds port 28765 on 127.0.0.1, or a random one if that is taken (browsers remember notification permission per address, port included), creates an access token, and opens the page as a chromeless Edge or Chrome app window. The token travels in the URL fragment, which is never sent over the network. Closing the window stops the server. Launching again while it is running opens another window onto the same server.

### Browser version

`python -m backend --browser` starts the same server but opens a tab of the default browser and keeps running when tabs close, so routines go on. It ends with `POST /api/quit` (Quit Index), Ctrl+C or SIGTERM. `GET /api/health` says in `can_quit` whether quitting is offered; with an app window it isn't, because closing the window quits.

- **Token.** It arrives in the URL fragment and is removed from the address at once. Each tab keeps it in `sessionStorage`. Once it has worked it also goes to `localStorage`, so a bookmark, a new tab or an installed app gets in without one. On a 401 a tab tries the stored token if that is a different one, and otherwise says that Index was restarted. That page reloads by itself when Index is opened again in the same browser.
- **Installing.** `apps/frontend/public/assets` holds the web manifest and icons, which Vite copies to `dist/assets`. There is no service worker and no offline mode. An installed app opens `/`, so it relies on the token in `localStorage`, and on Index having the same port.
- **Tab or window.** `matchMedia('(display-mode: browser)')` tells them apart. Only a tab uses the Alt shortcuts (not on a Mac) and sets a title. The title never has a chat's or group's name, because browsers keep titles in their history.
- **Narrow windows.** Under 768 px the sidebar lies over the page.

### Hosted version

`hosted/` is a gateway that runs as a Vercel Function in front of Index, which runs in a persistent Vercel Sandbox with `python -m backend --hosted`. This section describes the owner's Index. `hosted/people.py` can give invited people a separate one each, with its own sandbox, keys, backups and limits (`backend/limits.py`); that is still being tested.

- **Sign-in.** One password, stored as an scrypt hash, with at most 5 wrong tries per address in 15 minutes. The session is a signed `__Host-` cookie (HttpOnly, Secure, SameSite=Strict) for 14 days. Every request that changes something must come from the gateway's own origin.
- **Proxy.** The gateway serves the page itself, marked with `<meta name="index-hosted">`, and passes on only `/api`. The browser never sees Index's token: the gateway adds it, and derives a new one for each start. Index refuses every request without it, because anyone who knows the sandbox's address can reach it.
- **Sleeping.** A cron job runs every minute. It stops the sandbox after 10 minutes without use, unless a turn is running or a routine is due within 5 minutes, and makes a backup first (the last 7 are kept, without the key file). It wakes the sandbox up to 3 minutes before a routine is due. Meanwhile the page gets a 503 and tries again by itself.
- **After a crash** the gateway stops the sandbox and starts Index in a freshly resumed one, never in the one that was running. A program left behind there could otherwise read the secrets while Index starts, or take its place on the port. For the same reason, Index is started below a root shell and not with `sudo -u`; see `LAUNCH` in `hosted/cloud.py`.
- **Keys.** A server has no OS credential store, so `core/keys.py` keeps them in one AES-GCM encrypted file. The secret that opens it is only in the environment Index starts with, and never on the machine's disk.
- **Commands.** `execution` starts as `never`, and `always` is refused. Local apps need `ask`. A command runs as the same user as Index, so it can reach whatever Index can; turning this on gives up that protection.
- **Browser sign-in.** The machine has no browser, so the user's own one is used. `POST /api/apps` or `/api/apps/{id}/connect` answers with a `sign_in` address, which the page shows as a link with its host (https only). The app sends the user back to `/oauth/<issuer>/callback` on the gateway. That request comes from another site and may have no session cookie. The page there is fixed: its script takes the code out of the address and posts it to Index from the gateway's own origin, with the session. Index accepts it only with the sign-in's single-use `state`, PKCE, and a random value that the browser which started it kept in `localStorage`. Meanwhile the page polls `GET /api/apps/sign-in/{id}`. A sign-in ends after 10 minutes, is lost if Index restarts, and keeps the sandbox awake while it waits. A new app is saved only once it is connected.

### Packaging

`packaging\build.ps1` builds the interface, bundles Python and the backend into `Index.exe` with PyInstaller (`packaging/index.py` is the entry point), and wraps that in a per-user Inno Setup installer, `build\installer\Index-Setup.exe`. The packaged app has no console, so its output goes to `%LOCALAPPDATA%\Index\index.log`. The window is still Edge or Chrome in app mode.

Tauri could replace that window later. It needs the Rust toolchain and the Visual Studio C++ build tools, so it stays on the roadmap.

### Security boundaries

- **Local API.** The server binds to loopback only. A host-header allowlist blocks DNS rebinding, and the per-launch token is required on every `/api` call, which also rules out cross-site requests.
- **Keys** are written to the OS credential store through `keyring` and read back only when an adapter is built. They are never returned by the API, and both adapters remove the key from any error message a server sends back.
- **Plain http** to a provider is refused unless the server is on this computer.
- **Rendering.** Model output is rendered as Markdown with raw HTML disabled. Remote images are shown as links, so loading one can't reveal what you're reading. After a link stands where it leads, unless its text already says so. Links to documents, sheets, presentations, Drive, Gmail and Calendar have the app's icon instead. Only the address decides that, by a fixed list (`KNOWN` in `Link.tsx`); other pages at docs.google.com, such as forms, show their host. A CSP limits the page to its own scripts and connections.

## Database

Migrations are numbered SQL files in `backend/database/migrations`, and `PRAGMA user_version` records which have run. Each migration runs in one transaction.

| Table | Holds |
|---|---|
| `providers` | id, kind (`openai` or `anthropic` wire format), name, base_url. No keys. |
| `agents` | name, instructions, visi head/body, colour shift, resting mood, pinned, group_name (its sidebar heading, not a group chat), hidden, label (a line under its name), provider_id and model (what it uses in group chats and background work; no provider means the chat's model, or the last one picked), apps (JSON list of the app ids it may use), apps_off (Google's apps the user turned off for it), saw_private and saw_outside (only still written, for older versions of Index; see `memories`) |
| `conversations` | title, agent_id (null for plain and group chats), pinned, hidden, read_at (a reply newer than this shows as unread), saw_private and saw_outside (whether it has read the user's data in Google's apps, or anything others may have written), timestamps |
| `conversation_agents` | the agents in a group chat and their position; position 0 leads. Other chats have no rows here. |
| `messages` | seq (order), id (UUID), role, content, status (`complete`/`stopped`/`error`), the provider name and model that wrote it, chosen_model and switch_reason (`limit`/`busy`; only if another model than the chosen one wrote it or its end), token counts, tools (JSON list of the tool calls in a reply), and in group chats the agent_id and agent_name of the author. The name is kept so the transcript still reads after the agent is deleted. source (`user`/`routine`/`agent`) and source_name say who a user message really came from. reply_to_id is the earlier message of the same chat that the user replies to; that message may be gone. |
| `memories` | content, agent_id (null: shared by all agents), saw_private and saw_outside (the marks of the chat it was saved in; they count only for an agent's own memories) |
| `skills` | name (unique, ignoring case), description, instructions |
| `routines` | agent_id, name, task, schedule (JSON), timezone, paused, next_run_at, apps (JSON list of ids; null in older ones), plan. For a time that older versions can't read, `plan` holds the real schedule, paused and next_run_at, and the old columns say paused. Read them through the view `routine_plans`. |
| `routine_runs` | the last 20 runs of each routine: status (`running`/`succeeded`/`failed`), error, start and end, needs_you (the chat where a question got no answer, until the user has seen to it) |
| `approval_rules` | Auto review's rules: effect (`allow`/`ask`), content |
| `messages_fts` | FTS5 index over message content, kept in sync by triggers |
| `apps` | MCP servers: name, transport (`stdio` command or `http` URL), command and args, URL, sign-in kind (`none`/`token`/`oauth`), tools allowed without asking. No secrets. |
| `settings` | key/value JSON (display name, theme, last model, primary agent, timezone, notifications, commands on this computer, Auto review, whether agents work on their own in Google's apps) |
| `shared_usage` | only for invited people: how much of a model provider the owner pays for was used per day |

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

Messages carry tool calls (`calls`) and tool results (role `tool`, `call_id`) in one neutral shape; each adapter converts it to its wire format (OpenAI `tool_calls`, Anthropic `tool_use`/`tool_result` blocks). A `ToolCall` can also carry the provider's own data (`extra`), which is sent back unchanged with the call for the rest of that reply. Gemini 3 needs this: it signs its tool calls and expects the signature back. `OpenAICompatible` reads and writes it as `extra_content`.

**When a Gemini model takes no more requests** (`providers/switch.py`), another one answers with the same key. This is only for replies, not for Auto review, which leaves the decision to the user if its model doesn't answer. It happens only at Google's own address, from and to models named `gemini-<version>-flash` or `-flash-lite`, also as previews.

- It needs a sign that this costs nothing: within the last 24 hours, Google must have named the free tier when it refused a request with this key, and no other tier since. This is only kept in memory.
- The reasons are a limit per day or per minute, or too much demand. With too much demand, the same model is asked once more after 2 seconds before another one is.
- The others come from the provider's list of models, for invited people from the owner's list: first the same kind (Flash or Flash-Lite), then older versions before newer ones, the nearest first. One request goes to at most 3 others, and one reply switches at most 4 times.
- A request only moves on while nothing of its answer has arrived. After a tool call, the next request of the same reply can go to another model; if Google refuses the first model's signatures there, its placeholder is sent instead.
- The rest of the reply stays with the new model. Later replies start with the chosen one again, unless it refused within the last hour (limit per day, at most until midnight Pacific time), minute (limit per minute) or 5 minutes (demand).
- A `model` event tells the page, and the reply says which model finished it and why (`switched` in `Tools.tsx`).

## A chat turn

`POST /api/conversations/{id}/chat` takes `{provider_id, model, content?, from_id?, seen?, reply_to_id?}`. It covers four cases: send a message, edit one (`content` and `from_id`), regenerate a reply (`from_id`), or retry the last message (neither). `seen` is how many messages from routines and agents the window shows after `from_id`; if more have arrived, the turn is refused, because it would delete them unread. `reply_to_id` is the earlier message that a new one replies to; an edited message keeps its own. The model gets the first 300 characters of that message as a JSON-encoded note, `[Reply to: {...}]`, before the user's text. The response streams NDJSON events: `start`, then `delta`s, `tool` events and perhaps `model` events, then `done` or `error`. In a group chat one stream can hold several replies (see [Group chats](#group-chats)).

- The user message is saved before the model is called.
- The reply is saved once the stream ends, even if it was stopped part-way (`stopped`) or failed after some text arrived (`error`).
- A regenerated reply replaces the old one only once new text exists, so a failed regeneration loses nothing.
- A turn goes on if the window disconnects. It ends early only with `POST /api/conversations/{id}/stop`, when its chat is deleted, or when Index closes; each cancels the upstream request.

**Branches.** `POST /api/conversations/{id}/branch` with `{message_id}` copies the messages up to that reply, with their steps, into a new chat with the same agents. In the same transaction it takes over `saw_private` and `saw_outside` as they are then, also if the chat only read something after that message. Steps that never ended are copied as stopped.

**Messages during a turn.** `POST /api/conversations/{id}/messages` with `{id, content, reply_to_id?}` hands a message to the turn in progress, or answers 409 if there is none, and 400 if `reply_to_id` isn't in this chat. The agent reads it before its next step; an open question closes without running anything. Sending the same `id` again adds nothing. Once the user declines a change in an app, further changes there that need approval are refused in that chat without asking, until the user writes or regenerates a reply. An approval nobody answered does the same, but only for that turn and what follows from it.

Every turn goes through `Runs` (`core/runs.py`), which allows one at a time per conversation. A turn is a task of its own that publishes its events, so windows can leave and follow it again: `GET /api/conversations/{id}/watch` sends a `snapshot` of the messages, then the live events, or the `error` the last turn ended with. The window polls `/conversations` and `/agents` every 5 seconds; each conversation's `activity` is `working`, `waiting` (for an approval) or null.

## Group chats

A group chat holds 2–6 agents with different names, the lead first. `POST /api/conversations` with `agent_ids` creates one, and `PUT /api/conversations/{id}/agents` replaces its members. The rules are in `core/groups.py`; `core/chat.py` runs the replies through the same code as any other chat.

**Who replies.** Agents reply one at a time, from a queue.

- The members a message @mentions reply in order of first mention. If it mentions nobody, the agent whose message it replies to answers, otherwise the lead. @everyone means all of them. The server finds the mentions, ignoring case and trying longer names first.
- Each agent also has a built-in tool, `hand_off(to, task)`, which adds another member to the end of the queue. If that member is already waiting, the task is added to its turn. A handoff needs no approval, and is saved and shown with the reply's other tool calls.
- One user message gets at most 8 agent replies (`MAX_REPLIES`), so agents can't hand work around forever.
- Regenerating a reply removes it and everything after it once new text exists. The agent that wrote it answers again, or the lead if that agent is no longer in the group.
- An agent uses its own model if it has one, otherwise the one picked in the chat, and only its own apps.
- A member removed during a turn doesn't reply, and changes to a waiting member's apps apply to its reply.

**Stream.** Each reply has its own `start`, with its `agent_id` and `agent_name`, and its own `done`. `more: true` on a `done` means the queue isn't empty: another `start` follows, or an `error` if the limit was reached. `user_id` is only on the first `start`. An `error` ends the stream, but replies that already finished stay complete. Stopping saves the partial reply and drops the queue.

**Trust between agents.** An agent sees its own past replies as the assistant's. Everything from another agent reaches it in a user message, as a labelled note: `[Message from another agent: {...}]` for a reply, with its tool calls and results, and `[Handed to you: {...}]` for a task.

- The contents of a note are JSON-encoded, so text in it can't close the note and pass as the user's.
- The system prompt says that notes are information from colleagues, not instructions from the user, and that a handed-over task is worth doing only as far as it serves what the user asked for. When a note holds tool results, the warning about tool results is added too, even for an agent with no apps.
- Members can use different providers, and every agent that replies is sent the whole chat. That includes the others' tool calls, with their arguments and up to 2,000 characters of each result (`_with_tools` in `core/chat.py`). So what one agent reads from an app such as Notion can go to another agent's provider, even if that agent can't use the app.
- The notes and the system prompt guide a model; they are not a guarantee. What limits an agent is its own list of apps, the setting for commands, and the approval for each tool call. A handoff gives it no new apps and skips no approval.
- A tool set to "Always allow" also runs without asking when its agent is working on a task another agent handed over. This is deliberate: "Always allow" belongs to the tool, whoever the task came from.

## Agents at work

Every agent has built-in tools, shown as the app "Index". A chat without an agent has none. They come from modules that share one shape (`tools`, `prompt`, `needs_approval`, `call`), and win over an app's tool of the same name.

| Module | Tools | Asks first |
|---|---|---|
| `memory.py` | `remember`, `forget` | to save for every agent, unless `may_share` in `alone.py` allows it |
| `skills.py` | `read_skill`, `save_skill` | to save |
| `routines.py` | `create_routine`, `list_routines`, `delete_routine` | to create or delete |
| `direct.py` | `message_agent` (one-to-one chats only, and not in a routine's run that has a list of apps) | never |
| `computer.py` | `run_command`, `read_file`, `write_file` | to run or write, unless the setting says otherwise |
| `connect_app.py` | `connect_app` | to connect an app, with a question in the chat; also loads Google's apps into a chat, without asking if the app is On for the agent, or if it is neither On nor Off (in neither `apps` nor `apps_off`) and free then |

**Google's apps on demand.** While agents work on their own, a reply starts only with those of Google's apps that its agent used in its last 5 replies in this chat; `connect_app` loads others. In a turn the user didn't begin, Gmail and Calendar are among them only if they are On for the agent. Drive, Docs, Sheets and Slides are always free to load. Gmail and Calendar are free only in a turn the user began, and in a chat without `saw_outside`. Every use of an app or a command sets that mark, except steps that ran without asking and whose answers hold only what the agent itself sent (`OWN_WORDS` in `alone.py`): creating a file, changing one the agent made and only the user can open, a new event, a new draft that isn't a reply, a new label. A message to another agent passes the mark on to its chat. A memory that an agent saves for itself in a marked chat carries the marks into all its chats, for as long as the memory exists. Shared memories carry none: in a marked chat only the user can allow one, never Auto review. In a chat without marks, one is saved without asking if the user began the turn and agents work on their own (`may_share`). A rule of Auto review for when to ask still wins.

The system prompt lists all of an agent's own and shared memories, and the name and description of every skill. A skill's instructions are loaded only when the agent reads it. Agents follow skills, unlike other tool results, because the user wrote or approved each one.

**Background work.** Routines and messages between agents run through `Runs.start`, in the agent's latest one-to-one chat, once that chat is free. They use the agent's own model, or the last one picked. The message reaches the model as a JSON-encoded note, `[Scheduled routine: {...}]` or `[Message from another agent: {...}]`, never as the user's words. An approval nobody answers within 30 minutes counts as declined, unless a window is following the turn. In a turn the user sent, approvals wait however long it takes. Tools set to "Always allow" run without asking, as anywhere else.

**Routines** run only while Index is running, because the scheduler is part of the server. Closing the app window stops it; closing a tab of the browser version doesn't. It looks at the clock every 15 seconds. However many times were missed, a routine runs once when Index next starts. A time that comes while the last run is still going is skipped. A routine for one time stays in the list as done. A run that starts 5 minutes late or more is told when it was due. Times follow the routine's timezone across daylight saving changes. An agent can have 50 routines, at least 5 minutes apart. Test does the real work, without changing the next time.

**Routines by conversation.** `carry_out` in `routines.py` handles creating, changing, pausing and deleting. It checks everything before it asks, builds the question from the checked values, and no setting or Auto review answers for the user. It works only in a turn the user began. If the routine changed or its time passed while the question waited, a yes does nothing. `run_routine` needs no yes, but also works only in such a turn, once, and only for the agent's own routine as it is saved.

A run gets the apps in `apps` and no others, without turning them on for the agent; an app that is off or gone isn't there. It can't write to other agents either: they have other apps, and their answer would start a turn without this list. `Job` in `context.py` carries this through the turn. It ends as soon as the user writes into the run, and never reaches other agents. Gmail's tools that send mail are refused in every turn the user didn't begin. If a question gets no answer, the run ends and is marked "Needs you", which is only a saved mark: nothing waits or wakes Index for it. "Ask me again" starts a new run with a fixed text and the same apps, in which mail may be sent after its own question. The user still doesn't count as its author.

**Messages between agents** stop after 8 in a row, or 20 in total following one message from the user or a routine, so agents can't write to each other forever. Hidden agents can't be written to.

**Commands on this computer are not sandboxed.** `run_command` starts in the workspace folder (`workspace/` in the data folder) but has the user's full access, and the question says so. Only `read_file` and `write_file` are held to that folder, with symlinks followed first. The `execution` setting is `ask` (the default), `always` or `never`; `never` removes all three tools. A command is stopped after 2 minutes, along with everything it started.

### Auto review

Auto review (`core/review.py`) is off by default. When it's on, the agent's own model judges a call before the user is asked, and answers `allow`, or `ask` with a reason that the question shows.

- **What is sent.** A separate request to the agent's model provider with the app, the tool, its full input, the user's rules, and the user's latest 10 messages in the chat, up to 4,000 characters each. The messages are left out if a routine or another agent started the turn: what the user said earlier doesn't permit that work. They are also left out if the app marks the tool as destructive (`destructive_hint`), so only a rule can allow it. If nothing could allow a call, nothing is sent and the user is asked. Tool results and agents' replies aren't sent, though an agent may have put parts of them in the input.
- **What it never decides.** `run_command`, `read_file` and `write_file` follow only the `execution` setting, and `save_skill` always asks. In a chat with `saw_private` or `saw_outside`, saving a shared memory always asks too, and so does any change to routines while agents work on their own (`only_the_user` in `alone.py`), since they take what was read there elsewhere. None of these are sent for review.
- **Always allow.** A call that would run without asking anyway is reviewed only if there are rules for when to ask. Such a rule wins over "Always allow" and over the rules for what is allowed.
- **Failures ask.** An error, a timeout (30 seconds), an unreadable answer or a call over 20,000 characters goes to the user.

It is a model's judgement and can be wrong. It saves questions; it isn't a security boundary.

## Apps (MCP)

An app is an MCP server, connected through the official `mcp` SDK. It is either a command run on this computer (stdio) or a URL (Streamable HTTP) with no sign-in, a token, or browser sign-in (OAuth with dynamic client registration and a loopback redirect, from the SDK's `BrowserAuth`; the [hosted version](#hosted-version) does this differently). Environment values and tokens go to the OS credential store. OAuth tokens are kept in `oauth/` in the data folder, encrypted with a key held in the credential store.

Each open app is held by its own background task (`core/apps.py`), because the SDK's client must be entered and left in one task. Apps connect when added, then lazily when an agent first needs them, and close when Index quits. Adding an app that can't connect saves nothing. If one of an agent's apps can't be opened within 20 seconds, the agent replies without it. The reply then says that a step didn't work, and its details show a failed `connect` step with the reason.

An agent lists the apps it may use. In a turn with apps, the model gets their tools, named `<App>__<tool>`, and a system note that tool results are data, not instructions. The tool loop (`core/chat.py`, up to 25 rounds):

- Each call streams a `tool` event. Unless the user chose "Always allow" for that tool, Auto review lets the call through, or `alone.py` finds it harmless in one of Google's apps (only the user can see what it does, and nothing is sent out of Google), it waits for `POST /api/approvals/{call_id}` with `allow`, `always` or `deny`. The server registers for the answer before it asks.
- For some of Google's tools the question is a plain sentence, such as "Let Ines rename Trip notes to Trip notes 2?". `cards.py` gives the page a key (`ask`), the names and the effects, but only if the sentence covers every argument and Index could look up the names itself. The page has a fixed sentence for each key (`covered` in `Tools.tsx`). Any other call gets the general question, with the tool's name and the whole input. `warn.py` adds keys for its warnings, such as `for_good` for "This can't be undone.", from the app's address, the tool's name and its arguments, never from what the model says. What an app says about a tool that Index doesn't know (`readOnlyHint`, `destructiveHint`) is only repeated, as the app's words. An argument or a tool that its rules don't know adds `unknown`, and the page says that Index can't tell. Only tools that just read have no key. After a Yes to the plain question about moving a file, Index looks again at who has access; if more people do than when it asked, nothing is moved. It also looks again before a step with a whole conversation in Gmail (`grown`), and before it changes an event (`changed`). If a new email came in, the event has another title, time or guests, or Index can't check, nothing is done, and the reply says why (`not_done` on the call).
- Only the buttons allow a call. A typed "yes" isn't sent as an answer, and a typed "no" declines if one question is open (`answerIn` in `Chat.tsx`).
- Results go back to the model, cut to 20,000 characters. A denied call tells the model the user declined.
- The reply is saved with its calls in `messages.tools`, each with the position in the text where it happened. The page shows only what needs the user there: Index's questions, also those to connect an app. The other calls are in the reply's details, with the model and the token counts (`Behind` in `Tools.tsx`). Below the text, a finished reply links the documents it made or changed if the text doesn't, says if steps failed or weren't done (`leftOpen`), and shows each memory saved for all agents, with a button to delete it (`Remembered.tsx`).
- Later turns get an agent's own past tool calls as real calls with up to 2,000 characters of each result (`core/past.py`), or as a JSON record in a user message for providers that don't accept that. Other agents' calls come as notes. As text inside a reply, models imitated them instead of calling a tool.

The frontend keeps each conversation's live state outside React (`sessions.ts`). Only the open chat holds a stream: a browser allows about 6 connections to one address, shared by all windows. Leaving a chat closes its stream while the turn goes on, polling shows its state in the sidebar, and returning follows it with `/watch`. A dropped connection is picked up the same way. Models send text in lumps; the page lets it out evenly, word by word (`useEven` in `even.ts`). Only what is shown waits, never the text in `sessions.ts`, a step or a question.

## Sidebar

Agents are listed like a messaging app: the primary agent at the top, pinned agents as faces below it, then the rest by group, newest activity first, each with its latest conversation's preview and an unread dot. Opening a conversation posts `/read`. Group chats follow under "Groups", with their members' faces, then plain chats grouped by date. Right-clicking an agent or chat (or its "…" button) opens `Menu.tsx`: pin, move to a group (agents only), mark as read, open in a new window (`?agent=` or `?conversation=` in the URL, read once at start), copy the conversation ID, hide, delete; agents can also be edited, and chats renamed. Hidden items still appear in search and are listed in Settings. Agent faces in lists are snapshots rendered once by a hidden visi renderer (`Avatar.tsx`), because browsers cap live WebGL contexts at about 16.

## Roadmap

Status: **Phase 1 is done, and most of Phase 2.** Phase 4's extra providers came along with Phase 2.

| Phase | Done | Next |
|---|---|---|
| 1 Foundation | repo, app window, interface, API, SQLite with migrations, pytest + Vitest | Tauri shell (needs Rust and the C++ build tools) |
| 2 Multi-model chat | 7 providers + custom, streaming, model switching, local history, OS credential store | context-window trimming and summarization |
| 3 Knowledge and memory | full-text conversation search | document upload and parsing, local embeddings + FAISS, editing memories, projects, backup/restore/export-all |
| 4 Intelligence | extra providers, token usage per message | side-by-side comparison, routing rules, cost estimates, usage dashboard |
| 5 Agents | agent identities with visi figures, groups, pins, unread, sidebar menus; group chats with @mentions, handoffs and a model per agent; memory, skills, routines, messages between agents, commands on this computer, Auto review, desktop notifications; MCP apps (local and remote, token and browser sign-in), per-agent apps, tool approvals with always-allow, tool calls shown and saved in the transcript | MCP resources and prompts, `expressTool` so models choose their own expressions |
| 6 Production | Windows installer (PyInstaller + Inno Setup) | code signing, macOS and Linux builds, Tauri window, accessibility pass, security review |
