import { PanelLeft } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type Agent, type App as AppInfo, type Conversation, type ModelChoice, type Provider, type Settings } from './api'
import { AgentsPage } from './Agents'
import { AvatarRenderer } from './Avatar'
import { ChatPage } from './Chat'
import { ConnectDialog } from './ConnectDialog'
import { useModels } from './ModelPicker'
import { Palette } from './Palette'
import { forget, send, startEmpty } from './sessions'
import { SettingsPage } from './SettingsPage'
import { Sidebar } from './Sidebar'

export type View =
  | { page: 'chat'; id: string | null; agentId: string | null }
  | { page: 'agents'; id: string | null }
  | { page: 'settings' }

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
  const [name, setName] = useState(initial.settings.name)
  const [connecting, setConnecting] = useState<'models' | 'apps' | null>(null)
  const [apps, setApps] = useState<AppInfo[]>([])
  const [conversations, setConversations] = useState(initial.conversations)
  const [agents, setAgents] = useState(initial.agents)
  const [providers, setProviders] = useState(initial.providers)
  const [theme, setTheme] = useState(initial.settings.theme ?? 'dark')
  const [chosen, setChosen] = useState(initial.settings.last_model ?? null)
  const [sidebar, setSidebar] = useState(true)
  const [palette, setPalette] = useState(false)
  const models = useModels(providers)
  const model = chosen && providers.some((p) => p.id === chosen.provider_id) ? chosen : null
  const openId = view.page === 'chat' ? view.id : null
  const open = useRef(openId)
  open.current = openId

  const refresh = useCallback(
    () => Promise.all([
      api.get<Conversation[]>('/conversations').then(setConversations),
      api.get<Agent[]>('/agents').then(setAgents),
    ]),
    [],
  )
  const markRead = useCallback((id: string) => api.post(`/conversations/${id}/read`, {}).then(refresh, () => {}), [refresh])

  useEffect(() => { if (openId) void markRead(openId) }, [openId, markRead])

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
    setTimeout(refresh, 150) // the title and order are saved as the turn starts
    const ok = await done
    // A reply you watched arrive is read; one that finished while you were elsewhere stays unread.
    await (open.current === id ? markRead(id) : refresh())
    return ok
  }

  const saveName = (next: string) => {
    setName(next)
    void api.patch('/settings', { name: next })
  }
  const patchAgent = (id: string, patch: object) => api.patch(`/agents/${id}`, patch).then(refresh)
  const patchConversation = (id: string, patch: object) => api.patch(`/conversations/${id}`, patch).then(refresh)
  const loadProviders = () => api.get<Provider[]>('/providers').then(setProviders)
  const loadApps = useCallback(() => api.get<AppInfo[]>('/apps').then(setApps), [])
  useEffect(() => { void loadApps() }, [loadApps])

  const removeConversation = async (id: string) => {
    forget(id)
    if (view.page === 'chat' && view.id === id) newChat()
    await api.delete(`/conversations/${id}`)
    await refresh()
  }

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey)) return
      const key = e.key.toLowerCase()
      const action =
        key === 'k' ? () => setPalette(true)
        : key === 'b' ? () => setSidebar((s) => !s)
        : key === ',' ? () => setView({ page: 'settings' })
        : key === 'o' && e.shiftKey ? () => newChat()
        : null
      if (action) {
        e.preventDefault()
        action()
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const conversation = view.page === 'chat' ? conversations.find((c) => c.id === view.id) : undefined
  const agentId = view.page === 'chat' ? (conversation ? conversation.agent_id : view.agentId)
    : view.page === 'agents' ? view.id : null

  return (
    <div className="flex h-full">
      <AvatarRenderer />
      {sidebar && (
        <Sidebar
          view={view} agents={agents} conversations={conversations} openAgentId={agentId} name={name} theme={theme}
          onView={setView} onAgent={openAgent} onNewChat={() => newChat()} onSearch={() => setPalette(true)} onHide={() => setSidebar(false)}
          act={{
            patchAgent, patchConversation,
            markRead: (id) => void markRead(id),
            newWindow: (target) => {
              const [key, id] = 'agent' in target ? ['agent', target.agent] : ['conversation', target.conversation]
              const url = `${location.pathname}?${key}=${encodeURIComponent(id)}#${sessionStorage.getItem('token') ?? ''}`
              window.open(url, '_blank', 'popup,width=1100,height=820')
            },
            editAgent: (id) => setView({ page: 'agents', id }),
            deleteAgent: async (id) => {
              if (agentId === id) newChat()
              await api.delete(`/agents/${id}`)
              await refresh()
            },
            deleteConversation: (id) => void removeConversation(id),
            connect: () => setConnecting('models'),
            connectApps: () => setConnecting('apps'),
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
            id={view.id} title={conversation?.title ?? ''} inset={!sidebar}
            agent={agents.find((a) => a.id === agentId) ?? null} agents={agents}
            providers={providers} models={models} model={model}
            onModel={chooseModel} onSend={submit}
            onAgent={newChat} onEditAgent={(id) => setView({ page: 'agents', id })}
            onConnect={() => setConnecting('models')}
          />
        )}
        {view.page === 'agents' && (
          <AgentsPage
            key={view.id} agents={agents} apps={apps} id={view.id} onConnectApps={() => setConnecting('apps')} onChat={(id) => openAgent(agents.find((a) => a.id === id)!)}
            onChange={async (openId) => {
              await refresh()
              setView({ page: 'agents', id: openId })
            }}
          />
        )}
        {view.page === 'settings' && (
          <SettingsPage
            name={name} providers={providers} agents={agents} conversations={conversations} theme={theme}
            onName={saveName} onTheme={toggleTheme} onConnect={() => setConnecting('models')}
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
      {palette && (
        <Palette
          agents={agents} conversations={conversations} onClose={() => setPalette(false)}
          onOpen={(id) => setView({ page: 'chat', id, agentId: null })} onAgent={(id) => openAgent(agents.find((a) => a.id === id)!)}
          actions={[
            { label: 'New chat', keys: 'Ctrl+Shift+O', run: () => newChat() },
            { label: 'New agent', run: () => setView({ page: 'agents', id: null }) },
            { label: 'Settings', keys: 'Ctrl+,', run: () => setView({ page: 'settings' }) },
            { label: 'Connect models', run: () => setConnecting('models') },
            { label: 'Connect apps', run: () => setConnecting('apps') },
            { label: theme === 'dark' ? 'Use light theme' : 'Use dark theme', run: toggleTheme },
            { label: 'Toggle sidebar', keys: 'Ctrl+B', run: () => setSidebar((s) => !s) },
          ]}
        />
      )}
    </div>
  )
}
