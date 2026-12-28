import { Cloud, Monitor } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, hosted, type Agent, type Conversation, type Provider, type Rule, type Settings } from './api'
import { Avatar } from './Avatar'
import { ConfirmButton, Switch } from './ui'

/** Whether this is an ordinary browser tab and not an app window. */
export const inTab = () => matchMedia('(display-mode: browser)').matches
/** Whether some shortcuts use Alt instead of Ctrl. Not on a Mac: browsers there use Cmd, and Option types letters. */
export const tabKeys = () => inTab() && !/Mac/.test(navigator.platform)

const shortcuts = () => [
  ['Search and commands', 'Ctrl+K'], ...(inTab() ? [] : [['Find in this chat', 'Ctrl+F']]), ['New chat', 'Ctrl+Shift+O'], ['New agent', tabKeys() ? 'Alt+N' : 'Ctrl+N'], ['New group', tabKeys() ? 'Alt+Shift+N' : 'Ctrl+Shift+N'],
  ['Open an agent by its place in the sidebar', tabKeys() ? 'Alt+1 to 9' : 'Ctrl+1 to 9'], ['Previous or next in the sidebar', 'Alt+Up / Alt+Down'],
  ['Go to the message box', 'Ctrl+I'], ['Keyboard shortcuts', 'Ctrl+/'], ['Show or hide the sidebar', 'Ctrl+B'],
  ['Settings', 'Ctrl+,'], ['Stop a reply', 'Esc'], ['New line in a message', 'Shift+Enter'], ['Options for a chat or agent', 'Right-click'],
]

function ShortcutList() {
  return (
    <dl className="divide-y divide-line">
      {shortcuts().map(([label, keys]) => (
        <div key={label} className="flex justify-between gap-6 py-2"><dt className="text-muted">{label}</dt><dd className="flex-none">{keys}</dd></div>
      ))}
    </dl>
  )
}

export function ShortcutsDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => dialog.current?.showModal(), [])
  const close = () => dialog.current?.close()
  return (
    <dialog ref={dialog} aria-labelledby="shortcuts-title" onClose={onClose} onClick={(e) => e.target === e.currentTarget && close()}
      className="m-auto max-h-[85vh] w-full max-w-md overflow-y-auto rounded-3xl border border-line bg-raised text-fg shadow-2xl">
      <div className="px-8 py-7">
        <div className="mb-3 flex items-center justify-between">
          <h2 id="shortcuts-title" className="text-lg font-semibold">Keyboard shortcuts</h2>
          <button className="btn" onClick={close}>Close</button>
        </div>
        <ShortcutList />
      </div>
    </dialog>
  )
}

