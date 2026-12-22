import {
  AppWindow, BellOff, Blocks, Plus, Copy, EyeOff, FolderInput, FolderPlus, Keyboard, MoreHorizontal, PanelLeft, Pencil, Pin, PinOff,
  Plug, Search, Settings2, SquarePen, SunMoon, Trash2, X,
} from 'lucide-react'
import { useState } from 'react'
import type { Agent, Conversation } from './api'
import type { View } from './App'
import { Avatar } from './Avatar'
import { groupByDate } from './format'
import { Menu, menuAt, type MenuAt, type MenuItem } from './Menu'

/** Named groups in alphabetical order, then everything else. */
function groupAgents(agents: Agent[]): [string, Agent[]][] {
  const groups = new Map<string, Agent[]>()
  for (const a of agents) groups.set(a.group_name, [...(groups.get(a.group_name) ?? []), a])
  const named = [...groups.keys()].filter(Boolean).sort((a, b) => a.localeCompare(b))
  const rest = groups.get('')
  return [
    ...named.map((name) => [name, groups.get(name)!] as [string, Agent[]]),
    ...(rest ? [[named.length ? 'Ungrouped' : 'Agents', rest] as [string, Agent[]]] : []),
  ]
}

export interface SidebarActions {
  patchAgent: (id: string, patch: { pinned?: boolean; hidden?: boolean; group_name?: string }) => void
  patchConversation: (id: string, patch: { title?: string; pinned?: boolean; hidden?: boolean }) => void
  markRead: (id: string) => void
  newWindow: (target: { conversation: string } | { agent: string }) => void
  editAgent: (id: string) => void
  deleteAgent: (id: string) => void
  deleteConversation: (id: string) => void
  connect: () => void
  connectApps: () => void
  toggleTheme: () => void
}

const initials = (name: string) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('')
const copy = (text: string) => void navigator.clipboard.writeText(text).catch(() => {})

