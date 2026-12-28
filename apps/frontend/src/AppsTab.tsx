import { Monitor, RefreshCw } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, hosted, type App, type Settings } from './api'
import { agree, GOOGLE_APPS, GoogleConsent, list, mustAgree, type GoogleClient } from './google'
import { isSafe, newBrowser, openTab } from './signIn'
import { reveal as visible } from './format'
import { Tile } from './Tile'
import { ConfirmButton, CopyButton } from './ui'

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
  google?: boolean // needs the user's own client ID
  note?: string // shown before connecting
  limited?: { description: string; note: string } // instead of these two on an Index of a friend or a guest
  localOnly?: boolean // refuses the sign-in address of a hosted Index
}

const google = (name: string, server: string, description: string): Preset =>
  ({ name, description, transport: 'http', url: `https://${server}mcp.googleapis.com/mcp/v1self`, auth: 'oauth', google: true })

const HERE = hosted ? "Index's machine" : 'this computer'

// Each remote address was checked to answer as an MCP server that asks for sign-in.
// Google's list their tools to anyone, and ask for sign-in only when one is called.
// The two that download a server name its version, so a bad new release can't reach users by itself.
export const PRESETS: Preset[] = [
  { name: 'Notion', description: 'Pages and databases in your workspace', transport: 'http', url: 'https://mcp.notion.com/mcp', auth: 'oauth' },
  { name: 'Linear', description: 'Issues, projects and cycles', transport: 'http', url: 'https://mcp.linear.app/mcp', auth: 'oauth' },
  { name: 'Atlassian', description: 'Jira issues and Confluence pages', transport: 'http', url: 'https://mcp.atlassian.com/v1/mcp', auth: 'oauth' },
  { name: 'Sentry', description: 'Errors and performance issues', transport: 'http', url: 'https://mcp.sentry.dev/mcp', auth: 'oauth' },
  { name: 'Vercel', description: 'Projects, deployments and logs', transport: 'http', url: 'https://mcp.vercel.com', auth: 'oauth', localOnly: true },
  { name: 'GitHub', description: 'Repositories, issues and pull requests. Needs a personal access token', transport: 'http', url: 'https://api.githubcopilot.com/mcp/', auth: 'token' },
  { name: 'Stripe', description: 'Payments, customers and invoices. Needs a secret or restricted key', transport: 'http', url: 'https://mcp.stripe.com', auth: 'token' },
  google('Google Calendar', 'calendar', 'Read, create and change events, but currently not delete them'),
  { ...google('Gmail', 'gmail', 'Search, read, label, trash, draft and send mail'),
    note: "Google will ask for permission to read, write and send mail. Index sends a mail only after you said yes to it. It shows you the whole mail and asks every time. Google itself doesn't ask again.",
    limited: {
      description: 'Search, read, label, trash and draft mail, but currently not send it',
      note: 'Google will ask for permission to read, write and send mail. Index currently gets no tool for sending.',
    } },
  google('Google Drive', 'drive', 'Find and read files, create, move and trash them'),
  google('Google Docs', 'docs', 'Read and edit documents'),
  google('Google Sheets', 'sheets', 'Read and edit spreadsheets'),
  google('Google Slides', 'slides', 'Read and edit presentations'),
  { name: 'Files', description: `Read and write files in one folder on ${HERE}. Needs Node.js`, transport: 'stdio', command: 'npx', args: ['-y', '@modelcontextprotocol/server-filesystem@2.4.3'], folder: true },
  { name: 'Web pages', description: 'Fetch web pages and read them as text. Needs uv', transport: 'stdio', command: 'uvx', args: ['mcp-server-fetch==2026.12.11'] },
  { name: 'Custom', description: `Any MCP server: a command that runs on ${HERE}, or a URL`, transport: 'stdio', custom: true },
]

/** What the page says about an app. Friends and guests can't send mail. */
export const about = (p: Preset, limited: boolean): Pick<Preset, 'description' | 'note'> => limited && p.limited || p

/** All of Google's apps share one sign-in, so they are connected together. */
const GOOGLE: Preset = { name: 'Google', description: '', transport: 'http', auth: 'oauth', google: true }
export const isGoogle = (a: App) => PRESETS.some((p) => p.google && p.url === a.url)

