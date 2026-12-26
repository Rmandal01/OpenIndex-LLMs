import { Monitor, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, hosted, type App, type Settings } from './api'
import { Tile } from './Tile'
import { ConfirmButton } from './ui'

interface Preset {
  name: string
  description: string
  transport: App['transport']
  url?: string
  auth?: App['auth']
  command?: string
  args?: string[]
  folder?: boolean // asks for a folder, added as the last argument
  custom?: boolean
}

const HERE = hosted ? "Index's machine" : 'this computer'

// Each remote address was checked to answer as an MCP server that asks for sign-in.
// The two that download a server name its version, so a bad new release can't reach users by itself.
const PRESETS: Preset[] = [
  { name: 'Notion', description: 'Pages and databases in your workspace', transport: 'http', url: 'https://mcp.notion.com/mcp', auth: 'oauth' },
  { name: 'Linear', description: 'Issues, projects and cycles', transport: 'http', url: 'https://mcp.linear.app/mcp', auth: 'oauth' },
  { name: 'Atlassian', description: 'Jira issues and Confluence pages', transport: 'http', url: 'https://mcp.atlassian.com/v1/mcp', auth: 'oauth' },
  { name: 'Sentry', description: 'Errors and performance issues', transport: 'http', url: 'https://mcp.sentry.dev/mcp', auth: 'oauth' },
  { name: 'Vercel', description: 'Projects, deployments and logs', transport: 'http', url: 'https://mcp.vercel.com', auth: 'oauth' },
  { name: 'GitHub', description: 'Repositories, issues and pull requests. Needs a personal access token', transport: 'http', url: 'https://api.githubcopilot.com/mcp/', auth: 'token' },
  { name: 'Stripe', description: 'Payments, customers and invoices. Needs a secret or restricted key', transport: 'http', url: 'https://mcp.stripe.com', auth: 'token' },
  { name: 'Files', description: `Read and write files in one folder on ${HERE}. Needs Node.js`, transport: 'stdio', command: 'npx', args: ['-y', '@modelcontextprotocol/server-filesystem@2.4.3'], folder: true },
  { name: 'Web pages', description: 'Fetch web pages and read them as text. Needs uv', transport: 'stdio', command: 'uvx', args: ['mcp-server-fetch==2026.12.11'] },
  { name: 'Custom', description: `Any MCP server: a command that runs on ${HERE}, or a URL`, transport: 'stdio', custom: true },
]

/** Splits a command line into words. Double quotes keep spaces together; backslashes are kept as they are. */
export function splitCommand(line: string): string[] {
  return [...line.matchAll(/"([^"]*)"|(\S+)/g)].map((m) => m[1] ?? m[2])
}

const connectedTo = (apps: App[], p: Preset) =>
  !p.custom && apps.some((a) => (p.url ? a.url === p.url.replace(/\/$/, '') || a.url === p.url : a.command === p.command && a.args[0] === p.args?.[0]))

interface Form { preset: Preset; name: string; transport: App['transport']; command: string; env: string; url: string; auth: App['auth']; token: string; folder: string }

const BROWSER = 'app-sign-in' // in localStorage; the gateway's callback page reads and deletes it
const INTERRUPTED = 'The sign-in was interrupted. Try again.' // what Index says if it was restarted meanwhile
/** A hosted Index answers with this when the user has to sign in to the app first. */
interface SignIn { id: string; url: string }
interface SignInResult { state: 'waiting' | 'connected' | 'failed' | 'cancelled'; error: string | null }

