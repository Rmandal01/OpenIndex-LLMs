import { PanelLeft } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Agent, type App as AppInfo, type Conversation, type ModelChoice, type Provider, type Settings } from './api'
import { AgentsPage } from './Agents'
import { AvatarRenderer } from './Avatar'
import { ChatPage } from './Chat'
import { ConnectDialog } from './ConnectDialog'
import { GroupDialog } from './Groups'
import { useModels } from './ModelPicker'
import { notify } from './notify'
import { Palette } from './Palette'
import { RoutinesPage } from './Routines'
import { forget, leave, send, startEmpty } from './sessions'
import { SettingsPage, ShortcutsDialog } from './SettingsPage'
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

export function App({ initial }: { initial: Initial }) {
  const [view, setView] = useState<View>(() => startView(initial.agents))
  const [settings, setSettings] = useState(initial.settings)
  const [connecting, setConnecting] = useState<'models' | 'apps' | null>(null)
  const [grouping, setGrouping] = useState<Conversation | 'new' | null>(null)
  const [apps, setApps] = useState<AppInfo[]>([])
  const [conversations, setConversations] = useState(initial.conversations)
  const [agents, setAgents] = useState(initial.agents)
  const [providers, setProviders] = useState(initial.providers)
  const [theme, setTheme] = useState(initial.settings.theme ?? 'dark')
  const [chosen, setChosen] = useState(initial.settings.last_model ?? null)
  const [sidebar, setSidebar] = useState(true)
  const [palette, setPalette] = useState(false)
  const [shortcuts, setShortcuts] = useState(false)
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
    const timer = setInterval(poll, 5000)
    window.addEventListener('focus', poll)
    return () => {
      clearInterval(timer)
      window.removeEventListener('focus', poll)
    }
  }, [refresh, markRead])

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

  /** Sends to the open conversation, creating it on the first message. */
  const submit = async (turn: { content?: string; from?: string }) => {
    if (view.page !== 'chat' || !model) return false
    let id = view.id
    if (!id) {
      id = (await api.post<Conversation>('/conversations', { agent_id: view.agentId })).id
      startEmpty(id)
      setView({ page: 'chat', id, agentId: view.agentId })
    }
    const done = send(id, model, turn)
    setTimeout(() => void refresh().catch(() => {}), 150) // the title and order are saved as the turn starts
    const ok = await done
    // A reply you watched arrive is read; one that finished while you were elsewhere stays unread.
    await (open.current === id && document.hasFocus() ? markRead(id) : refresh().catch(() => {}))
    return ok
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

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const key = e.key.toLowerCase()
      const mod = e.ctrlKey || e.metaKey
      const nth = e.shiftKey ? 0 : Number(/^[1-9]$/.exec(e.key)?.[0] ?? /^Digit([1-9])$/.exec(e.code)?.[1] ?? 0) // the code is for layouts where digits need Shift
      const action =
        e.altKey ? (mod || e.shiftKey ? null : key === 'arrowup' ? () => step(-1) : key === 'arrowdown' ? () => step(1) : null)
        : !mod ? null
        : key === 'k' ? () => setPalette(true)
        : key === 'b' ? () => setSidebar((s) => !s)
        : key === ',' ? () => setView({ page: 'settings' })
        : key === 'o' && e.shiftKey ? () => newChat()
        : key === 'n' ? () => (e.shiftKey ? setGrouping('new') : setView({ page: 'agents', id: null }))
        : key === 'i' && !e.shiftKey ? () => document.getElementById('composer')?.focus()
        : key === '/' ? () => setShortcuts(true)
        : nth ? () => { if (listed[nth - 1]) openAgent(listed[nth - 1]) }
        : null
      if (action) {
        e.preventDefault()
        if (!document.querySelector('dialog[open]')) action()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  })

  return (
    <div className="flex h-full">
      <AvatarRenderer />
      {sidebar && (
        <Sidebar
          view={view} agents={agents} conversations={conversations} openAgentId={agentId} primaryId={settings.primary_agent_id} name={settings.name} theme={theme}
          onView={setView} onAgent={openAgent} onNewChat={() => newChat()} onSearch={() => setPalette(true)} onHide={() => setSidebar(false)}
          act={{
            patchAgent, patchConversation,
            setPrimary: (id) => void saveSettings({ primary_agent_id: id }).catch(() => {}),
            markRead: (id) => void markRead(id),
            newWindow: (target) => {
              const [key, id] = 'agent' in target ? ['agent', target.agent] : ['conversation', target.conversation]
              const url = `${location.pathname}?${key}=${encodeURIComponent(id)}#${sessionStorage.getItem('token') ?? ''}`
              window.open(url, '_blank', 'popup,width=1100,height=820')
            },
            newGroup: () => setGrouping('new'),
            editGroup: (id) => setGrouping(conversations.find((c) => c.id === id)!),
            editAgent: (id) => setView({ page: 'agents', id }),
            deleteAgent: async (id) => {
              if (agentId === id) newChat()
              await api.delete(`/agents/${id}`)
              await refresh()
            },
            deleteConversation: (id) => void removeConversation(id),
            connect: () => setConnecting('models'),
            connectApps: () => setConnecting('apps'),
            showShortcuts: () => setShortcuts(true),
            toggleTheme,
          }}
        />
      )}
      <main className="relative flex min-w-0 flex-1 flex-col">
        {!sidebar && (
          <button className="icon-btn absolute left-3 top-3 z-10" aria-label="Show sidebar" title="Show sidebar (Ctrl+B)" onClick={() => setSidebar(true)}>
            <PanelLeft size={16} />
          </button>
        )}
        {view.page === 'chat' && (
          <ChatPage
            key={view.id ?? `new-${view.agentId}`}
            id={view.id} title={conversation?.title ?? ''} conversation={conversation ?? null} inset={!sidebar}
            agent={agents.find((a) => a.id === agentId) ?? null} agents={agents} members={members}
            providers={providers} models={models} model={model}
            onModel={chooseModel} onSend={submit}
            onAgent={newChat} onEditAgent={(id) => setView({ page: 'agents', id })} onEditGroup={() => setGrouping(conversation!)}
            onConnect={() => setConnecting('models')}
          />
        )}
        {view.page === 'agents' && (
          <AgentsPage
            providers={providers} models={models} onConnect={() => setConnecting('models')}
            key={view.id} agents={agents} apps={apps} id={view.id} onConnectApps={() => setConnecting('apps')} onChat={(id) => openAgent(agents.find((a) => a.id === id)!)}
            onChange={async (openId) => {
              await refresh()
              setView({ page: 'agents', id: openId })
            }}
          />
        )}
        {view.page === 'skills' && <SkillsPage />}
        {view.page === 'routines' && <RoutinesPage agents={agents} onOpen={(id) => openAgent(agents.find((a) => a.id === id)!)} />}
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
        <ConnectDialog tab={connecting} providers={providers} apps={apps} onTab={setConnecting}
          onChanged={loadProviders} onAppsChanged={loadApps} onClose={() => setConnecting(null)} />
      )}
      {grouping && (
        <GroupDialog agents={agents} group={grouping === 'new' ? null : grouping} onSave={saveGroup} onClose={() => setGrouping(null)} />
      )}
      {shortcuts && <ShortcutsDialog onClose={() => setShortcuts(false)} />}
      {palette && (
        <Palette
          agents={agents} conversations={conversations} onClose={() => setPalette(false)}
          onOpen={(id) => setView({ page: 'chat', id, agentId: null })} onAgent={(id) => openAgent(agents.find((a) => a.id === id)!)}
          actions={[
            { label: 'New chat', keys: 'Ctrl+Shift+O', run: () => newChat() },
            { label: 'New agent', keys: 'Ctrl+N', run: () => setView({ page: 'agents', id: null }) },
            { label: 'New group', keys: 'Ctrl+Shift+N', run: () => setGrouping('new') },
            { label: 'Skills', run: () => setView({ page: 'skills' }) },
            { label: 'Routines', run: () => setView({ page: 'routines' }) },
            { label: 'Settings', keys: 'Ctrl+,', run: () => setView({ page: 'settings' }) },
            { label: 'Connect models', run: () => setConnecting('models') },
            { label: 'Connect apps', run: () => setConnecting('apps') },
            { label: theme === 'dark' ? 'Use light theme' : 'Use dark theme', run: toggleTheme },
            { label: 'Toggle sidebar', keys: 'Ctrl+B', run: () => setSidebar((s) => !s) },
            { label: 'Keyboard shortcuts', keys: 'Ctrl+/', run: () => setShortcuts(true) },
          ]}
        />
      )}
    </div>
  )
}