/** Splits a command line into words. Double quotes keep spaces together; backslashes are kept as they are. */
export function splitCommand(line: string): string[] {
  return [...line.matchAll(/"([^"]*)"|(\S+)/g)].map((m) => m[1] ?? m[2])
}

const connectedTo = (apps: App[], p: Preset) =>
  p.custom ? undefined : apps.find((a) => (p.url ? a.url === p.url.replace(/\/$/, '') || a.url === p.url : a.command === p.command && a.args[0] === p.args?.[0]))

const MAX_ERROR = 300

/** What went wrong with an app. Its server may have written that, and at any length. */
const inShort = (error: string) => {
  const text = [...visible(error)]
  return text.slice(0, MAX_ERROR).join('') + (text.length > MAX_ERROR ? '…' : '')
}

/** Google's apps share one sign-in, which has its own button. */
export const needsSignIn = (a: App) => a.state === 'error' && !!a.sign_in_needed && !isGoogle(a)

interface Form { preset: Preset; name: string; transport: App['transport']; command: string; env: string; url: string; auth: App['auth']; token: string; folder: string
  client: GoogleClient | null; setup: boolean; clientId: string; secret: string // for Google's apps: the saved client, and the one being entered
}
const googleSetup = (c: GoogleClient) =>
  `https://console.cloud.google.com/auth/overview/personal?apis=ws,wsmcp,tasksmcp&clientType=${c.redirect_uri ? 'web' : 'desktop'}&isAgent=true`
const focus = (el: HTMLElement | null) => el?.focus()
const reveal = (el: HTMLElement | null) => el?.scrollIntoView({ block: 'nearest' }) // a long form can end below the visible part

const INTERRUPTED = 'The sign-in was interrupted. Try again.' // what Index says if it was restarted meanwhile
/** A hosted Index answers with this when the user has to sign in to the app first. */
interface SignIn { id: string; url: string }
interface SignInResult { state: 'waiting' | 'connected' | 'failed' | 'cancelled'; error: string | null }

