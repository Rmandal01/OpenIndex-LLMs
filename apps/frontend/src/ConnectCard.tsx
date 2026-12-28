import { createContext, useContext, useEffect, useRef, useState } from 'react'
import { api, hosted, type App, type ToolRun } from './api'
import { about, PRESETS } from './AppsTab'
import { reveal } from './format'
import { agree, GoogleConsent, list, mustAgree, type GoogleClient } from './google'
import { NeedsOk, tooSoon } from './NeedsOk'
import { hold } from './sessions'
import { isSafe, newBrowser, openTab, startedHere } from './signIn'

/** What the card needs from the page around the chat. */
export const Connecting = createContext({
  apps: [] as App[],
  open: false, // whether Connect is open, where the user may set up or connect the app meanwhile
  openApps: () => {},
  onConnected: () => {},
  limited: true, // whether this is the Index of a friend or a guest
})

/** An agent's request to connect an app. All its text is ours: only `connect` is read, never what the model wrote. */
export function ConnectCard({ run }: { run: ToolRun }) {
  const { name, agent, connected, google } = run.connect!
  const { status, sign_in: signIn } = run
  const { apps, open, openApps, onConnected, limited } = useContext(Connecting)
  const preset = PRESETS.find((p) => p.name === name)
  const app = apps.find((a) => a.url === preset?.url)
  const listed = !google && (app ? app.state !== 'error' : connected) // its sign-in may have ended
  const always = app?.always_allow ?? run.connect!.always_allow ?? []
  const waiting = status === 'waiting'
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const card = useRef<HTMLElement>(null)
  const link = useRef<HTMLAnchorElement>(null)
  const tab = useRef<ReturnType<typeof openTab> | null>(null)
  /** Sends the empty tab on to the sign-in page, or closes it. */
  const settle = (url?: string) => {
    if (!tab.current) return
    if (url) tab.current.go(url)
    else tab.current.close()
    tab.current = null
    hold(false)
  }

  // Google needs the user's own client ID first. It may be saved in Connect, or in another window.
  const asksGoogle = waiting && !!preset?.google
  const [client, setClient] = useState<GoogleClient | 'unknown' | 'failed'>('unknown')
  const [consenting, setConsenting] = useState(false)
  useEffect(() => {
    if (!asksGoogle || open) return
    const check = () => api.get<GoogleClient>('/google-client').then(setClient, () => setClient('failed')) // then Connect says why
    void check()
    window.addEventListener('focus', check)
    return () => window.removeEventListener('focus', check)
  }, [asksGoogle, open])
  const away = useRef(false)
  useEffect(() => {
    if (open || !away.current) return
    away.current = false
    card.current?.focus() // back from Connect
  }, [open])
  const saved = typeof client === 'object' ? client : null
  const missing = asksGoogle && !listed && saved?.client_id === ''

  useEffect(() => { if (waiting) onConnected() }, []) // the page's list may be older than the card
  const before = useRef(status)
  useEffect(() => {
    if (status === 'done' && before.current !== 'done') onConnected()
    before.current = status
    if (!waiting && status !== 'running') settle()
  }, [status, waiting, onConnected])
  useEffect(() => () => settle(), []) // the card has a button for later

  const here = signIn && startedHere(run.id)
  const safe = signIn && isSafe(signIn.url)
  useEffect(() => {
    if (!signIn) return
    settle(safe ? signIn.url : undefined)
    if (card.current?.contains(document.activeElement)) link.current?.focus()
  }, [signIn?.url, safe])

  const act = async (work: () => Promise<unknown>) => {
    setSent(true)
    setError(null)
    card.current?.focus() // the buttons are about to go
    try {
      await work()
    } catch (e) {
      settle()
      setError((e as Error).message)
      setSent((e as { status?: number }).status === 404) // it is closed already
    }
  }
  const [shown] = useState(() => performance.now())
  const decide = (decision: 'allow' | 'deny', agreed: GoogleClient | null = null) => {
    if (tooSoon(shown)) return
    if (decision === 'allow' && !agreed && asksGoogle && mustAgree(saved)) return setConsenting(true)
    if (hosted && decision === 'allow' && (preset?.google ? google : !listed)) {
      hold(true)
      tab.current = openTab(name) // during the click
    }
    void act(async () => {
      if (agreed) setClient(await agree(agreed))
      await api.post(`/approvals/${encodeURIComponent(run.id)}`, { decision, ...(hosted && decision === 'allow' && { browser: newBrowser(run.id) }) })
    })
  }
  const [cancelled, setCancelled] = useState(false)
  const cancel = () => act(async () => {
    await api.delete(`/apps/sign-in/${encodeURIComponent(signIn!.id)}`)
    setCancelled(true)
  })

  const title = waiting ? (listed ? `Let ${reveal(agent)} use ${name}?` : `Connect ${name} for ${reveal(agent)}?`)
    : status === 'running' ? `Connecting ${name}`
    : status === 'done' ? (connected ? `${name} was turned on for ${agent}` : `${name} was connected`)
    : connected ? `${name} wasn't turned on for ${agent}` : `${name} wasn't connected`
  const small = 'btn !h-8 min-w-16 pointer-coarse:!h-11'

  return (
    <section ref={card} tabIndex={-1} aria-label={title} className={`my-3 flex min-w-0 flex-col gap-3 break-words border-l-2 pl-4 text-sm ${waiting || status === 'running' ? 'border-fg' : 'border-line'}`}>
      <div className="flex flex-col gap-1">
        {waiting && <NeedsOk />}
        <p className="text-chat font-medium"><bdi>{title}</bdi></p>
      </div>
      {waiting && (
        <>
          <p>{listed ? `It's already connected to Index. This turns it on for ${agent} only.` : `This also turns it on for ${agent}, and for no other agent.`} {agent} can then use it in every chat and routine. You can change that on the agent's page.</p>
          {always.length > 0 && <p>Runs without asking: {always.map(reveal).join(', ')}.</p>}
          {google && <p>You sign in to Google once for {list(google)}. All of them get connected if you tick every permission, but only {name} is turned on for {agent}.{saved?.google?.signed_in && ' This ends the Google sign-in you have now. If you stop halfway, the Google apps that work now stop too, until you sign in again.'}</p>}
          {preset?.note && <p className="text-muted">{about(preset, limited).note}</p>}
          {missing && <p className="text-muted">Google needs you to make a client ID for Index. You do this once, for all of its apps here.</p>}
          <div className="flex flex-wrap gap-2">
            {missing
              ? <button className={`${small} btn-primary`} disabled={sent} onClick={() => { away.current = true; openApps() }}>Set up Google first</button>
              : <button className={`${small} btn-primary`} disabled={sent || (asksGoogle && client === 'unknown')} onClick={() => decide('allow')}>{listed ? 'Yes' : 'Connect'}</button>}
            <button className={small} disabled={sent} onClick={() => decide('deny')}>{listed ? 'No' : 'Not now'}</button>
          </div>
        </>
      )}
      <div role="status" className="flex flex-col gap-2 text-muted empty:hidden">
        {status === 'running' && !signIn && !hosted && !(connected && listed) && <p>Finish signing in in your browser. To cancel, stop the reply.</p>}
        {status === 'running' && signIn && (!safe ? <p>{name} gave a sign-in address that isn't safe to open.</p>
          : !here ? <p>Finish signing in where you chose Connect. If you can't, cancel and ask {agent} again.</p>
          : <p>If no new tab opened, use this button. Sign in there, then come back here.</p>)}
        {status === 'done' && !connected && <p>It's also turned on for {agent}.</p>}
        {status === 'stopped' && <p>{run.skipped ? 'You wrote a message instead.' : 'The reply was stopped.'}</p>}
        {status === 'error' && <p className="text-fg">{run.detail ?? `Couldn't connect to ${name}.`}</p>}
        {(status === 'error' || status === 'stopped') && <p>To try again, ask {agent} to connect {name}.</p>}
      </div>
      {status === 'running' && signIn && (
        <div className="flex flex-wrap gap-2">
          {safe && here && <a ref={link} className={`${small} btn-primary`} href={signIn.url} target="_blank" rel="noopener noreferrer">Continue to {new URL(signIn.url).host}</a>}
          <button className={small} disabled={cancelled} onClick={() => void cancel()}>Cancel</button>
        </div>
      )}
      {consenting && saved && <GoogleConsent client={saved} onClose={() => setConsenting(false)} onAgree={() => { setConsenting(false); decide('allow', saved) }} />}
      {error && <p role="alert" className="text-red-400 [[data-theme=light]_&]:text-red-700">{error}</p>}
    </section>
  )
}