export function Sidebar({ view, agents, conversations, openAgentId, name, theme, act, onView, onAgent, onNewChat, onSearch, onHide }: {
  view: View
  agents: Agent[]
  conversations: Conversation[]
  openAgentId: string | null
  name: string
  theme: 'dark' | 'light'
  act: SidebarActions
  onView: (v: View) => void
  onAgent: (agent: Agent) => void
  onNewChat: () => void
  onSearch: () => void
  onHide: () => void
}) {
  const [menu, setMenu] = useState<MenuAt | null>(null)
  const [renaming, setRenaming] = useState<string | null>(null)
  const openId = view.page === 'chat' ? view.id : null
  const shown = agents.filter((a) => !a.hidden)
  const pinned = shown.filter((a) => a.pinned)
  const chats = conversations.filter((c) => !c.agent_id && !c.hidden)
  const groups = [...new Set(agents.map((a) => a.group_name).filter(Boolean))].sort((a, b) => a.localeCompare(b))
  const heading = 'px-3 pb-1 text-xs text-muted'

  const agentMenu = (a: Agent): MenuItem[] => [
    { label: a.pinned ? 'Unpin' : 'Pin', icon: a.pinned ? <PinOff size={14} /> : <Pin size={14} />, onSelect: () => act.patchAgent(a.id, { pinned: !a.pinned }) },
    {
      label: 'Move to', icon: <FolderInput size={14} />, items: [
        ...groups.map((g): MenuItem => ({ label: g, disabled: g === a.group_name, onSelect: () => act.patchAgent(a.id, { group_name: g }) })),
        ...(groups.length ? ['separator' as const] : []),
        { label: 'No group', icon: <X size={14} />, disabled: !a.group_name, onSelect: () => act.patchAgent(a.id, { group_name: '' }) },
        { label: 'New group', icon: <FolderPlus size={14} />, onSelect: () => act.editAgent(a.id) },
      ],
    },
    { label: 'Mark as read', icon: <BellOff size={14} />, disabled: !a.unread, onSelect: () => act.markRead(a.conversation_id!) },
    { label: 'New window', icon: <AppWindow size={14} />, onSelect: () => act.newWindow({ agent: a.id }) },
    'separator',
    { label: 'Copy conversation ID', icon: <Copy size={14} />, disabled: !a.conversation_id, onSelect: () => copy(a.conversation_id!) },
    { label: 'Edit agent', icon: <Pencil size={14} />, onSelect: () => act.editAgent(a.id) },
    'separator',
    { label: 'Hide from sidebar', icon: <EyeOff size={14} />, onSelect: () => act.patchAgent(a.id, { hidden: true }) },
    { label: 'Delete', icon: <Trash2 size={14} />, danger: true, confirm: 'Delete agent? Chats are kept', onSelect: () => act.deleteAgent(a.id) },
  ]

  const chatMenu = (c: Conversation): MenuItem[] => [
    { label: c.pinned ? 'Unpin' : 'Pin', icon: c.pinned ? <PinOff size={14} /> : <Pin size={14} />, onSelect: () => act.patchConversation(c.id, { pinned: !c.pinned }) },
    { label: 'Rename', icon: <Pencil size={14} />, onSelect: () => setRenaming(c.id) },
    { label: 'Mark as read', icon: <BellOff size={14} />, disabled: !c.unread, onSelect: () => act.markRead(c.id) },
    { label: 'New window', icon: <AppWindow size={14} />, onSelect: () => act.newWindow({ conversation: c.id }) },
    'separator',
    { label: 'Copy conversation ID', icon: <Copy size={14} />, onSelect: () => copy(c.id) },
    'separator',
    { label: 'Hide from sidebar', icon: <EyeOff size={14} />, onSelect: () => act.patchConversation(c.id, { hidden: true }) },
    { label: 'Delete', icon: <Trash2 size={14} />, danger: true, confirm: 'Delete permanently?', onSelect: () => act.deleteConversation(c.id) },
  ]

  const accountMenu: MenuItem[] = [
    { label: 'Settings', icon: <Settings2 size={14} />, onSelect: () => onView({ page: 'settings' }) },
    { label: 'Connect models', icon: <Plug size={14} />, onSelect: act.connect },
    { label: 'Connect apps', icon: <Blocks size={14} />, onSelect: act.connectApps },
    { label: theme === 'dark' ? 'Use light theme' : 'Use dark theme', icon: <SunMoon size={14} />, onSelect: act.toggleTheme },
    { label: 'Keyboard shortcuts', icon: <Keyboard size={14} />, onSelect: () => onView({ page: 'settings' }) },
  ]

  const more = (label: string, items: MenuItem[]) => (
    <button type="button" aria-label={`Options for ${label}`} aria-haspopup="menu" onClick={(e) => setMenu(menuAt(e, items))}
      className="icon-btn hidden !w-6 group-focus-within:inline-flex group-hover:inline-flex">
      <MoreHorizontal size={14} />
    </button>
  )

  return (
    <nav aria-label="Main" className="flex w-72 flex-none flex-col border-r border-line">
      <div className="flex h-14 flex-none items-center gap-1 pl-5 pr-3">
        <span className="mr-auto text-lg font-semibold tracking-tight">index</span>
        <button className="icon-btn" aria-label="Search" title="Search (Ctrl+K)" onClick={onSearch}><Search size={16} /></button>
        <button className="icon-btn" aria-label="New chat" title="New chat (Ctrl+Shift+O)" onClick={onNewChat}><SquarePen size={16} /></button>
        <button className="icon-btn" aria-label="Hide sidebar" title="Hide sidebar (Ctrl+B)" onClick={onHide}><PanelLeft size={16} /></button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        {pinned.length > 0 && (
          <div className="mb-4 flex flex-wrap justify-around gap-y-3 px-1 pt-2" role="group" aria-label="Pinned agents">
            {pinned.map((a) => (
              <button key={a.id} onClick={() => onAgent(a)} onContextMenu={(e) => setMenu(menuAt(e, agentMenu(a)))}
                aria-current={openAgentId === a.id ? 'page' : undefined}
                className={`flex w-20 flex-col items-center gap-1 rounded-xl py-2 hover:bg-line ${openAgentId === a.id ? 'bg-line' : ''}`}>
                <Avatar agent={a} size={56} unread={a.unread} />
                <span className="w-full truncate px-1 text-center text-xs">{a.name}</span>
              </button>
            ))}
          </div>
        )}

        {groupAgents(shown.filter((a) => !a.pinned)).map(([label, items]) => (
          <section key={label} className="mb-4">
            <h2 className={heading}>{label}</h2>
            {items.map((a) => (
              <div key={a.id} onContextMenu={(e) => setMenu(menuAt(e, agentMenu(a)))}
                className={`group flex items-center rounded-xl pr-2 hover:bg-line ${openAgentId === a.id ? 'bg-line' : ''}`}>
                <button onClick={() => onAgent(a)} aria-current={openAgentId === a.id ? 'page' : undefined}
                  className="flex min-w-0 flex-1 items-center gap-3 py-1.5 pl-2 text-left">
                  <Avatar agent={a} size={40} />
                  <span className="min-w-0 flex-1">
                    <span className="block truncate font-medium">{a.name}</span>
                    <span className="block truncate text-xs text-muted">{a.preview ?? 'No messages yet'}</span>
                  </span>
                </button>
                {more(a.name, agentMenu(a))}
                {a.unread && <span className="ml-1 size-2 flex-none rounded-full bg-fg" role="img" aria-label="Unread reply" />}
              </div>
            ))}
          </section>
        ))}

        <button className="mb-4 flex h-9 w-full items-center gap-3 rounded-lg px-3 text-muted hover:bg-line hover:text-fg"
          aria-current={view.page === 'agents' && !view.id ? 'page' : undefined}
          onClick={() => onView({ page: 'agents', id: null })}>
          <Plus size={16} />New agent
        </button>

        {groupByDate(chats).map(([label, items]) => (
          <section key={label} className="mb-4">
            <h2 className={heading}>{label === 'Pinned' ? 'Pinned chats' : label}</h2>
            {items.map((c) => renaming === c.id ? (
              <input
                key={c.id} autoFocus defaultValue={c.title} maxLength={80} aria-label="Conversation title" className="field !h-9 !px-3"
                onFocus={(e) => e.target.select()}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') e.currentTarget.blur()
                  if (e.key === 'Escape') { e.currentTarget.value = c.title; e.currentTarget.blur() }
                }}
                onBlur={(e) => {
                  const title = e.target.value.trim()
                  if (title && title !== c.title) act.patchConversation(c.id, { title })
                  setRenaming(null)
                }}
              />
            ) : (
              <div key={c.id} onContextMenu={(e) => setMenu(menuAt(e, chatMenu(c)))}
                className={`group flex h-9 items-center rounded-lg pr-2 hover:bg-line ${openId === c.id ? 'bg-line' : ''}`}>
                <button className="flex h-full min-w-0 flex-1 items-center gap-2 pl-3 text-left" aria-current={openId === c.id ? 'page' : undefined}
                  onClick={() => onView({ page: 'chat', id: c.id, agentId: null })}>
                  <span className="truncate">{c.title || 'New chat'}</span>
                </button>
                {more(c.title || 'New chat', chatMenu(c))}
                {!!c.unread && <span className="ml-1 size-2 flex-none rounded-full bg-fg" role="img" aria-label="Unread reply" />}
              </div>
            ))}
          </section>
        ))}
      </div>

      <div className="border-t border-line p-2">
        <button type="button" aria-haspopup="menu" aria-label={`${name}: account and settings`}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect()
            setMenu({ x: r.left, y: r.top - 4 - accountMenu.length * 36 - 10, items: accountMenu })
          }}
          className={`flex h-11 w-full items-center gap-3 rounded-lg px-2 hover:bg-line ${view.page === 'settings' ? 'bg-line' : ''}`}>
          <span className="flex size-8 flex-none items-center justify-center rounded-full bg-line text-xs font-semibold" aria-hidden>{initials(name)}</span>
          <span className="flex-1 truncate text-left">{name}</span>
          <Settings2 size={16} className="text-muted" />
        </button>
      </div>

      {menu && <Menu at={menu} onClose={() => setMenu(null)} />}
    </nav>
  )
}