export function AppsTab({ apps, query, onChanged }: { apps: App[]; query: string; onChanged: () => Promise<void> }) {
  const [form, setForm] = useState<Form | null>(null)
  const [busy, setBusy] = useState<string | null>(null) // the id (or 'new') of the app being connected
  const [error, setError] = useState<string | null>(null)
  const [commands, setCommands] = useState(!hosted) // a hosted Index runs local apps only if commands are allowed
  useEffect(() => { if (hosted) api.get<Settings>('/settings').then((s) => setCommands(s.execution === 'ask'), () => {}) }, [])
  const [signIn, setSignIn] = useState<SignIn | null>(null)
  const link = useRef<HTMLAnchorElement>(null)
  useEffect(() => link.current?.focus(), [signIn]) // it may appear below the visible part of the list
  const waiting = useRef<AbortController | null>(null)
  useEffect(() => () => waiting.current?.abort(), []) // the sign-in itself goes on, and the app is listed once it's done
  const matches = (p: { name: string; description?: string }) => `${p.name} ${p.description ?? ''}`.toLowerCase().includes(query)

  const start = (p: Preset) => {
    setError(null)
    setForm({
      preset: p, name: p.custom ? '' : p.name, transport: p.custom && !commands ? 'http' : p.transport, command: p.command ? [p.command, ...(p.args ?? [])].join(' ') : '',
      env: '', url: p.url ?? '', auth: p.auth ?? 'none', token: '', folder: '',
    })
  }

  const run = async (id: string, work: () => Promise<unknown>) => {
    setBusy(id)
    setError(null)
    try {
      await work()
      await onChanged()
      return true
    } catch (e) {
      setError((e as Error).message)
      await onChanged()
      return false
    } finally {
      setBusy(null)
    }
  }

  /** Connects an app. When hosted, one with browser sign-in first needs the user to follow a link, and this waits until they're done there. */
  const connect = async (app: { name: string; auth: App['auth'] }, path: string, body: object) => {
    if (!hosted || app.auth !== 'oauth') return void (await api.post(path, body))
    const { signal } = (waiting.current = new AbortController())
    const browser = crypto.randomUUID() // the page the user returns to sends it back, to show it's the same browser
    localStorage.setItem(BROWSER, browser)
    try {
      const answer = await api.post<App | { sign_in: SignIn }>(path, { ...body, browser })
      if (!('sign_in' in answer)) return // still signed in
      const { id, url } = answer.sign_in
      if (signal.aborted) return void api.delete(`/apps/sign-in/${id}`).catch(() => {})
      // The app's server chose this address, and a javascript: link would run in this page.
      if (!URL.canParse(url) || new URL(url).protocol !== 'https:') throw new Error(`${app.name} gave a sign-in address that isn't safe to open`)
      setSignIn({ id, url })
      const end = Date.now() + 11 * 60_000 // Index gives up after 10
      while (Date.now() < end) {
        await new Promise((r) => { setTimeout(r, 2000); signal.addEventListener('abort', r) })
        if (signal.aborted) return
        const { state, error } = await api.get<SignInResult>(`/apps/sign-in/${id}`).catch((e: Error): SignInResult => {
          if (e.message === INTERRUPTED) throw e
          return { state: 'waiting', error: null } // asleep or out of reach for a moment
        })
        if (state === 'connected') return
        if (state === 'cancelled') throw new Error('The sign-in was cancelled. You can try again.')
        if (state === 'failed') throw new Error(error ?? `Couldn't connect to ${app.name}. Try again.`)
      }
      throw new Error("The sign-in wasn't finished in time. Try again.")
    } finally {
      setSignIn(null)
    }
  }

  const giveUp = () => {
    if (signIn) void api.delete(`/apps/sign-in/${signIn.id}`).catch(() => {})
    waiting.current?.abort()
  }

  const signingIn = signIn && (
    <p role="status" className="text-xs text-muted">
      <a ref={link} className="text-sm text-fg underline" href={signIn.url} target="_blank" rel="noopener noreferrer">Continue to {new URL(signIn.url).host}</a>
      <span className="block">Sign in there, then come back here. Index is waiting for you.</span>
    </p>
  )

  const submit = async (f: Form) => {
    const words = [...splitCommand(f.command), ...(f.preset.folder ? [f.folder.trim()] : [])]
    const env = Object.fromEntries(f.env.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
      const at = l.indexOf('=')
      return at > 0 ? [l.slice(0, at).trim(), l.slice(at + 1)] : [l, '']
    }))
    const body = f.transport === 'stdio'
      ? { name: f.name, transport: 'stdio', command: words[0] ?? '', args: words.slice(1), env }
      : { name: f.name, transport: 'http', url: f.url, auth: f.auth, token: f.token }
    if (await run('new', () => connect(f, '/apps', body))) setForm((now) => (now?.preset === f.preset ? null : now)) // another may have been opened after Cancel
  }

  return (
    <div className="overflow-y-auto px-8 pb-8">
      <p className="mb-5 text-muted">
        Apps give agents tools: reading your issues, searching your files, fetching pages. Choose which apps each agent can use on its page. Agents ask before each tool call.
      </p>

      {apps.filter(matches).length > 0 && (
        <section className="mb-6">
          <h3 className="mb-2 font-semibold">Connected</h3>
          <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
            {apps.filter(matches).map((a) => (
              <div key={a.id} className="py-2.5">
                <div className="flex items-center gap-3">
                  <Tile name={a.name} url={a.url} />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">{a.name}{a.transport === 'stdio' && <Monitor size={12} className="text-muted" aria-label={`Runs on ${HERE}`} />}</span>
                    <span className="block truncate text-xs text-muted" title={a.error ?? undefined}>
                      {busy === a.id ? (a.auth === 'oauth' && (!hosted || signIn) ? 'Finish signing in in your browser' : 'Connecting')
                        : a.state === 'connected' ? `${a.tools.length} ${a.tools.length === 1 ? 'tool' : 'tools'}` : a.state === 'error' ? `Not connected: ${a.error}` : 'Connects when an agent uses it'}
                    </span>
                  </span>
                  <button className="icon-btn" aria-label={`Reconnect ${a.name}`} title="Reconnect" disabled={!!busy}
                    onClick={() => run(a.id, () => connect(a, `/apps/${a.id}/connect`, {}))}><RefreshCw size={14} className={busy === a.id ? 'animate-spin' : ''} /></button>
                  <ConfirmButton label={`Remove ${a.name}`} confirm="Remove?" className="btn !h-8 !px-3 text-xs"
                    onConfirm={() => run(a.id, () => api.delete(`/apps/${a.id}`))}>Remove</ConfirmButton>
                </div>
                {busy === a.id && signIn && (
                  <div className="mt-1 flex items-center justify-between gap-2 pl-[52px]">
                    {signingIn}
                    <button className="btn !h-8 !px-3 text-xs" onClick={giveUp}>Cancel</button>
                  </div>
                )}
                {a.always_allow.length > 0 && (
                  <p className="mt-1 pl-[52px] text-xs text-muted">
                    Runs without asking: {a.always_allow.join(', ')}.{' '}
                    <button className="underline hover:text-fg" onClick={() => run(a.id, () => api.patch(`/apps/${a.id}`, { always_allow: [] }))}>Ask again</button>
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      <section>
        <h3 className="mb-2 font-semibold">Apps</h3>
        {PRESETS.filter(matches).length === 0 && <p className="py-4 text-muted">No app matches “{query}”.</p>}
        <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
          {PRESETS.filter(matches).map((p) => {
            const editing = form?.preset === p
            const off = !p.custom && p.transport === 'stdio' && !commands
            return (
              <div key={p.name} className={editing ? 'py-2.5 sm:col-span-2' : 'py-2.5'}>
                <div className="flex items-center gap-3">
                  <Tile name={p.name} url={p.url ?? ''} />
                  <span className="min-w-0 flex-1">
                    <span className="block">{p.name}</span>
                    <span className={`block text-xs text-muted ${editing ? '' : 'truncate'}`} title={p.description}>{p.description}</span>
                    {off && <span className="block text-xs text-muted">Needs commands turned on in Settings. We recommend leaving them off.</span>}
                  </span>
                  {connectedTo(apps, p) && !editing
                    ? <span className="text-xs text-muted">Connected</span>
                    : !editing && <button className="btn !h-8 !px-3 text-xs" disabled={off} onClick={() => start(p)}>Connect</button>}
                </div>
                {editing && form && (
                  <form className="mt-3 flex flex-col gap-2 sm:pl-[52px]" onSubmit={(e) => { e.preventDefault(); void submit(form) }}>
                    {p.custom && (
                      <div className="grid gap-2 sm:grid-cols-2">
                        <input autoFocus required maxLength={80} className="field" placeholder="Name" aria-label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                        <select className="field" aria-label="How it connects" value={form.transport} onChange={(e) => setForm({ ...form, transport: e.target.value as App['transport'] })}>
                          {commands && <option className="bg-raised" value="stdio">A command on {HERE}</option>}
                          <option className="bg-raised" value="http">A URL</option>
                        </select>
                      </div>
                    )}
                    {form.transport === 'stdio' && p.custom && (
                      <>
                        <input required className="field font-mono text-xs" placeholder='npx -y some-mcp-server "C:\My folder"' aria-label="Command"
                          value={form.command} onChange={(e) => setForm({ ...form, command: e.target.value })} />
                        <textarea rows={2} className="field resize-none font-mono text-xs" aria-label="Environment variables" placeholder={'Environment variables, one per line (optional)\nAPI_KEY=...'}
                          value={form.env} onChange={(e) => setForm({ ...form, env: e.target.value })} />
                        <p className="text-xs text-muted">{hosted
                          ? "This runs the command on Index's private Vercel machine, where it can reach your chats and API keys. Only add servers you trust. Environment variables are kept encrypted there."
                          : "This runs the command on your computer with your permissions. Only add servers you trust. Environment variables are kept in the system's credential store."}</p>
                      </>
                    )}
                    {p.folder && (
                      <input autoFocus required className="field font-mono text-xs" placeholder={hosted ? '/home/index/files' : 'C:\\Users\\you\\Documents'} aria-label="Folder"
                        value={form.folder} onChange={(e) => setForm({ ...form, folder: e.target.value })} />
                    )}
                    {form.transport === 'http' && (
                      <div className="flex flex-col gap-2 sm:flex-row">
                        {p.custom && (
                          <>
                            <input required type="url" className="field" placeholder="https://example.com/mcp" aria-label="URL" value={form.url} onChange={(e) => setForm({ ...form, url: e.target.value })} />
                            <select className="field sm:w-48" aria-label="Sign-in" value={form.auth} onChange={(e) => setForm({ ...form, auth: e.target.value as App['auth'] })}>
                              <option className="bg-raised" value="none">No sign-in</option>
                              <option className="bg-raised" value="oauth">Sign in with browser</option>
                              <option className="bg-raised" value="token">Token</option>
                            </select>
                          </>
                        )}
                        {form.auth === 'token' && (
                          <input autoFocus={!p.custom} required type="password" autoComplete="off" className="field" aria-label="Token"
                            placeholder={p.custom ? 'Token' : `${p.name} ${p.name === 'GitHub' ? 'personal access token' : 'key'}`} value={form.token} onChange={(e) => setForm({ ...form, token: e.target.value })} />
                        )}
                      </div>
                    )}
                    {form.auth === 'oauth' && form.transport === 'http' && !signIn && <p className="text-xs text-muted">{hosted
                      ? 'You sign in on its own page. Connect gives you the link.'
                      : `Connecting opens ${p.custom ? 'the server\'s' : `${p.name}'s`} sign-in page in your browser.`}</p>}
                    {busy === 'new' && signingIn}
                    <div className="flex justify-end gap-2">
                      <button type="button" className="btn" onClick={() => { if (busy === 'new') giveUp(); setForm(null); setError(null) }}>Cancel</button>
                      <button className="btn btn-primary" disabled={!!busy}>
                        {busy === 'new' ? (form.auth === 'oauth' && form.transport === 'http' && (!hosted || signIn) ? 'Waiting for sign-in' : 'Connecting') : 'Connect'}
                      </button>
                    </div>
                    {error && <p role="alert">{error}</p>}
                  </form>
                )}
              </div>
            )
          })}
        </div>
      </section>
      {error && !form && <p role="alert" className="mt-4">{error}</p>}
    </div>
  )
}