/** Says what quitting, or signing out of a hosted Index, would interrupt, and asks. */
export function LeaveDialog({ reasons, onLeave, onClose }: { reasons: string[]; onLeave: () => Promise<void>; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [problem, setProblem] = useState<string | null>(null)
  useEffect(() => dialog.current?.showModal(), [])
  return (
    <dialog ref={dialog} role="alertdialog" aria-labelledby="leave-title" aria-describedby="leave-text" onClose={onClose}
      className="m-auto w-full max-w-md rounded-3xl border border-line bg-raised text-fg shadow-2xl">
      <div className="px-8 py-7">
        <h2 id="leave-title" className="text-lg font-semibold">{hosted ? 'Sign out?' : 'Quit Index?'}</h2>
        <div id="leave-text" className="mt-2 text-muted">{reasons.map((r) => <p key={r}>{r}</p>)}</div>
        {problem && <p role="alert" className="mt-2">{problem}</p>}
        <div className="mt-6 flex justify-end gap-2">
          <button autoFocus className="btn" onClick={() => dialog.current?.close()}>Cancel</button>
          <button className="btn" onClick={() => onLeave().catch((e: Error) => setProblem(e.message))}>{hosted ? 'Sign out' : 'Quit Index'}</button>
        </div>
      </div>
    </dialog>
  )
}

/** Asks before agents may run commands without asking. */
function AlwaysRunDialog({ onConfirm, onClose }: { onConfirm: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => dialog.current?.showModal(), [])
  const close = () => dialog.current?.close()
  return (
    <dialog ref={dialog} role="alertdialog" aria-labelledby="always-title" aria-describedby="always-text" onClose={onClose}
      className="m-auto w-full max-w-md rounded-3xl border border-line bg-raised text-fg shadow-2xl">
      <div className="px-8 py-7">
        <h2 id="always-title" className="text-lg font-semibold">Run commands without asking?</h2>
        <p id="always-text" className="mt-2 text-muted">
          Agents could then run anything on this computer without asking you, including reading, changing or deleting any of your files. This includes routines, which run while you're away. A web page or app an agent reads could trick it into doing so.
        </p>
        <div className="mt-6 flex justify-end gap-2">
          <button autoFocus className="btn" onClick={close}>Cancel</button>
          <button className="btn" onClick={() => { close(); onConfirm() }}>Run without asking</button>
        </div>
      </div>
    </dialog>
  )
}

const EXECUTION = [
  ['ask', 'Ask every time', 'You approve each command and file change.'],
  ['never', 'Never', 'Agents can\'t run commands or use files.'],
  ['always', 'Run without asking', 'Agents can run anything on this computer, also in routines while you\'re away.'],
] as const

const HERE = Intl.DateTimeFormat().resolvedOptions().timeZone

/** The rules Auto review follows, of one kind. */
function Rules({ effect, title, placeholder, rules, onAdd, onRemove }: {
  effect: Rule['effect']; title: string; placeholder: string; rules: Rule[]
  onAdd: (effect: Rule['effect'], content: string) => Promise<boolean>; onRemove: (id: string) => void
}) {
  const [draft, setDraft] = useState('')
  const mine = rules.filter((r) => r.effect === effect)
  return (
    <div className="mt-5">
      <h3 className="mb-2 font-medium">{title}</h3>
      {mine.length > 0 && (
        <ul className="mb-2 divide-y divide-line border-y border-line">
          {mine.map((r) => (
            <li key={r.id} className="flex items-center gap-3 py-2">
              <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{r.content}</span>
              <button className="btn !h-8 !px-3 text-xs" aria-label={`Remove rule: ${r.content}`} onClick={() => onRemove(r.id)}>Remove</button>
            </li>
          ))}
        </ul>
      )}
      {mine.length >= 20 ? <p className="text-muted">That's the most rules of this kind. Remove one to add another.</p> : (
        <form className="flex gap-2" onSubmit={async (e) => { e.preventDefault(); if (await onAdd(effect, draft.trim())) setDraft('') }}>
          <input className="field" maxLength={1000} value={draft} onChange={(e) => setDraft(e.target.value)} placeholder={placeholder} aria-label={`New rule: ${title}`} />
          <button className="btn" disabled={!draft.trim()}>Add</button>
        </form>
      )}
    </div>
  )
}

