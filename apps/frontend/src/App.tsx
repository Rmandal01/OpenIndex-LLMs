import { PanelLeft } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { api, GONE, hosted, type Agent, type App as AppInfo, type Conversation, type ModelChoice, type Provider, type Routine, type Settings } from './api'
import { AgentsPage } from './Agents'
import { isGoogle } from './AppsTab'
import { AvatarRenderer } from './Avatar'
import { ChatPage } from './Chat'
import { Connecting } from './ConnectCard'
import { ConnectDialog } from './ConnectDialog'
import { GroupDialog } from './Groups'
import { useModels } from './ModelPicker'
import { NewAgentDialog } from './NewAgent'
import { notify } from './notify'
import { Palette } from './Palette'
import { RoutinesPage } from './Routines'
import { drafts, forget, giveBack, leave, load, send, startEmpty } from './sessions'
import { inTab, LeaveDialog, SettingsPage, ShortcutsDialog, tabKeys } from './SettingsPage'
import { arrange, Sidebar } from './Sidebar'
import { SkillsPage } from './Skills'

export type View =
  | { page: 'chat'; id: string | null; agentId: string | null }
  | { page: 'agents'; id: string | null }
  | { page: 'settings' | 'skills' | 'routines' }

interface Initial { settings: Settings; providers: Provider[]; agents: Agent[]; conversations: Conversation[] }

/** A window opened with "New window" starts on the chat or agent it was opened for. */
function startView(agents: Agent[]): View {
  const params = new URLSearchParams(location.search)
  history.replaceState(null, '', location.pathname)
  const agent = agents.find((a) => a.id === params.get('agent'))
  if (agent) return { page: 'chat', id: agent.conversation_id, agentId: agent.id }
  return { page: 'chat', id: params.get('conversation'), agentId: null }
}

const NARROW = matchMedia('(width < 768px)')

/** Fields typed into since they were last sent or saved. */
const typed = new Set<HTMLInputElement | HTMLTextAreaElement>()
document.addEventListener('input', (e) => {
  const field = e.target
  if (field instanceof HTMLTextAreaElement || (field instanceof HTMLInputElement && field.type === 'text')) typed.add(field)
})
document.addEventListener('submit', (e) => typed.forEach((field) => { if (field.form === e.target) typed.delete(field) }))
let leaving = false
const SIGNED_OUT = 'signed-out'
const unsent = () => !leaving && (drafts.size > 0 || [document.getElementById('composer') as HTMLTextAreaElement | null, ...typed].some((field) => field?.isConnected && field.value.trim()))

