# index

Your intelligence, indexed.

Index is a private desktop workspace for AI models. Bring your own API key for any provider, chat with any of its models, switch models mid-conversation, and give agents a face. Everything you write stays in a database on your computer; messages go only to the model providers and apps you connect. Index runs in its own window or in a tab of your browser. You can also [host a private copy](#host-your-own) and reach it from any device.

## What works today

- **Any provider.** OpenAI, Anthropic, xAI, Google Gemini, DeepSeek, Mistral and OpenRouter are one click away. Any other OpenAI- or Anthropic-compatible server works through **Custom**, including servers running on your own computer (Ollama, LM Studio, llama.cpp).
- **Models are discovered, not hardcoded.** The picker lists the chat models each provider offers. You can also type any model ID.
- **Switch models mid-conversation.** The whole conversation goes to whichever model you pick next.
- **Another Gemini model steps in.** On Google's free tier, when a Gemini Flash or Flash-Lite model has reached its limit, and sometimes when it is overloaded, another Flash or Flash-Lite model that your key can use answers, and a line under the reply says so. It never switches to other kinds of models, to another provider, or once Google says the limit is a paid tier's.
- **Streaming replies**, with stop (Esc), regenerate, edit-and-resend, copy, and Markdown export.
- **Branch a chat.** Choose **Branch into a new chat** below a reply to try something else from there. The new chat has all messages up to that reply, and the old one stays as it is. If the old chat has read something from outside, Index is just as careful in the new one. An agent opens on its latest chat; find earlier ones with Ctrl+K.
- **Write while an agent works.** It reads your message at its next step. An open question closes, and what it asked about isn't done. If you decline a change in an app, agents can't ask for another change there in that chat until you write again.
- **Markdown, code and math.** Code blocks get syntax highlighting and copy buttons, and math is rendered with KaTeX.
- **Agents.** Each agent has a name, instructions and a [visi](https://github.com/joshkim456/visi) figure. The figure listens while you type, thinks while waiting, and moves while it replies.
- **Questions in the chat.** When something needs your OK, Index asks in the conversation, for example whether an agent may rename a file. Only the buttons allow it: typing "yes" doesn't. If one question is open, typing "no" declines it. The question also warns you, for example if a step can't be undone or gives other people access. If Index can't tell, as with most apps other than Google's, it says so, or repeats what the app says about the step.
- **Reply to a message.** Choose **Reply** below any message to answer that one. The agent then sees the beginning of it with yours, up to 300 characters.
- **Group chats.** Put 2–6 agents in one chat. Type @ to choose who answers, or reply to an agent's message; otherwise the group's lead answers. Agents answer one at a time and can hand work to each other, up to 8 replies per message. Each can use its own model and its own apps. Tools you always allow also run without asking when an agent is working on a task another agent handed it.
- **Memory.** Agents save lasting preferences, rules and facts, for themselves or for all agents, and use them in later chats. What one saves for all agents shows below its reply, with a button to delete it. What it saves for itself is in the reply's details. With "Let agents work on their own" on, an agent saves for all agents without asking if you started the task and no app or command has been used in the chat. Otherwise it needs approval. Click an agent's name in a chat to see its memories and delete any of them.
- **Library.** Click an agent's name in a chat to see the documents it made or changed and the links in its replies, newest first, each with a way back to the message it came from.
- **Skills.** Reusable instructions that all agents share. Write them on the Skills page or approve one an agent wants to save, and type @ in a message to point an agent to one.
- **Routines.** Tell an agent what should happen by itself, such as "every weekday at 9, sum up my mail" or "tomorrow at 3, remind me". Index shows you what it will do, when, and with which apps, and asks once. Its runs use only those apps, and can't write to other agents. Change, pause or stop it the same way, or on the Routines page, which also has the run history. The result comes into your chat with the agent. If a step needs your OK while you're away, the routine is marked "Needs you", and you can be asked again later. Runs never send from your Gmail while you're away. **Routines only run while Index is running.** If Index was closed at the time, a missed routine runs once when you open it again. The shortest interval is 5 minutes. Each run makes requests to your model, usually two or more, and adds a message to the chat, so on a free plan a routine that runs every few minutes can use up the day's requests, also for your chats.
- **Agents that message each other.** An agent can write to another agent, which works on it in its own chat and can write back.
- **Commands on this computer.** Agents can run commands, and read and write files in a workspace folder. **Commands run on your own computer with your access, not in a sandbox:** they start in the workspace folder but can read, change or delete anything you can. You approve each command and file change unless you choose otherwise in Settings, where you can also turn all of this off.
- **Auto review.** Off by default. When it's on, the agent's own model checks actions that would need your approval against what you asked for and your rules, and asks you only when it isn't sure. It can make mistakes. It never approves commands, file changes, or anything about routines. In a chat where an agent has used an app or a command, it also doesn't approve memories for all agents while "Let agents work on their own" is on. If an app marks a step as one that can delete or overwrite something, only your rules can approve it, not your messages. See [Privacy](#privacy) for what it sends.
- **A sidebar like a messaging app.** A primary agent at the top, and which agents are working or need your approval. Pinned agents as faces, agents in groups, latest message previews and unread dots. Right-click any agent or chat to pin it, mark it as read, open it in a new window, copy its conversation ID, hide it or delete it. Agents can also be edited, duplicated and moved between groups, and chats renamed. A duplicate has the same face, instructions, model and apps, but no chats, memories or routines, and Gmail and Google Calendar aren't **On** for it.
- **Apps (MCP).** Connect MCP servers: Notion, Linear, Atlassian, Sentry, Vercel, GitHub, Stripe, Google's apps ([set up once](#connect-google-apps)), a folder on this computer, web pages, or any server by command or URL. Choose which apps each agent can use. Agents ask before every tool call (or not, for tools you always allow, that Auto review lets through, or that ["Let agents work on their own"](#connect-google-apps) covers). While an agent works, a line in the chat says what it's doing. The finished reply shows its text, links to documents it made or changed, and a note if a step failed or wasn't done. Its **Details** button shows each call with its input and result, and the model that wrote the reply.
- **Windows installer.** `packaging\build.ps1` builds `Index-Setup.exe` (see below).
- **Search** across every conversation (Ctrl+K), along with commands and agents.
- **Find in this chat** searches the open one. Press Ctrl+F in the app window, or choose it in the Ctrl+K list. In a browser tab, Ctrl+F stays the browser's own.
- **Local and cloud are labelled.** A monitor icon means the model runs on this computer; a cloud icon means messages leave it.
- **Desktop notifications** when an agent finishes or needs approval while you're in another window. Turn them on in Settings.
- **Keyboard shortcuts.** Ctrl+/ lists them.
- **Dark and light themes.**

Planned, and not built yet: file attachments, a knowledge base, side-by-side model comparison, backup/restore, code signing, and macOS and Linux packages. See [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#roadmap).

## Run it

You need Python 3.12+ with [uv](https://docs.astral.sh/uv/), Node.js 20.19+ or 22.12+, and Microsoft Edge or Google Chrome (or Chromium on macOS and Linux). Without one of those browsers, Index opens in your default browser instead of its own window.

```sh
cd apps/frontend
npm install
npm run build
cd ../..
uv run python -m backend
```

Index opens in its own window. Click your name at the bottom left, choose **Connect models**, add a provider, pick a model, and start a chat.

### Use it in your browser

```sh
uv run python -m backend --browser
```

This opens Index in a tab of your default browser, with the same data and features. If Index is already running, it only opens another tab.

- **Closing the tab doesn't quit.** Index keeps running, and so do its routines. To quit, click your name at the bottom left and choose **Quit Index**, or press Ctrl+C in the terminal. If Index is cut off in the middle of a reply, for example because the power fails, that reply and its list of steps are missing afterwards, though steps in your apps may have been done. Look there before you ask again. Index never sends the same draft twice. A new draft with the same text is a new email, though, so look in Sent first.
- **Coming back.** While Index runs, you can bookmark <http://127.0.0.1:28765/> and open it in the same browser. After a restart, an old tab or bookmark says "Index was restarted" until you open Index with the command above again. If another program is using port 28765, Index picks a different port each time, and bookmarks won't work.
- **Only on this computer.** The address answers only here, not on your network or the internet. Index can read your chats, use your API keys and run commands you allow, so other devices must not reach it. For those, [host your own](#host-your-own).
- **Install it as an app.** Chrome and Edge can install it from the address bar. That gives it a window and an icon, but doesn't start Index: run the command first.
- **Some shortcuts differ**, because browsers keep Ctrl+N, Ctrl+Shift+N and Ctrl+1 to 9 for themselves. On Windows and Linux, use Alt+N for a new agent, Alt+Shift+N for a new group and Alt+1 to 9 to open an agent. An installed app uses the Ctrl keys. Ctrl+/ lists the right ones.
- **Tab titles** show the agent or page, not the names of chats and groups, because browsers keep titles in their history.

### Connect Google apps

Index can connect Google Calendar, Gmail, Drive, Docs, Sheets and Slides. Google doesn't let Index register itself, so you first make a client ID. You do this once, for all six.

1. Click your name at the bottom left, choose **Connect apps**, and choose **Connect** next to **Google**. Index shows the steps, with a link to Google's setup page.
2. Follow them, and make sure **Use this client for an AI-powered agent** is on at Google. Copy the client ID and secret into Index.
3. Choose **Connect**, sign in at Google and tick every permission. One sign-in covers all six apps. An app that lacks a permission stays off.

- **It works only for your own Google account.** A client made with this personal setup refuses everyone else's.
- **Agents do some things here without asking.** "Let agents work on their own" in Settings is on by default. It covers only Google's apps. Without asking, agents can:
  - read your mail, calendar and files
  - create documents, sheets, presentations, text files and folders, and change them later in the same chat. In a later reply, they ask first if someone else has access by then. In sheets, this includes sorting, simple filters, and charts made from the sheet's own cells
  - add events without guests to your main calendar, and change them in the same chat. **Adding events doesn't work yet:** Google asks for a confirmation that Index can't show, so the event isn't created
  - write plain-text mail drafts without Bcc, create labels, and set or remove your own labels, stars and "important"
  - open the Google apps that are set to **When needed** for them, if your Google sign-in covers them
- **Choose the apps for each agent.** On an agent's page, set each Google app to **On**, **When needed** or **Off**. When needed is the default: the agent opens the app when a task needs it. With "Let agents work on their own" off, there is only On and Off.
  - Gmail and Calendar are stricter. The agent opens them by itself only for a task you started, and only if the chat hasn't read a web page, a file, mail or anything else from an app before. Otherwise it asks you, as it does for an app that is off. If you agree, the app is set to On for that agent. Routines use the apps you agreed to when you set them up. Older ones, without such a list, can use Gmail and Calendar only if they are On.
  - Any use of an app or a command counts as reading, except what the agent does without asking you to make something new in Google: creating a file and writing in it, adding an event, writing a draft that isn't a reply, and creating a label. A message from another agent, or a memory the agent saved for itself, counts too if it came from a chat that had read something. Such a memory counts until you delete it.
- **Other changes still ask.** For any other document, agents ask once per reply before ordinary changes. They ask every time before adding images or unusual formulas, sharing, moving, copying, renaming or deleting files, inviting people, answering invitations, and archiving, marking as read or trashing mail. **Moving files or mail to the trash doesn't work yet, even if you agree:** Google asks for a confirmation that Index can't show, so nothing is moved. Before a change of an event, the question shows its time, its guests and what will be new. If its title, time or guests change before you answer, Index leaves the event alone and says so. For a series, or if Google doesn't show all the guests, you see the request as the agent wrote it instead. For a time without a time zone, the question assumes that your Google Calendar is set to the same time zone as Index.
- **One question can cover up to 20 steps of the same kind:** renaming files, moving files into one folder, archiving mail, or marking it as read. It lists every file or mail, and a yes counts only for those, once. A no also stops every other change in that app that would need your yes, until you write again. Only sending a mail would still ask. Shared files, moving a folder, and anything Index can't look up get a question of their own.
- **Sending from your Gmail always asks.** An agent can send a draft that is in your Gmail. Index reads the draft itself and shows you every address, the subject and the whole text. It asks each time, whatever your settings are, also with "Always allow" or Auto review. Google doesn't ask you as well: Index sends through Gmail's own interface for programs, which your sign-in allows. The mail goes out as plain text, without the draft's formatting. A draft with attachments, or one that Index can't show reliably, stays in Gmail, and you can send it there. Index sends only in a reply to a message you wrote, so never in a routine while you're away. If you ask to be asked again about a routine's open step, it can send then, after the same question. A sent mail can't be taken back. If the connection breaks at the wrong moment, Index says that the mail may have been sent, and doesn't try again. If the agent then writes a new draft with the same subject to the same people in that chat, the question says that such a mail may already have gone out.
- **For sending, the Gmail API has to be on** in your Google Cloud project, not only the Gmail MCP API. If it isn't, Index says so and links to the page.
- **To be asked before every change,** turn that setting off. You can't set changes in Google apps to "Always allow", and Auto review doesn't approve them. If Auto review is on, your "Always ask me about" rules also apply to what agents do on their own.
- **What an agent reads goes to its model provider.** Mail and shared documents can also contain hidden instructions meant to trick an agent, so read each approval. While "Let agents work on their own" is on, a chat in which an agent has read from a Google app is more careful: tools of other apps that you set to "Always allow" then ask once per app in every reply. This also goes for the chat of an agent that gets a message from there, and for older chats that used any app.
- **Ending access.** Choose **Disconnect Google**, or remove the last Google app. Index then deletes its sign-in and asks Google to end its access. To be sure, or if Google couldn't be reached, check [your Google account](https://myaccount.google.com/connections).

### Build the Windows installer

Also needs [Inno Setup 6](https://jrsoftware.org/isinfo.php) (`winget install JRSoftware.InnoSetup`).

```powershell
packaging\build.ps1
```

This writes `build\installer\Index-Setup.exe`, a per-user install that needs no administrator rights. Index still needs Edge or Chrome on the computer to have its own window. Conversations live in `%LOCALAPPDATA%\Index` and keys in Windows Credential Manager. Uninstalling leaves both, so reinstalling keeps everything. If the app fails to start, `%LOCALAPPDATA%\Index\index.log` has the error.

### Develop

Run these in two terminals, then open the link the first one prints:

```sh
uv run python -m backend --dev   # API on port 8765
npm --prefix apps/frontend run dev
```

Tests (the interface's need Node.js 22.12+, 24 or 26+):

```sh
uv run pytest
npm --prefix apps/frontend test
```

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains how Index is built, and [docs/DESIGN.md](docs/DESIGN.md) how it should look.

## Host your own

You can run a private Index on your own Vercel account and use it from any device. It is for you alone: you sign in with one password.

This part is for people who already know Vercel, because there is no step-by-step guide yet. The code can also make a separate Index for each person you invite (`hosted/people.py`), but that is still being tested, so don't rely on it yet.

**How it differs from Index on your computer**

- **Its data is separate.** Chats, agents, keys and settings don't sync with the Index on your computer.
- **Your data is on Vercel.** Chats are on a private machine in your Vercel account. API keys are kept there in an encrypted file.
- **It sleeps.** After about 10 minutes without use it stops, unless a reply is running or a routine is due soon. Opening it takes about 5 to 7 seconds then. It wakes up by itself for routines.
- **It costs money.** You need a Vercel Pro plan. Vercel charges for the time the machine is awake, even when it does nothing, and for storage. Frequent routines keep it awake. Your model providers charge separately.
- **Apps connect a little differently.** For apps such as Notion and Linear, **Connect** opens the app's own sign-in page in a new tab. You have 10 minutes to sign in there. The sign-in is kept in an encrypted file on the machine. Removing the app in Index deletes it, and also asks the service to end it if the service supports that. Backups don't include sign-ins, so after restoring one on a new machine you sign in to each app again. Vercel works only in Index on your computer. Files, Web pages and other apps that run a command need commands turned on (see below).
- **Models on your own computer** can't be reached from there.
- **Signing out only signs out that browser.** If you think someone copied your session, change the password; that signs out every device. To do that, run `hosted/auth.py` again, replace only `INDEX_PASSWORD_HASH`, and deploy again.
- **Erasing isn't immediate everywhere.** What questions show is saved with the chat in your Index, and in its backups. After you delete chats, up to 7 backups and 3 machine snapshots can still hold them, until newer ones replace those.

**Leave commands off.** Commands and apps that run on the machine are off by default there, and we recommend leaving them off. If you turn on commands or local apps, a harmful one can read your chats, pretend to be Index, and see what you type, including new API keys. Turning them off again may not undo that.

The code is in [`hosted/`](hosted). `hosted/provision.py` creates the machine or updates the code on it; chats survive sleeping and updates. Reload open tabs after an update: an older one may not take a yes to a newer kind of question. `hosted/auth.py` makes the password and the secrets, and prints them once. Keep the password in a password manager. `INDEX_SECRET_KEY` must stay the same, or the saved API keys can't be read. Vercel doesn't show it again, so if it is lost, enter your API keys again. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md#hosted-version) explains the design.

## Privacy

This is about Index on your computer. [Host your own](#host-your-own) says what is different there.

- Conversations, agents and settings live in `index.sqlite` in your local app data folder: `%LOCALAPPDATA%\Index` on Windows, `~/Library/Application Support/Index` on macOS, `~/.local/share/index` on Linux. Deleted conversations are overwritten, not just unlinked.
- API keys are stored only in your system's credential store (Windows Credential Manager, macOS Keychain, or Secret Service on Linux), never in the database or in logs.
- Agents in a group chat can use different providers, and each agent sees the whole chat: your messages, the other agents' replies, and their tool calls with up to 2,000 characters of each result. So what one agent reads from an app such as Notion can be sent to another agent's provider.
- An agent's memories and the names and descriptions of your skills are sent to its model provider with every message, and so are the files it reads and the output of its commands. Shared memories go to every agent's provider. Each request of an agent also says today's date and your timezone, such as Europe/Berlin.
- Auto review sends the agent's model provider one extra request for each action it checks: the app, the tool and its full input, your rules, and your latest 10 messages in that chat, up to 4,000 characters each. Your messages are left out when a routine or another agent started the work, and when the app marks the step as one that can delete or overwrite something. If no rule of yours could approve it then, nothing is sent. Commands, file changes and saving a skill are never sent for review, because you always decide those yourself or in Settings.
- The local server listens on 127.0.0.1 only, and every API request needs a token that is created fresh each launch.
- Index sends no telemetry. It connects only to the model providers and apps you connect, including an app's sign-in page. What runs on your computer can use the network too: commands you allow, and apps started by a command. The Files and Web pages apps download their server from npm or PyPI, and Web pages opens the addresses an agent gives it.
- What a question shows, such as file names or the subjects and senders of up to 20 emails, is saved with the chat on your computer and deleted with it. A branch of the chat has its own copy. Index doesn't send the question itself to the model.
- When you send a mail through an agent, your chat keeps the addresses and the subject, not the text that the question showed. If the agent wrote the draft in this chat, its text is there anyway, as part of that step. Index also keeps the draft's id, even after you delete the chat, so that no mail goes out twice.