export function AppsTab({ apps, query, limited, onChanged, onSignedOut }: { apps: App[]; query: string; limited: boolean; onChanged: () => Promise<void>; onSignedOut: (signedOut: boolean) => void }) {
  const [form, setForm] = useState<Form | null>(null)
  const [busy, setBusy] = useState<string | null>(null) // the id (or 'new') of the app being connected
  const [error, setError] = useState<string | null>(null)
  const [commands, setCommands] = useState(!hosted) // a hosted Index runs local apps only if commands are allowed
  useEffect(() => { if (hosted) api.get<Settings>('/settings').then((s) => { setCommands(s.execution === 'ask'); setLocked(!!s.execution_locked) }, () => setLocked(false)) }, [])
  const [locked, setLocked] = useState<boolean | null>(hosted ? null : false) // null until it's known
  const [signIn, setSignIn] = useState<SignIn | null>(null)
  const link = useRef<HTMLAnchorElement>(null)
  useEffect(() => link.current?.focus(), [signIn]) // it may appear below the visible part of the list
  const waiting = useRef<AbortController | null>(null)
  useEffect(() => () => waiting.current?.abort(), []) // the sign-in itself goes on, and the app is listed once it's done
  const [google, setGoogle] = useState<GoogleClient | null>(null)
  const [unknown, setUnknown] = useState(false) // Google's state couldn't be loaded
  const loadGoogle = () => api.get<GoogleClient>('/google-client').then((c) => { setGoogle(c); setUnknown(false) }, () => setUnknown(true))
  useEffect(() => { void loadGoogle() }, [])
  const [consenting, setConsenting] = useState<{ client: GoogleClient; form: Form | null } | null>(null) // no form: only the text is new
  const [accessLeft, setAccessLeft] = useState(false) // Google didn't confirm that Index's access has ended
  const matches = (p: { name: string; description?: string }) => `${p.name} ${p.description ?? ''}`.toLowerCase().includes(query)

  const start = (p: Preset, replace = false) => {
    setError(null)
    setAccessLeft(false)
    setForm({
      preset: p, name: p.custom ? '' : p.name, transport: p.custom && !commands ? 'http' : p.transport, command: p.command ? [p.command, ...(p.args ?? [])].join(' ') : '',
      env: '', url: p.url ?? '', auth: p.auth ?? 'none', token: '', folder: '',
      client: null, setup: false, clientId: '', secret: '',
    })
    if (p.google) api.get<GoogleClient>('/google-client').then(
      (client) => setForm((now) => (now?.preset === p ? { ...now, client, setup: replace || !client.client_id } : now)),
      (e: Error) => setError(e.message),
    )
  }

  const run = async (id: string, work: () => Promise<unknown>) => {
    setBusy(id)
    setError(null)
    try {
      await work()
      await Promise.all([onChanged(), loadGoogle()])
      return true
    } catch (e) {
      setError((e as Error).message)
      await Promise.all([onChanged(), loadGoogle()])
      return false
    } finally {
      setBusy(null)
    }
  }

  /** When hosted, browser sign-in needs a tab, opened during the click. */
  const tabFor = (app: { name: string; auth: App['auth'] }) => (hosted && app.auth === 'oauth' ? openTab(app.name) : null)

  /** Connects an app. When hosted, one with browser sign-in first needs the user to follow a link, and this waits until they're done there. */
  const connect = async (app: { name: string; auth: App['auth'] }, path: string, body: object, tab = tabFor(app)) => {
    if (!tab) return void (await api.post(path, body))
    const { signal } = (waiting.current = new AbortController())
    try {
      const answer = await api.post<App | { sign_in: SignIn }>(path, { ...body, browser: newBrowser() })
      if (!('sign_in' in answer)) return // still signed in
      const { id, url } = answer.sign_in
      if (signal.aborted) return void api.delete(`/apps/sign-in/${id}`).catch(() => {})
      if (!isSafe(url)) throw new Error(`${app.name} gave a sign-in address that isn't safe to open`)
      setSignIn({ id, url })
      tab.go(url)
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
      tab.close()
      setSignIn(null)
    }
  }

  const giveUp = () => {
    if (signIn) void api.delete(`/apps/sign-in/${signIn.id}`).catch(() => {})
    waiting.current?.abort()
  }

  const signingIn = signIn && (
    <p role="status" className="text-xs text-muted">
      <a ref={link} className="btn btn-primary mb-1.5 text-sm" href={signIn.url} target="_blank" rel="noopener noreferrer">Continue to {new URL(signIn.url).host}</a>
      <span className="block">If no new tab opened, use this button. Sign in there, then come back here.</span>
    </p>
  )

  const submit = async (f: Form, agreed: GoogleClient | null = null) => {
    if (!agreed && mustAgree(f.client)) return setConsenting({ client: f.client!, form: f })
    const words = [...splitCommand(f.command), ...(f.preset.folder ? [f.folder.trim()] : [])]
    const env = Object.fromEntries(f.env.split('\n').map((l) => l.trim()).filter(Boolean).map((l) => {
      const at = l.indexOf('=')
      return at > 0 ? [l.slice(0, at).trim(), l.slice(at + 1)] : [l, '']
    }))
    const body = f.transport === 'stdio'
      ? { name: f.name, transport: 'stdio', command: words[0] ?? '', args: words.slice(1), env }
      : { name: f.name, transport: 'http', url: f.url, auth: f.auth, token: f.token }
    const work = async () => {
      const tab = tabFor(f) // before saving the client, which could take too long for the browser to still allow a tab
      if (agreed) {
        const client = await agree(agreed).catch((e: Error) => { tab?.close(); throw e })
        setForm((now) => (now?.preset === f.preset ? { ...now, client } : now))
      }
      if (f.setup) {
        const client = await api.put<GoogleClient>('/google-client', { client_id: f.clientId.trim(), client_secret: f.secret.trim() })
          .catch((e: Error) => { tab?.close(); throw e })
        setForm((now) => (now?.preset === f.preset ? { ...now, client, setup: false, clientId: '', secret: '' } : now))
      }
      await (f.preset === GOOGLE ? connect(f, '/google', {}, tab) : connect(f, '/apps', body, tab))
    }
    if (await run('new', work)) setForm((now) => (now?.preset === f.preset ? null : now)) // another may have been opened after Cancel
  }

  const connectedGoogle = apps.filter(matches).some(isGoogle) || (matches(GOOGLE) && !!google?.google?.signed_in)
  const offered = google?.apps ?? GOOGLE_APPS
  const signedIn = !!google?.google?.signed_in
  const missing = google?.google?.missing ?? []
  const signedOut = google?.google?.signed_in === false // its apps stay in the list, but none of them works
  useEffect(() => onSignedOut(signedOut), [signedOut])
  const lacking = useRef<HTMLParagraphElement>(null)
  useEffect(() => lacking.current?.scrollIntoView({ block: 'nearest' }), [missing.join(), apps.length]) // it may be below the visible part of the list
  const entry = { ...GOOGLE, description: `${list(offered)}, with one sign-in` }
  /** Until Google is signed in, its apps are one entry. After that, each one that was removed can be added back. */
  const shown = [
    ...((google || unknown) && offered.length && (!signedIn || form?.preset === GOOGLE) && matches(entry) ? [GOOGLE] : []),
    ...PRESETS.filter((p) => matches(p) && (locked === false || p.custom || (p.transport === 'http' && !p.localOnly)) && (!p.google || (signedIn && offered.includes(p.name) && !missing.includes(p.name) && !connectedTo(apps, p)))),
  ]
  const remove = (path: string) => async () => {
    const { access_left } = (await api.delete<{ access_left?: boolean } | null>(path)) ?? {}
    setAccessLeft(!!access_left && (path === '/google' || apps.some((a) => path.endsWith(a.id) && isGoogle(a))))
  }

  return (
    <div className="overflow-y-auto px-8 pb-8">
      <p className="mb-5 text-muted">
        Apps give agents tools: reading your issues, searching your files, fetching pages. Choose which apps each agent can use on its page. Agents ask before a tool runs, unless your settings let it run without asking.
      </p>

      {(apps.filter(matches).length > 0 || connectedGoogle) && (
        <section className="mb-6">
          <h3 className="mb-2 font-semibold">Connected</h3>
          <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
            {apps.filter(matches).map((a) => (
              <div key={a.id} className="py-2.5">
                <div className="flex items-center gap-3">
                  <Tile name={a.name} url={a.url} />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">{a.name}{a.transport === 'stdio' && <Monitor size={12} className="text-muted" aria-label={`Runs on ${HERE}`} />}</span>
                    <span className="block text-xs text-muted [overflow-wrap:anywhere]">
                      {busy === a.id ? (a.auth === 'oauth' && (!hosted || signIn) ? 'Finish signing in in your browser' : 'Connecting')
                        : signedOut && isGoogle(a) ? 'Sign in to Google first' : a.state === 'connected' ? `${a.tools.length} ${a.tools.length === 1 ? 'tool' : 'tools'}` : a.state === 'error' ? (needsSignIn(a) ? 'Not connected. Sign in again to use it.' : <>Not connected: <bdi>{inShort(a.error ?? '')}</bdi></>) : 'Connects when an agent uses it'}
                    </span>
                  </span>
                  {!isGoogle(a) && !needsSignIn(a) && <button className="icon-btn" aria-label={`Reconnect ${a.name}`} title="Reconnect" disabled={!!busy}
                    onClick={() => run(a.id, () => connect(a, `/apps/${a.id}/connect`, {}))}><RefreshCw size={14} className={busy === a.id ? 'motion-safe:animate-spin' : ''} /></button>}
                  <ConfirmButton label={`Remove ${a.name}`} confirm="Remove?" className="btn -mr-3 !h-8 !border-transparent !px-3 text-xs text-muted hover:text-fg"
                    onConfirm={() => run(a.id, remove(`/apps/${a.id}`))}>Remove</ConfirmButton>
                </div>
                {needsSignIn(a) && !(busy === a.id && signIn) && (
                  <div className="mt-1.5 pl-[52px]">
                    <button className="btn !h-8 !px-3 text-xs" disabled={!!busy} onClick={() => run(a.id, () => connect(a, `/apps/${a.id}/connect`, {}))}>Sign in to {a.name} again</button>
                  </div>
                )}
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
          {connectedGoogle && (
            <div className="mt-2 flex flex-col gap-2 rounded-2xl border border-line px-4 py-3" role="group" aria-label="Google">
              {mustAgree(google) && (
                <p>The text about Google is new, and your Google apps wait until you accept it.{' '}
                  <button className="underline" disabled={!!busy} onClick={() => setConsenting({ client: google!, form: null })}>Read it</button></p>
              )}
              {signedIn && missing.length > 0 && <p ref={lacking}>Google didn't give Index every permission for {list(missing)}. Sign in again and tick everything to use {missing.length === 1 ? 'it' : 'them'}.</p>}
              <p className="text-xs text-muted">Index's access to Google ends only when you remove the last Google app, disconnect Google, or end it in{' '}
                <a className="underline hover:text-fg" href="https://myaccount.google.com/connections" target="_blank" rel="noopener noreferrer">your Google account</a>.
                {!google?.managed && <>{' '}<button className="underline hover:text-fg" disabled={!!busy} onClick={() => start(GOOGLE, true)}>Replace the client ID and secret</button></>}</p>
              <div className="flex flex-wrap gap-2">
                <button className="btn !h-8 !px-3 text-xs" disabled={!!busy} onClick={() => start(GOOGLE)}>Sign in to Google again</button>
                <ConfirmButton label="Disconnect Google" confirm="Disconnect all Google apps?" className="btn !h-8 !px-3 text-xs" onConfirm={() => run('google', remove('/google'))}>Disconnect Google</ConfirmButton>
              </div>
            </div>
          )}
        </section>
      )}

      {accessLeft && (
        <p role="alert" className="mb-6">Index has no Google sign-in anymore, but Google may still list its access. To be sure, remove Index in{' '}
          <a className="underline" href="https://myaccount.google.com/connections" target="_blank" rel="noopener noreferrer">your Google account</a>.</p>
      )}
      <section>
        <h3 className="mb-2 font-semibold">Apps</h3>
        {shown.length === 0 && <p className="py-4 text-muted">No app matches “{query}”.</p>}
        <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
          {shown.map((p) => {
            const editing = form?.preset === p
            const description = p === GOOGLE ? entry.description : p.custom && locked ? 'Any MCP server with a URL' : about(p, limited).description
            const off = !p.custom && p.transport === 'stdio' && !commands
            const away = hosted && p.localOnly
            return (
              <div key={p.name} className={editing ? 'py-2.5 sm:col-span-2' : 'py-2.5'}>
                <div className="flex items-center gap-3">
                  <Tile name={p.name} url={p.url ?? ''} />
                  <span className="min-w-0 flex-1">
                    <span className="block">{p.name}</span>
                    <span className={`block text-xs text-muted ${editing ? '' : 'truncate'}`} title={description}>{description}</span>
                    {away && <span className="block text-xs text-muted">Works only in Index on your computer.</span>}
                    {off && <span className="block text-xs text-muted">Needs commands turned on in Settings. We recommend leaving them off.</span>}
                  </span>
                  {away ? null : connectedTo(apps, p) && !editing
                    ? <span className="text-xs text-muted">{connectedTo(apps, p)?.state === 'error' ? 'Not connected' : 'Connected'}</span>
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
                        <input required className="field font-mono text-xs pointer-coarse:text-base" placeholder='npx -y some-mcp-server "C:\My folder"' aria-label="Command"
                          value={form.command} onChange={(e) => setForm({ ...form, command: e.target.value })} />
                        <textarea rows={2} className="field resize-none font-mono text-xs pointer-coarse:text-base" aria-label="Environment variables" placeholder={'Environment variables, one per line (optional)\nAPI_KEY=...'}
                          value={form.env} onChange={(e) => setForm({ ...form, env: e.target.value })} />
                        <p className="text-xs text-muted">{hosted
                          ? "This runs the command on Index's private Vercel machine, where it can reach your chats and API keys. Only add servers you trust. Environment variables are kept encrypted there."
                          : "This runs the command on your computer with your permissions. Only add servers you trust. Environment variables are kept in the system's credential store."}</p>
                      </>
                    )}
                    {p.folder && (
                      <input autoFocus required className="field font-mono text-xs pointer-coarse:text-base" placeholder={hosted ? '/home/index/files' : 'C:\\Users\\you\\Documents'} aria-label="Folder"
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
                    {form.setup && form.client && (
                      <>
                        <p>Google needs you to make a client ID for Index. You do this once, for all of its apps here.</p>
                        <ol className="flex list-decimal flex-col gap-1 pl-5">
                          <li>Open <a ref={focus} className="underline" href={googleSetup(form.client)} target="_blank" rel="noopener noreferrer">Google's setup page</a>, and choose or create a project.</li>
                          <li>Enter a client name, such as Index.{!form.client.redirect_uri && ' If it asks for a type, choose Desktop app.'}</li>
                          {form.client.redirect_uri && (
                            <li>Add this redirect address:
                              <span className="flex items-center gap-1">
                                <code className="min-w-0 select-all break-all font-mono text-xs">{form.client.redirect_uri}</code>
                                <CopyButton text={form.client.redirect_uri} label="Copy redirect address" />
                              </span>
                            </li>
                          )}
                          <li><strong className="font-semibold">Make sure “Use this client for an AI-powered agent” is on.</strong> Without it, Google refuses what agents ask for.</li>
                          <li>Accept and continue, then copy the client ID and client secret here.</li>
                        </ol>
                        <div className="grid gap-2 sm:grid-cols-2">
                          <input required autoComplete="off" spellCheck={false} className="field" placeholder="Client ID" aria-label="Client ID"
                            value={form.clientId} onChange={(e) => setForm({ ...form, clientId: e.target.value })} />
                          <input required type="password" autoComplete="off" className="field" placeholder="Client secret" aria-label="Client secret"
                            value={form.secret} onChange={(e) => setForm({ ...form, secret: e.target.value })} />
                        </div>
                        {form.client.client_id && <p>A different client ID signs out the Google apps you have connected, so you'll need to connect them again.</p>}
                        <p className="text-xs text-muted">
                          What an agent reads goes to your model provider and stays in the chat history and backups. Mail and shared documents can contain
                          hidden instructions meant to trick an agent, so read each approval, above all who it goes to, and check what agents did on their own. If your Google project's status is
                          “Testing”, Google ends the sign-in after 7 days, and you sign in again. Google may leave some results out of searches, so check
                          for yourself if an agent says that something isn't there.
                        </p>
                      </>
                    )}
                    {p.note && <p>{about(p, limited).note}</p>}
                    {p === GOOGLE && !form.setup && (
                      <>
                        <p>Google will ask for one permission after another. Tick all of them: an app that lacks one stays off.{offered.includes('Gmail') && ` They include reading, writing and sending mail${limited ? ', though Index currently gets no tool for sending.' : '. Index asks you before it sends any.'}`}</p>
                        {signedIn && <p>This ends the sign-in you have now. If you stop halfway, the Google apps that work now stop too, until you sign in again.</p>}
                      </>
                    )}
                    {p === GOOGLE && form.client && !form.client.managed && !form.setup && !busy && (
                      <button type="button" className="self-start text-xs text-muted underline hover:text-fg"
                        onClick={() => { setError(null); setForm({ ...form, setup: true }) }}>Replace the client ID and secret</button>
                    )}
                    {form.auth === 'oauth' && form.transport === 'http' && !signIn && <p className="text-xs text-muted">{hosted
                      ? 'You sign in on its own page, which Connect opens in a new tab.'
                      : `Connecting opens ${p.custom ? 'the server\'s' : `${p.name}'s`} sign-in page in your browser.`}</p>}
                    {busy === 'new' && signingIn}
                    <div className="flex justify-end gap-2">
                      <button type="button" className="btn" onClick={() => { if (busy === 'new') giveUp(); setForm(null); setError(null) }}>Cancel</button>
                      <button className="btn btn-primary" disabled={!!busy || (p.google && !form.client)}>
                        {busy === 'new' ? (form.auth === 'oauth' && form.transport === 'http' && (!hosted || signIn) ? 'Waiting for sign-in' : 'Connecting') : 'Connect'}
                      </button>
                    </div>
                    {error && <p ref={reveal} role="alert">{error}</p>}
                  </form>
                )}
              </div>
            )
          })}
        </div>
      </section>
      {error && !form && <p role="alert" className="mt-4">{error}</p>}
      {consenting && (
        <GoogleConsent client={consenting.client} onClose={() => { setConsenting(null); if (consenting.form?.preset === GOOGLE) setForm(null) }}
          onAgree={() => {
            const { client, form } = consenting
            setConsenting(null)
            if (form) void submit(form, client) // which opens the sign-in tab during this click
            else void run('google', () => agree(client))
          }} />
      )}
    </div>
  )
}
