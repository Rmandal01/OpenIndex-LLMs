# index

Your intelligence, indexed.

Index is a private desktop workspace for AI models. Bring your own API key for any provider, chat with any of its models, switch models mid-conversation, and give agents a face. Everything you write stays in a database on your computer; messages go only to the provider you pick.

## What works today

- **Any provider.** OpenAI, Anthropic, xAI, Google Gemini, DeepSeek, Mistral and OpenRouter are one click away. Any other OpenAI- or Anthropic-compatible server works through **Custom**, including servers running on your own computer (Ollama, LM Studio, llama.cpp).
- **Models are discovered, not hardcoded.** The picker lists what each provider offers. You can also type any model ID.
- **Switch models mid-conversation.** The whole conversation goes to whichever model you pick next.
- **Streaming replies**, with stop (Esc), regenerate, edit-and-resend, copy, and Markdown export.
- **Markdown, code and math.** Code blocks get syntax highlighting and copy buttons, and math is rendered with KaTeX.
- **Agents.** Each agent has a name, instructions and a [visi](https://github.com/joshkim456/visi) figure. The figure listens while you type, thinks while waiting, and moves while it replies.
- **A sidebar like a messaging app.** Pinned agents as faces, agents in groups, latest message previews and unread dots. Right-click any agent or chat to pin, move, mark as read, open in a new window, copy its ID, hide or delete it.
- **Apps (MCP).** Connect MCP servers: Notion, Linear, Atlassian, Sentry, Vercel, GitHub, Stripe, a folder on this computer, web pages, or any server by command or URL. Choose which apps each agent can use. Agents ask before every tool call (or not, for tools you always allow), and each call shows in the chat with its input and result.
- **Windows installer.** `packaging\build.ps1` builds `Index-Setup.exe` (see below).
- **Search** across every conversation (Ctrl+K), along with commands and agents.
- **Local and cloud are labelled.** A monitor icon means the model runs on this computer; a cloud icon means messages leave it.
- **Dark and light themes.**

Planned, and not built yet: file attachments, a knowledge base, memory, side-by-side model comparison, backup/restore, code signing, and macOS and Linux packages. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#roadmap).

## Run it

You need Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node.js 20+, and Microsoft Edge or Google Chrome.

```sh
cd apps/frontend
npm install
npm run build
cd ../..
uv run python -m backend
```

Index opens in its own window. Click your name at the bottom left, choose **Connect models**, add a provider, pick a model, and start a chat.

### Build the Windows installer

Also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

```powershell
packaging\build.ps1
```

This writes `build\installer\Index-Setup.exe`, a per-user install that needs no administrator rights. Index still needs Edge or Chrome on the computer to draw its window. Conversations live in `%LOCALAPPDATA%\Index` and keys in Windows Credential Manager. Uninstalling leaves both, so reinstalling keeps everything. If the app fails to start, `%LOCALAPPDATA%\Index\index.log` has the error.

### Develop

Run these in two terminals, then open the link the first one prints:

```sh
uv run python -m backend --dev   # API on port 8765
npm --prefix apps/frontend run dev
```

Tests:

```sh
uv run pytest
npm --prefix apps/frontend test
```

## Privacy

- Conversations, agents and settings live in `index.sqlite` in your local app data folder (`%LOCALAPPDATA%\Index` on Windows). Deleted conversations are overwritten, not just unlinked.
- API keys are stored only in your system's credential store (Windows Credential Manager, macOS Keychain, or Secret Service on Linux), never in the database or in logs.
- The local server listens on 127.0.0.1 only, and every request needs a token that is created fresh each launch.
- Index sends no telemetry. The only network traffic is to the providers you connect.