export function SettingsPage({ settings, providers, agents, conversations, theme, onSettings, onTheme, onConnect, onShow, onDeleteAll }: {
  settings: Settings
  providers: Provider[]
  agents: Agent[]
  conversations: Conversation[]
  theme: 'dark' | 'light'
  onSettings: (patch: Partial<Settings>) => Promise<void>
  onTheme: () => void
  onConnect: () => void
  onShow: (item: { agent: string } | { conversation: string }) => void
  onDeleteAll: () => Promise<void>
}) {
  const [draft, setDraft] = useState(settings.name)
  const [rules, setRules] = useState<Rule[]>([])
  const [confirming, setConfirming] = useState(false)
  const [problem, setProblem] = useState<{ at: string; text: string } | null>(null)
  const execution = settings.execution ?? 'ask'
  const timezone = settings.timezone ?? HERE

  /** Runs a change and shows what went wrong next to the setting it belongs to. */
  const attempt = async (at: string, change: () => Promise<unknown>) => {
    setProblem(null)
    try {
      await change()
      return true
    } catch (e) {
      setProblem({ at, text: (e as Error).message })
      return false
    }
  }
  const save = (at: string, patch: Partial<Settings>) => void attempt(at, () => onSettings(patch))
  const failed = (at: string) => problem?.at === at && <p role="alert" className="mt-2">{problem.text}</p>
  const loadRules = () => api.get<Rule[]>('/rules').then(setRules)
  useEffect(() => { void attempt('review', loadRules) }, [])

  const notifying = !!settings.notifications && Notification.permission === 'granted' // on only if they can really appear
  const toggleNotifications = () => attempt('notifications', async () => {
    if (!notifying && (await Notification.requestPermission()) !== 'granted') {
      throw new Error("Your browser didn't allow notifications for Index. Allow them in the window's site settings, then try again.")
    }
    await onSettings({ notifications: !notifying })
  })
  const hiddenAgents = agents.filter((a) => a.hidden)
  const hiddenChats = conversations.filter((c) => c.hidden && !c.agent_id)

  return (
    <div className="flex-1 scroll-pt-14 overflow-y-auto px-6">
      <div className="mx-auto flex max-w-2xl flex-col gap-10 pb-12 pt-14">
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>

        <section>
          <h2 className="mb-3 font-semibold">Your name</h2>
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (draft.trim()) save('name', { name: draft.trim() }) }}>
            <input className="field" maxLength={60} required value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Your name" />
            <button className="btn" disabled={!draft.trim() || draft.trim() === settings.name}>Save</button>
          </form>
          <p className="mt-2 text-muted">Shown in the sidebar.{!hosted && ' It stays on this computer.'}</p>
          {failed('name')}
        </section>

        <section>
          <div className="mb-3 flex items-center justify-between gap-x-6 gap-y-3 max-sm:flex-col max-sm:items-start">
            <div>
              <h2 className="font-semibold">Models</h2>
              <p className="text-muted">{settings.execution_locked // only someone else's guest has this
                ? "Your chats and keys are on a machine in the Vercel account of this Index's owner, who could technically access everything stored there, including your keys. Messages go from there to the AI provider."
                : hosted
                ? 'Your chats and keys are on your private Vercel machine, where keys are kept encrypted. Messages go from there to the provider you pick.'
                : "Keys are kept in your system's credential store. Messages go straight from this computer to the provider you pick."}</p>
            </div>
            <button className="btn btn-primary" onClick={onConnect}>Connect models</button>
          </div>
          {providers.length > 0 && (
            <ul className="divide-y divide-line border-y border-line">
              {providers.map((p) => (
                <li key={p.id} className="flex items-center gap-3 py-3">
                  {p.local ? <Monitor size={16} className="text-muted" aria-label="Local" /> : <Cloud size={16} className="text-muted" aria-label="Cloud" />}
                  <span>{p.name}</span>
                  <span className="min-w-0 flex-1 truncate text-muted">{p.base_url}</span>
                </li>
              ))}
            </ul>
          )}
        </section>

        <section className="flex items-center justify-between">
          <h2 className="font-semibold">Appearance</h2>
          <button className="btn" onClick={onTheme}>{theme === 'dark' ? 'Use light theme' : 'Use dark theme'}</button>
        </section>

        <section>
          <div className="flex items-start justify-between gap-6">
            <div>
              <h2 className="font-semibold">Notifications</h2>
              <p className="text-muted">Shows a desktop notification when an agent finishes or needs approval while you're in another window.</p>
            </div>
            <Switch on={notifying} label="Notifications" onClick={toggleNotifications} />
          </div>
          {failed('notifications')}
        </section>

        {!settings.guest && <section>
          <div className="flex items-center justify-between gap-x-6 gap-y-3 max-sm:flex-col max-sm:items-stretch">
            <label htmlFor="timezone">
              <span className="block font-semibold">Timezone</span>
              <span className="text-muted">Used for the times of new routines.</span>
            </label>
            <select id="timezone" className="field bg-bg sm:!w-64" value={timezone} onChange={(e) => save('timezone', { timezone: e.target.value })}>
              {[...new Set([timezone, HERE, 'UTC', ...Intl.supportedValuesOf('timeZone')])].sort().map((z) => <option key={z} value={z}>{z.replaceAll('_', ' ')}</option>)}
            </select>
          </div>
          {failed('timezone')}
        </section>}

        {!settings.execution_locked && <fieldset>
          <legend className="font-semibold">{hosted ? "Commands on Index's machine" : 'Commands on this computer'}</legend>
          <p className="mb-3 text-muted">Lets agents run commands and work with files in their workspace folder. {hosted
            ? 'If you turn on commands or local apps, a harmful one can read your chats, pretend to be Index, and see what you type, including new API keys. Turning them off again may not undo that.'
            : 'A command can reach the whole computer, not only that folder.'}</p>
          {EXECUTION.filter(([value]) => !hosted || value !== 'always').map(([value, label, detail]) => (
            <label key={value} className="flex cursor-pointer items-start gap-3 py-1.5">
              <input type="radio" name="execution" className="mt-0.5 size-4 flex-none accent-current" checked={execution === value}
                onChange={() => (value === 'always' ? setConfirming(true) : save('execution', { execution: value }))} />
              <span>{label}<span className="block text-muted">{detail}</span></span>
            </label>
          ))}
          {failed('execution')}
        </fieldset>}

        {!settings.guest && !settings.act_alone_locked && <section>
          <div className="flex items-start justify-between gap-6">
            <div>
              <h2 className="font-semibold">Let agents work on their own</h2>
              <p className="text-muted">When this is on, agents do these things in your Google apps without asking: read, create files and change them in the same chat, write drafts, label mail, add events without guests, and open apps that are set to "When needed" on their page. They open Gmail and Google Calendar this way only for a task you started, and only if the chat hasn't read a web page, a file, mail or anything else from an app before. Google apps you haven't turned on or off for an agent count as "When needed". They still ask before anything else there, such as sharing, deleting or inviting people, and once per reply before changing any other file.</p>
            </div>
            <Switch on={!!settings.act_alone} label="Let agents work on their own" onClick={() => save('alone', { act_alone: !settings.act_alone })} />
          </div>
          {failed('alone')}
        </section>}

        {!settings.guest && <section>
          <div className="flex items-start justify-between gap-6">
            <div>
              <h2 className="font-semibold">Auto review</h2>
              <p className="text-muted">The agent's model checks each app action and asks you only when it seems needed. It can make mistakes. It never approves commands{!hosted && ' on this computer'} or changes in Google apps.</p>
            </div>
            <Switch on={!!settings.auto_review} label="Auto review" onClick={() => save('review', { auto_review: !settings.auto_review })} />
          </div>
          {failed('review')}
          {settings.auto_review && (
            <>
              <Rules effect="ask" title="Always ask me about" placeholder="Sending anything to people outside my team" rules={rules}
                onAdd={(effect, content) => attempt('review', () => api.post('/rules', { effect, content }).then(loadRules))}
                onRemove={(id) => void attempt('review', () => api.delete(`/rules/${id}`).then(loadRules))} />
              <Rules effect="allow" title="Fine without asking" placeholder="Reading my calendar" rules={rules}
                onAdd={(effect, content) => attempt('review', () => api.post('/rules', { effect, content }).then(loadRules))}
                onRemove={(id) => void attempt('review', () => api.delete(`/rules/${id}`).then(loadRules))} />
              <p className="mt-3 text-muted">If both kinds fit an action, Index asks you.</p>
            </>
          )}
        </section>}

        <section>
          <h2 className="mb-1 font-semibold">Hidden from the sidebar</h2>
          {hiddenAgents.length + hiddenChats.length === 0
            ? <p className="text-muted">Nothing is hidden. Right-click an agent or chat to hide it. Hidden items still show up in search.</p>
            : (
              <ul className="mt-3 divide-y divide-line border-y border-line">
                {hiddenAgents.map((a) => (
                  <li key={a.id} className="flex items-center gap-3 py-2">
                    <Avatar agent={a} size={28} />
                    <span className="flex-1 truncate">{a.name}</span>
                    <button className="btn !h-8 !px-3 text-xs" onClick={() => onShow({ agent: a.id })}>Show</button>
                  </li>
                ))}
                {hiddenChats.map((c) => (
                  <li key={c.id} className="flex items-center gap-3 py-2">
                    <span className="flex-1 truncate">{c.title || 'New chat'}</span>
                    <button className="btn !h-8 !px-3 text-xs" onClick={() => onShow({ conversation: c.id })}>Show</button>
                  </li>
                ))}
              </ul>
            )}
        </section>

        <section>
          <h2 className="mb-2 font-semibold">Keyboard shortcuts</h2>
          <ShortcutList />
        </section>

        <section className="flex items-center justify-between gap-6">
          <div>
            <h2 className="font-semibold">Delete all conversations</h2>
            <p className="text-muted">{hosted
              ? `Permanently erases every conversation from Index. Up to ${settings.execution_locked ? 9 : 7} backups and 3 machine snapshots can still hold old chats. Agents and providers stay.`
              : 'Permanently erases every conversation from this computer. Agents and providers stay.'}</p>
          </div>
          <ConfirmButton label="Delete all conversations" confirm="Delete everything?" className="btn" onConfirm={onDeleteAll}>Delete all</ConfirmButton>
        </section>
      </div>
      {confirming && <AlwaysRunDialog onConfirm={() => save('execution', { execution: 'always' })} onClose={() => setConfirming(false)} />}
    </div>
  )
}