export function App({ initial }: { initial: Initial }) {
  const [view, setView] = useState<View>(() => startView(initial.agents))
  const [settings, setSettings] = useState(initial.settings)
  const [connecting, setConnecting] = useState<'models' | 'apps' | null>(null)
  const [making, setMaking] = useState(false) // a new agent
  const [grouping, setGrouping] = useState<Conversation | 'new' | null>(null)
  const [apps, setApps] = useState<AppInfo[]>([])
  const [conversations, setConversations] = useState(initial.conversations)
  const [agents, setAgents] = useState(initial.agents)
  const [providers, setProviders] = useState(initial.providers)
  const [theme, setTheme] = useState(initial.settings.theme ?? 'dark')
  const [chosen, setChosen] = useState(initial.settings.last_model ?? null)
  const [sidebar, setSidebar] = useState(true)
  const [narrow, setNarrow] = useState(NARROW.matches)
  const [over, setOver] = useState(false) // in a narrow window, whether the sidebar lies over the page
  const [canQuit, setCanQuit] = useState(false)
  const [asking, setAsking] = useState<string[] | null>(null) // what would be interrupted by quitting or signing out
  const [stopped, setStopped] = useState(false)
  const [palette, setPalette] = useState(false)
  const [finding, setFinding] = useState<string | null>(null) // the chat that is searched
  const [shortcuts, setShortcuts] = useState(false)
  const guest = !!settings.guest
  const models = useModels(providers)
  const model = chosen && providers.some((p) => p.id === chosen.provider_id) ? chosen : null
  const openId = view.page === 'chat' ? view.id : null
  const open = useRef(openId)
  open.current = openId

  const notifying = useRef(false)
  notifying.current = !!settings.notifications
  const latest = useRef({ asked: 0, shown: 0, conversations: initial.conversations, agents: initial.agents })
  const refresh = useCallback(async () => {
    const n = ++latest.current.asked
    const [conversations, agents] = await Promise.all([api.get<Conversation[]>('/conversations'), api.get<Agent[]>('/agents')])
    if (n < latest.current.shown) return // a later request was answered first
    if (notifying.current) notify(latest.current.conversations, conversations, agents)
    // An agent opened before its first chat existed moves to that chat once a routine or another agent starts it.
    const started = agents.filter((a) => a.conversation_id && latest.current.agents.find((b) => b.id === a.id)?.conversation_id === null)
    latest.current = { ...latest.current, shown: n, conversations, agents }
    setConversations(conversations)
    setAgents(agents)
    const draft = (document.getElementById('composer') as HTMLTextAreaElement | null)?.value
    if (started.length && !draft) {
      setView((v) => (v.page === 'chat' && !v.id ? { ...v, id: started.find((a) => a.id === v.agentId)?.conversation_id ?? null } : v))
    }
  }, [])
  const markRead = useCallback((id: string) => api.post(`/conversations/${id}/read`, {}).then(refresh).catch(() => {}), [refresh])

  useEffect(() => {
    if (!openId) return
    void markRead(openId)
    return () => leave(openId)
  }, [openId, markRead])

  /** Agents also work on their own, so look for changes. A finished reply counts as read once you can see it. */
  useEffect(() => {
    const poll = () => refresh().then(() => {
      const c = latest.current.conversations.find((c) => c.id === open.current)
      if (c?.unread && !c.activity && document.hasFocus()) return markRead(c.id)
    }, () => {})
    if (stopped) return
    const timer = setInterval(poll, 5000)
    window.addEventListener('focus', poll)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', poll)
    }
  }, [refresh, markRead, stopped])

  useEffect(() => { void api.get<{ can_quit?: boolean }>('/health').then((h) => setCanQuit(!!h.can_quit), () => {}) }, [])
  useEffect(() => { // Back, reload and closing are easy to hit in a tab
    const warn = (e: BeforeUnloadEvent) => { if (inTab() && unsent()) e.preventDefault() }
    window.addEventListener('beforeunload', warn)
    return () => window.removeEventListener('beforeunload', warn)
  }, [])

  const chooseModel = (m: ModelChoice) => {
    setChosen(m)
    void api.patch('/settings', { last_model: m })
  }
  const toggleTheme = () => {
    const next = theme === 'dark' ? 'light' : 'dark'
    setTheme(next)
    document.documentElement.dataset.theme = next
    void api.patch('/settings', { theme: next })
  }
  const newChat = (agentId: string | null = null) => setView({ page: 'chat', id: null, agentId })
  /** An agent opens on its latest conversation, like a messaging thread. */
  const openAgent = (agent: Agent) => setView({ page: 'chat', id: agent.conversation_id, agentId: agent.id })

  const starting = useRef<Promise<string> | null>(null) // the conversation being created, which a second quick message goes to as well
  useEffect(() => { starting.current = null }, [view])
  const [fresh, setFresh] = useState(0)
  const now = useRef(view)
  now.current = view
  /** Sends to the open conversation, creating it on the first message. */
  const submit = async (turn: { content?: string; from?: string; replyTo?: string }) => {
    if (view.page !== 'chat' || !model) return false
    let id = view.id
    if (!id || (starting.current && !turn.from && !turn.replyTo)) { // an edit and an answer belong to a message of the open chat
      starting.current ??= api.post<Conversation>('/conversations', { agent_id: view.agentId }).then(({ id }) => {
        startEmpty(id)
        if (now.current !== view) return id // the user went elsewhere, and stays there
        // The new chat has a message box of its own. It gets what was typed meanwhile at once, so no key falls between the two.
        const typed = (document.getElementById('composer') as HTMLTextAreaElement | null)?.value
        if (typed) giveBack(id, typed)
        flushSync(() => setView({ page: 'chat', id, agentId: view.agentId }))
        drafts.delete('new')
        return id
      }).catch((e) => { starting.current = null; throw e })
      id = await starting.current.catch((e) => {
        // Its message box is gone, so the text waits for the next new chat. If one is open already, it starts anew to take it.
        if (now.current !== view && turn.content && id) giveBack(id, turn.content)
        else if (now.current !== view && turn.content) {
          drafts.set('new', [turn.content, drafts.get('new')].filter(Boolean).join('\n\n'))
          setFresh((n) => n + 1)
        }
        throw e
      })
    }
    const done = send(id, model, turn)
    if (open.current !== id) leave(id)
    setTimeout(() => void refresh().catch(() => {}), 150) // the title and order are saved as the turn starts
    const ok = await done
    if (!ok) { // said at once: the text is back in the message box, and must not be put there again after the user has sent it
      void refresh().catch(() => {})
      return false
    }
    // A reply you watched arrive is read; one that finished while you were elsewhere stays unread.
    await (open.current === id && document.hasFocus() ? markRead(id) : refresh().catch(() => {}))
    return true
  }

  /** Shows a setting as changed only once it is saved. */
  const saveSettings = async (patch: Partial<Settings>) => {
    await api.patch('/settings', patch)
    setSettings((s) => ({ ...s, ...patch }))
  }
  useEffect(() => { // agents need it to make routines for a time of day
    if (!settings.timezone) void saveSettings({ timezone: Intl.DateTimeFormat().resolvedOptions().timeZone }).catch(() => {})
  }, [])
  const patchAgent = (id: string, patch: object) => api.patch(`/agents/${id}`, patch).then(refresh)
  const patchConversation = (id: string, patch: object) => api.patch(`/conversations/${id}`, patch).then(refresh)
  const loadProviders = () => api.get<Provider[]>('/providers').then(setProviders)
  const loadApps = useCallback(() => api.get<AppInfo[]>('/apps').then(setApps), [])
  useEffect(() => { void loadApps() }, [loadApps])
  // Without the new list, an agent's page could save the old one and turn the app off again.
  const onConnected = useCallback(() => void Promise.all([loadApps(), refresh()]).catch(() => {}), [loadApps, refresh])

  /** Errors go back to the dialog, which shows them and closes itself on success. */
  const saveGroup = async ({ title, agent_ids }: { title: string; agent_ids: string[] }) => {
    if (grouping === 'new') {
      const { id } = await api.post<Conversation>('/conversations', { agent_ids, ...(title && { title }) })
      startEmpty(id)
      await refresh() // before opening it, so the chat knows its members
      setView({ page: 'chat', id, agentId: null })
    } else if (grouping) {
      await api.put(`/conversations/${grouping.id}/agents`, { agent_ids })
      if (title && title !== grouping.title) await api.patch(`/conversations/${grouping.id}`, { title })
      await refresh()
    }
  }

  const branch = async (id: string, messageId: string) => {
    const from = now.current
    const box = () => (document.getElementById('composer') as HTMLTextAreaElement | null)?.value
    const before = box()
    const making = api.post<Conversation>(`/conversations/${id}/branch`, { message_id: messageId }).then(async (made) => {
      await Promise.all([refresh(), load(made.id, true)]) // before opening it, so the chat knows its agents, and what is sent meanwhile comes after the copied messages
      if (now.current !== from) return made.id // the user has moved on
      const typed = box()
      const moves = typed && typed !== before // what was there before stays with the old chat
      if (moves) giveBack(made.id, typed)
      flushSync(() => setView({ page: 'chat', id: made.id, agentId: null }))
      if (moves) drafts.delete(id)
      return made.id
    })
    starting.current = making // what is sent until then goes to the new chat
    await making.catch((e) => {
      if (starting.current === making) starting.current = null
      throw e
    })
  }

  const find = () => {
    flushSync(() => setFinding(openId))
    const field = document.getElementById('find') as HTMLInputElement | null
    field?.focus()
    field?.select()
  }

  const quit = async () => {
    await api.post('/quit', {})
    setAsking(null)
    setStopped(true)
  }
  const signOut = async () => {
    const answer = await fetch('/logout', { method: 'POST' }).catch(() => null)
    if (!answer?.ok) throw new Error(GONE)
    leaving = true
    localStorage.clear() // the next person at this browser may have an Index of their own
    sessionStorage.clear()
    localStorage.setItem(SIGNED_OUT, String(Date.now())) // tells the other tabs
    location.assign('/login')
  }
  useEffect(() => {
    if (!hosted) return
    const onStorage = (e: StorageEvent) => {
      if (e.key !== SIGNED_OUT || !e.newValue) return
      leaving = true
      location.assign('/login') // or this tab would go on showing the chats
    }
    window.addEventListener('storage', onStorage)
    return () => window.removeEventListener('storage', onStorage)
  }, [])
  const exit = hosted ? signOut : quit
  /** Quits or signs out, asking first if that would interrupt something. A hosted Index runs on, so only typed text matters there. */
  const askToLeave = async () => {
    try {
      const [chats, routines] = hosted ? [[], []] : await Promise.all([api.get<Conversation[]>('/conversations'), api.get<Routine[]>('/routines')])
      const reasons = [
        ...(chats.some((c) => c.activity) ? ['A reply is in progress. It will stop.'] : []),
        ...(routines.some((r) => !r.paused && r.next_run_at) ? ["Your routines won't run until you open Index again."] : []),
        ...(unsent() ? ["What you typed but didn't send or save will be lost."] : []),
      ]
      if (reasons.length) setAsking(reasons)
      else await exit()
    } catch (e) {
      setAsking([(e as Error).message])
    }
  }

  const removeConversation = async (id: string) => {
    forget(id)
    if (view.page === 'chat' && view.id === id) newChat()
    await api.delete(`/conversations/${id}`)
    await refresh()
  }

  const conversation = view.page === 'chat' ? conversations.find((c) => c.id === view.id) : undefined
  const members = (conversation?.agent_ids ?? []).flatMap((id) => agents.find((a) => a.id === id) ?? [])
  const agentId = view.page === 'chat' ? (conversation ? conversation.agent_id : view.agentId)
    : view.page === 'agents' ? view.id : null

  // In the order the sidebar shows them.
  const { primary, pinned, sections, groupChats, dated } = arrange(agents, conversations, settings.primary_agent_id)
  const listed = [...(primary ? [primary] : []), ...pinned, ...sections.flatMap(([, items]) => items)]

  /** Opens the previous or next agent, group or chat in the sidebar. */
  const step = (by: 1 | -1) => {
    const chats = [...groupChats, ...dated.flatMap(([, items]) => items)]
    const items = [
      ...listed.map((a) => ({ here: agentId === a.id, open: () => openAgent(a) })),
      ...chats.map((c) => ({ here: openId === c.id, open: () => setView({ page: 'chat', id: c.id, agentId: null }) })),
    ]
    const at = view.page === 'chat' ? items.findIndex((i) => i.here) : -1
    items[at < 0 ? (by > 0 ? 0 : items.length - 1) : at + by]?.open()
  }

  // Not a chat's title: that is often your first message, and browsers keep titles in a history they may sync.
  const page = view.page === 'agents' ? (view.id ? `Edit ${agents.find((a) => a.id === view.id)?.name ?? 'agent'}` : 'New agent')
    : view.page !== 'chat' ? view.page[0].toUpperCase() + view.page.slice(1)
    : agents.find((a) => a.id === agentId)?.name ?? (view.id ? '' : 'New chat')
  useEffect(() => { if (inTab()) document.title = page && !stopped ? `${page} – Index` : 'Index' }, [page, stopped])

  useEffect(() => {
    const changed = () => {
      setNarrow(NARROW.matches)
      setOver(false)
    }
    NARROW.addEventListener('change', changed)
    return () => NARROW.removeEventListener('change', changed)
  }, [])
  const shown = narrow ? over : sidebar
  const needsYou = conversations.some((c) => c.needs_you) // also visible while the sidebar is closed, as on a phone
  const toggleSidebar = () => (narrow ? setOver(!over) : setSidebar(!sidebar))
  /** Closes a sidebar that lies over the page, then does what was chosen in it. */
  const chosenIn = <A extends unknown[]>(run: (...args: A) => void) => (...args: A) => {
    setOver(false)
    run(...args)
  }
  const drawer = useRef<HTMLDivElement>(null)
  const showButton = useRef<HTMLButtonElement>(null)
  const wasOver = useRef(false)
  useEffect(() => {
    if (over) drawer.current?.querySelector('button')?.focus()
    else if (wasOver.current && document.activeElement === document.body) showButton.current?.focus()
    wasOver.current = over
  }, [over])

  useEffect(() => {
    if (stopped) return
    const onKey = (e: KeyboardEvent) => {
      const key = e.key.toLowerCase()
      const mod = e.ctrlKey || e.metaKey
      const tab = tabKeys() // the browser keeps Ctrl+N, Ctrl+Shift+N and Ctrl+1 to 9 for itself there, so those use Alt
      const own = tab ? e.altKey && !mod : mod && !e.altKey && (!inTab() || !e.metaKey)
      const digit = e.shiftKey || (tab && e.code.startsWith('Numpad')) ? 0 // Alt and the number pad type characters on Windows
        : Number(/^[1-9]$/.exec(e.key)?.[0] ?? /^Digit([1-9])$/.exec(e.code)?.[1] ?? 0) // the code is for layouts where digits need Shift
      const action =
        own && key === 'n' ? () => (e.shiftKey ? setGrouping('new') : setMaking(true))
        : own && digit ? () => { if (listed[digit - 1]) openAgent(listed[digit - 1]) }
        : e.altKey ? (mod || e.shiftKey ? null : key === 'arrowup' ? () => step(-1) : key === 'arrowdown' ? () => step(1) : null)
        : !mod ? null
        : key === 'f' && !e.shiftKey && openId && !inTab() ? find // a tab has the browser's own search
        : key === 'k' ? () => setPalette(true)
        : key === 'b' ? toggleSidebar
        : key === ',' ? () => setView({ page: 'settings' })
        : key === 'o' && e.shiftKey ? () => newChat()
        : key === 'i' && !e.shiftKey ? () => document.getElementById('composer')?.focus()
        : key === '/' ? () => setShortcuts(true)
        : null
      if (action) {
        e.preventDefault()
        if (document.querySelector('dialog[open]')) return
        if (action !== toggleSidebar) flushSync(() => setOver(false)) // so what it opens can take the focus
        action()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  if (stopped) return <p role="status" className="p-8">Index has stopped. You can close this tab.</p>

  return (
    <div className="flex h-full">
      <AvatarRenderer />
      <div ref={drawer} className={narrow && over ? 'fixed inset-0 z-30 flex bg-black/50' : 'contents'} onClick={(e) => e.target === e.currentTarget && setOver(false)}
        onKeyDown={(e) => {
          if (!over || e.key !== 'Escape' || e.target instanceof HTMLInputElement) return // Esc in a field only cancels the renaming
          e.stopPropagation()
          setOver(false)
        }}>
      {shown && (
        <Sidebar
          view={view} agents={agents} conversations={conversations} openAgentId={agentId} primaryId={settings.primary_agent_id} name={settings.name} guest={guest} theme={theme}
          onView={chosenIn(setView)} onAgent={chosenIn(openAgent)} onNewChat={chosenIn(() => newChat())} onSearch={chosenIn(() => setPalette(true))} onHide={toggleSidebar}
          act={{
            patchAgent, patchConversation,
            setPrimary: (id) => void saveSettings({ primary_agent_id: id }).catch(() => {}),
            markRead: (id) => void markRead(id),
            newWindow: (target) => {
              const [key, id] = 'agent' in target ? ['agent', target.agent] : ['conversation', target.conversation]
              const url = `${location.pathname}?${key}=${encodeURIComponent(id)}#${sessionStorage.getItem('token') ?? ''}`
              window.open(url, '_blank', 'popup,width=1100,height=820')
            },
            newAgent: chosenIn(() => setMaking(true)),
            newGroup: chosenIn(() => setGrouping('new')),
            editGroup: chosenIn((id) => setGrouping(conversations.find((c) => c.id === id)!)),
            editAgent: chosenIn((id) => setView({ page: 'agents', id })),
            duplicateAgent: chosenIn(async (id: string) => {
              const copy = await api.post<Agent>(`/agents/${id}/duplicate`, {})
              await refresh()
              setView((now) => (now === view ? { page: 'agents', id: copy.id } : now)) // unless the user has moved on
            }),
            deleteAgent: async (id) => {
              if (agentId === id) newChat()
              await api.delete(`/agents/${id}`)
              await refresh()
            },
            deleteConversation: (id) => void removeConversation(id),
            connect: chosenIn(() => setConnecting('models')),
            connectApps: guest ? undefined : chosenIn(() => setConnecting('apps')),
            showShortcuts: chosenIn(() => setShortcuts(true)),
            toggleTheme,
            leave: canQuit || hosted ? chosenIn(() => void askToLeave()) : undefined,
          }}
        />
      )}
      </div>
      <main className="relative flex min-w-0 flex-1 flex-col" inert={narrow && over}>
        {/* Keeps text that scrolls from running under the button, on the pages without a header. */}
        {(narrow || !sidebar) && view.page !== 'chat' && <div className="absolute left-0 right-3 top-0 z-10 h-14 bg-bg" />}
        {(narrow || !sidebar) && (
          <button ref={showButton} className="icon-btn absolute left-3 top-3 z-10 pointer-coarse:left-1 pointer-coarse:top-1.5" aria-label={needsYou ? 'Show sidebar. An agent needs you' : 'Show sidebar'} title="Show sidebar (Ctrl+B)" onClick={toggleSidebar}>
            <PanelLeft size={16} />
            {needsYou && <span aria-hidden className="absolute right-1.5 top-1.5 size-2 rounded-full bg-fg" />}
          </button>
        )}
        {view.page === 'chat' && (
          <Connecting value={{ apps, open: connecting !== null, openApps: () => setConnecting('apps'), onConnected, limited: !!settings.act_alone_locked }}>
          <ChatPage
            key={view.id ?? `new-${view.agentId}-${fresh}`}
            id={view.id} title={conversation?.title ?? ''} conversation={conversation ?? null} inset={narrow || !sidebar}
            agent={agents.find((a) => a.id === agentId) ?? null} agents={agents} members={members}
            providers={providers} models={models} model={model}
            onModel={chooseModel} onSend={submit} onSeen={markRead} onBranch={branch}
            onAgent={newChat} onEditAgent={(id) => setView({ page: 'agents', id })} onEditGroup={() => setGrouping(conversation!)} onOpen={(id) => setView({ page: 'chat', id, agentId: null })}
            onConnect={() => setConnecting('models')} finding={!!openId && finding === openId} onFound={() => setFinding(null)} guest={guest}
          />
          </Connecting>
        )}
        {view.page === 'agents' && (
          <AgentsPage
            providers={providers} models={models} onConnect={() => setConnecting('models')}
            key={view.id} agents={agents} apps={apps} id={view.id} guest={guest} actAlone={!!settings.act_alone} onConnectApps={() => setConnecting('apps')} onChat={(id) => openAgent(agents.find((a) => a.id === id)!)}
            onChange={async (openId) => {
              await refresh()
              setView((now) => (now !== view ? now : openId ? { page: 'agents', id: openId } : { page: 'chat', id: null, agentId: null })) // unless the user has moved on
            }}
          />
        )}
        {view.page === 'skills' && <SkillsPage />}
        {view.page === 'routines' && <RoutinesPage agents={agents} apps={apps} onOpen={(id) => openAgent(agents.find((a) => a.id === id)!)} />}
        {view.page === 'settings' && (
          <SettingsPage
            settings={settings} providers={providers} agents={agents} conversations={conversations} theme={theme}
            onSettings={saveSettings} onTheme={toggleTheme} onConnect={() => setConnecting('models')}
            onShow={(item) => void ('agent' in item ? patchAgent(item.agent, { hidden: false }) : patchConversation(item.conversation, { hidden: false }))}
            onDeleteAll={async () => {
              conversations.forEach((c) => forget(c.id))
              await api.delete('/conversations')
              await refresh()
            }}
          />
        )}
      </main>
      {connecting && (
        <ConnectDialog guest={guest} limited={!!settings.act_alone_locked} tab={connecting} providers={providers} apps={apps} onTab={setConnecting}
          onChanged={loadProviders} onAppsChanged={loadApps} onClose={() => setConnecting(null)} />
      )}
      {making && (
        <NewAgentDialog agents={agents} google={!guest && !!settings.act_alone && apps.some(isGoogle)} onClose={() => setMaking(false)} onCreated={async (id, open) => {
          await refresh().catch(() => {}) // the agent exists all the same, and its chat shows it once the next poll brings it
          if (!open) return
          flushSync(() => setView((now) => (now === view ? { page: 'chat', id: null, agentId: id } : now))) // unless the user has moved on
          if (!document.querySelector('dialog[open]')) document.getElementById('composer')?.focus()
        }} />
      )}
      {grouping && (
        <GroupDialog agents={agents} group={grouping === 'new' ? null : grouping} onSave={saveGroup} onClose={() => setGrouping(null)} />
      )}
      {asking && <LeaveDialog reasons={asking} onLeave={exit} onClose={() => setAsking(null)} />}
      {shortcuts && <ShortcutsDialog onClose={() => setShortcuts(false)} />}
      {palette && (
        <Palette
          agents={agents} conversations={conversations} onClose={() => setPalette(false)}
          onOpen={(id) => setView({ page: 'chat', id, agentId: null })} onAgent={(id) => openAgent(agents.find((a) => a.id === id)!)}
          actions={[
            ...(openId ? [{ label: 'Find in this chat', keys: inTab() ? undefined : 'Ctrl+F', run: find }] : []),
            { label: 'New chat', keys: 'Ctrl+Shift+O', run: () => newChat() },
            { label: 'New agent', keys: tabKeys() ? 'Alt+N' : 'Ctrl+N', run: () => setMaking(true) },
            { label: 'New group', keys: tabKeys() ? 'Alt+Shift+N' : 'Ctrl+Shift+N', run: () => setGrouping('new') },
            { label: 'Skills', run: () => setView({ page: 'skills' }) },
            ...(guest ? [] : [{ label: 'Routines', run: () => setView({ page: 'routines' }) }]),
            { label: 'Settings', keys: 'Ctrl+,', run: () => setView({ page: 'settings' }) },
            { label: 'Connect models', run: () => setConnecting('models') },
            ...(guest ? [] : [{ label: 'Connect apps', run: () => setConnecting('apps') }]),
            { label: theme === 'dark' ? 'Use light theme' : 'Use dark theme', run: toggleTheme },
            { label: 'Toggle sidebar', keys: 'Ctrl+B', run: toggleSidebar },
            { label: 'Keyboard shortcuts', keys: 'Ctrl+/', run: () => setShortcuts(true) },
            ...(canQuit || hosted ? [{ label: hosted ? 'Sign out' : 'Quit Index', run: () => void askToLeave() }] : []),
          ]}
        />
      )}
    </div>
  )
}
