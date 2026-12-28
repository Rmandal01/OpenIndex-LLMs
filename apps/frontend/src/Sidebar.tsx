import {
  AppWindow, BellOff, Blocks, Plus, ChevronsUpDown, Clock, Copy, CopyPlus, EyeOff, FolderInput, FolderPlus, Keyboard, LoaderCircle, LogOut, MoreHorizontal, PanelLeft, Pencil, Pin, PinOff,
  Plug, Power, ScrollText, Search, Settings2, SquarePen, Star, SunMoon, Trash2, Users, X,
} from 'lucide-react'
import { useCallback, useRef, useState } from 'react'
import { hosted, type Agent, type Conversation } from './api'
import type { View } from './App'
import { Avatar } from './Avatar'
import { excerpt, groupByDate } from './format'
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

/** Everything the sidebar lists, in order from top to bottom. */
export function arrange(agents: Agent[], conversations: Conversation[], primaryId: string | null | undefined) {
  const shown = agents.filter((a) => !a.hidden)
  const primary = shown.find((a) => a.id === primaryId)
  const rest = shown.filter((a) => a !== primary)
  const chats = conversations.filter((c) => !c.agent_id && !c.hidden)
  return {
    shown, primary,
    pinned: rest.filter((a) => a.pinned),
    sections: groupAgents(rest.filter((a) => !a.pinned)),
    groupChats: chats.filter((c) => c.agent_ids.length > 0),
    dated: groupByDate(chats.filter((c) => !c.agent_ids.length)),
  }
}

/** Says what is going on in words, not only with an icon. */
function Status({ activity, needsYou, compact = false }: { activity: Conversation['activity']; needsYou: boolean; compact?: boolean }) {
  if (!activity && !needsYou) return null
  const waiting = activity !== 'working'
  return (
    <span key={activity} className={`appear flex flex-none items-center gap-1 ${compact ? 'text-center text-[11px] leading-tight' : 'text-xs'} ${!waiting ? 'text-muted' : compact ? 'font-medium text-fg' : 'rounded-full bg-fg px-2 py-0.5 font-medium text-bg'}`}>
      {!compact && !waiting && <LoaderCircle size={12} className="motion-safe:animate-spin" aria-hidden />}
      {activity === 'waiting' ? 'Needs approval' : waiting ? 'Needs you' : 'Working'}
    </span>
  )
}

const Unread = () => <span className="appear size-2 flex-none rounded-full bg-fg" role="img" aria-label="Unread reply" />

export interface SidebarActions {
  patchAgent: (id: string, patch: { pinned?: boolean; hidden?: boolean; group_name?: string }) => void
  patchConversation: (id: string, patch: { title?: string; pinned?: boolean; hidden?: boolean }) => void
  setPrimary: (agentId: string | null) => void
  markRead: (id: string) => void
  newWindow: (target: { conversation: string } | { agent: string }) => void
  editAgent: (id: string) => void
  duplicateAgent: (id: string) => void
  newAgent: () => void
  newGroup: () => void
  editGroup: (id: string) => void
  deleteAgent: (id: string) => void
  deleteConversation: (id: string) => void
  connect: () => void
  connectApps?: () => void // not for guests
  showShortcuts: () => void
  toggleTheme: () => void
  leave?: () => void // quits Index, or signs out of a hosted one; not in the app window, where closing it quits
}

const initials = (name: string) => name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0].toUpperCase()).join('')
const copy = (text: string) => void navigator.clipboard.writeText(text).catch(() => {})

export function Sidebar({ view, agents, conversations: current, openAgentId, primaryId, name, guest, theme, act, onView, onAgent, onNewChat, onSearch, onHide }: {
  view: View
  agents: Agent[]
  conversations: Conversation[]
  openAgentId: string | null
  primaryId: string | null | undefined
  name: string
  guest: boolean
  theme: 'dark' | 'light'
  act: SidebarActions
  onView: (v: View) => void
  onAgent: (agent: Agent) => void
  onNewChat: () => void
  onSearch: () => void
  onHide: () => void
}) {
  const [menu, setMenu] = useState<MenuAt | null>(null)
  const closeMenu = useCallback(() => setMenu(null), []) // stable, or an open menu would move focus back to its first item
  const [renaming, setRenaming] = useState<string | null>(null)
  // While you rename a chat its row must stay put: moving to another section would lose what you typed.
  const held = useRef(current)
  if (!renaming) held.current = current
  const conversations = held.current
  const openId = view.page === 'chat' ? view.id : null
  const { shown, primary, pinned, sections, groupChats, dated } = arrange(agents, conversations, primaryId)
  const activityOf = (a: Agent) => {
    const all = conversations.filter((c) => c.agent_id === a.id).map((c) => c.activity)
    return all.find((s) => s === 'waiting') ?? all.find(Boolean) ?? null
  }
  const needsYou = (a: Agent) => conversations.some((c) => c.agent_id === a.id && c.needs_you)
  const groups = [...new Set(agents.map((a) => a.group_name).filter(Boolean))].sort((a, b) => a.localeCompare(b))
  const heading = 'px-3 pb-1 text-xs text-muted'

  const agentMenu = (a: Agent): MenuItem[] => [
    { label: a === primary ? 'Stop being primary' : 'Make primary', icon: <Star size={14} />, onSelect: () => act.setPrimary(a === primary ? null : a.id) },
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
    { label: 'Duplicate', icon: <CopyPlus size={14} />, onSelect: () => act.duplicateAgent(a.id) },
    'separator',
    { label: 'Hide from sidebar', icon: <EyeOff size={14} />, onSelect: () => act.patchAgent(a.id, { hidden: true }) },
    { label: 'Delete', icon: <Trash2 size={14} />, danger: true, confirm: 'Delete agent? Chats are kept', onSelect: () => act.deleteAgent(a.id) },
  ]

  const chatMenu = (c: Conversation): MenuItem[] => [
    { label: c.pinned ? 'Unpin' : 'Pin', icon: c.pinned ? <PinOff size={14} /> : <Pin size={14} />, onSelect: () => act.patchConversation(c.id, { pinned: !c.pinned }) },
    { label: 'Rename', icon: <Pencil size={14} />, onSelect: () => setRenaming(c.id) },
    ...(c.agent_ids.length ? [{ label: 'Edit group', icon: <Users size={14} />, onSelect: () => act.editGroup(c.id) }] : []),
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
    ...(act.connectApps ? [{ label: 'Connect apps', icon: <Blocks size={14} />, onSelect: act.connectApps }] : []),
    { label: theme === 'dark' ? 'Use light theme' : 'Use dark theme', icon: <SunMoon size={14} />, onSelect: act.toggleTheme },
    { label: 'Keyboard shortcuts', icon: <Keyboard size={14} />, onSelect: act.showShortcuts },
    ...(act.leave ? [{ label: hosted ? 'Sign out' : 'Quit Index', icon: hosted ? <LogOut size={14} /> : <Power size={14} />, onSelect: act.leave }] : []),
  ]

  const more = (label: string, items: MenuItem[]) => (
    <button type="button" aria-label={`Options for ${label}`} aria-haspopup="menu" onClick={(e) => setMenu(menuAt(e, items))}
      className="icon-btn hidden !w-6 group-focus-within:inline-flex group-hover:inline-flex [@media(hover:none)]:inline-flex">
      <MoreHorizontal size={14} />
    </button>
  )

  const chatRow = (c: Conversation, members: Agent[] = []) => {
    const label = c.title || members.map((a) => a.name).join(', ') || 'New chat'
    return renaming === c.id ? (
      <input
        key={c.id} autoFocus defaultValue={c.title} maxLength={80} aria-label="Conversation title" className="field !h-9 !px-3"
        onFocus={(e) => e.target.select()}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.keyCode === 229) return // accepting typed Japanese or Chinese, not a command
          if (e.key === 'Enter') e.currentTarget.blur()
          if (e.key === 'Escape') { e.preventDefault(); e.currentTarget.value = c.title; e.currentTarget.blur() } // keeps Esc from stopping a reply
        }}
        onBlur={(e) => {
          const title = e.target.value.trim()
          if (title && title !== c.title) act.patchConversation(c.id, { title })
          setRenaming(null)
        }}
      />
    ) : (
      <div key={c.id} onContextMenu={(e) => setMenu(menuAt(e, chatMenu(c)))}
        className={`group flex h-9 items-center rounded-lg pr-2 pointer-coarse:h-11 hover:bg-line ${openId === c.id ? 'bg-line' : ''}`}>
        <button className="flex h-full min-w-0 flex-1 items-center gap-2 pl-3 text-left" aria-current={openId === c.id ? 'page' : undefined}
          onClick={() => onView({ page: 'chat', id: c.id, agentId: null })}>
          {members.length > 0 && <span className="flex flex-none -space-x-2.5">{members.map((a) => <Avatar key={a.id} agent={a} size={28} />)}</span>}
          <span className="min-w-0 flex-1 truncate">{label}</span>
          <Status activity={c.activity} needsYou={!!c.needs_you} />
          {!!c.unread && <Unread />}
        </button>
        {more(label, chatMenu(c))}
      </div>
    )
  }

  const agentRow = (a: Agent, size = 40) => (
    <div key={a.id} onContextMenu={(e) => setMenu(menuAt(e, agentMenu(a)))}
      className={`group flex items-center rounded-xl pr-2 hover:bg-line ${openAgentId === a.id ? 'bg-line' : ''}`}>
      <button onClick={() => onAgent(a)} aria-current={openAgentId === a.id ? 'page' : undefined}
        className="flex min-w-0 flex-1 items-center gap-3 py-1.5 pl-2 text-left">
        <Avatar agent={a} size={size} />
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2"><span className="min-w-0 flex-1 truncate font-medium">{a.name}</span><Status activity={activityOf(a)} needsYou={needsYou(a)} /></span>
          <span className="flex items-center gap-2"><span key={activityOf(a) ? 'working' : a.preview} className="appear min-w-0 flex-1 truncate text-xs text-muted">{a.preview == null ? a.label || 'No messages yet' : excerpt(a.preview)}</span>{a.unread && <Unread />}</span>
        </span>
      </button>
      {more(a.name, agentMenu(a))}
    </div>
  )

  const navButton = (label: string, icon: React.ReactNode, onClick: () => void, current = false) => (
    <button className={`flex h-9 items-center gap-3 rounded-lg px-3 hover:bg-line hover:text-fg ${current ? 'bg-line text-fg' : 'text-muted'}`}
      aria-current={current ? 'page' : undefined} onClick={onClick}>
      {icon}{label}
    </button>
  )

  return (
    <nav aria-label="Main" className="flex w-72 flex-none flex-col border-r border-line bg-bg">
      <div className="flex h-14 flex-none items-center gap-1 pl-5 pr-3">
        <span className="mr-auto text-lg font-semibold tracking-tight">index</span>
        <button className="icon-btn" aria-label="Search" title="Search (Ctrl+K)" onClick={onSearch}><Search size={16} /></button>
        <button className="icon-btn" aria-label="New chat" title="New chat (Ctrl+Shift+O)" onClick={onNewChat}><SquarePen size={16} /></button>
        <button className="icon-btn" aria-label="Hide sidebar" title="Hide sidebar (Ctrl+B)" onClick={onHide}><PanelLeft size={16} /></button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-2 pb-4">
        <div className="mb-4 grid grid-cols-2 pointer-coarse:mb-0">
          {navButton('New agent', <Plus size={16} />, act.newAgent)}
          {navButton('New group', <Users size={16} />, act.newGroup)}
          {navButton('Skills', <ScrollText size={16} />, () => onView({ page: 'skills' }), view.page === 'skills')}
          {!guest && navButton('Routines', <Clock size={16} />, () => onView({ page: 'routines' }), view.page === 'routines')}
        </div>

        {shown.length > 0 && (
          <section className="mb-4">
            <div className={`${heading} flex items-center justify-between !pr-2 pointer-coarse:items-end`}>
              <h2>Primary agent</h2>
              {/* A real select, laid over its label, so a long list scrolls and works from the keyboard. */}
              <span className="relative flex items-center gap-1 rounded px-1 pointer-coarse:h-11 pointer-coarse:items-end focus-within:outline-2 focus-within:outline-muted hover:text-fg">
                {primary ? 'Change' : 'Choose'}<ChevronsUpDown size={12} aria-hidden />
                <select className="absolute inset-0 w-full opacity-0" aria-label="Primary agent" value={primary?.id ?? ''} onChange={(e) => act.setPrimary(e.target.value || null)}>
                  <option value="">None</option>
                  {[...shown].sort((a, b) => a.name.localeCompare(b.name)).map((a) => <option key={a.id} value={a.id}>{a.name}</option>)}
                </select>
              </span>
            </div>
            {primary && agentRow(primary, 48)}
          </section>
        )}

        {pinned.length > 0 && (
          <div className="mb-4 flex flex-wrap justify-around gap-y-3 px-1 pt-2" role="group" aria-label="Pinned agents">
            {pinned.map((a) => (
              <button key={a.id} onClick={() => onAgent(a)} onContextMenu={(e) => setMenu(menuAt(e, agentMenu(a)))}
                aria-current={openAgentId === a.id ? 'page' : undefined}
                className={`flex w-20 flex-col items-center gap-1 rounded-xl py-2 hover:bg-line ${openAgentId === a.id ? 'bg-line' : ''}`}>
                <Avatar agent={a} size={64} unread={a.unread} />
                <span className="w-full truncate px-1 text-center text-xs">{a.name}</span>
                {a.label && <span className="w-full truncate px-1 text-center text-[11px] leading-tight text-muted">{a.label}</span>}
                <Status activity={activityOf(a)} needsYou={needsYou(a)} compact />
              </button>
            ))}
          </div>
        )}

        {sections.map(([label, items]) => (
          <section key={label} className="mb-4">
            <h2 className={heading}>{label}</h2>
            {items.map((a) => agentRow(a))}
          </section>
        ))}

        {groupChats.length > 0 && (
          <section className="mb-4">
            <h2 className={heading}>Groups</h2>
            {groupChats.map((c) => chatRow(c, c.agent_ids.flatMap((id) => agents.find((a) => a.id === id) ?? [])))}
          </section>
        )}

        {dated.map(([label, items]) => (
          <section key={label} className="mb-4">
            <h2 className={heading}>{label === 'Pinned' ? 'Pinned chats' : label}</h2>
            {items.map((c) => chatRow(c))}
          </section>
        ))}
      </div>

      <div className="border-t border-line p-2">
        <button type="button" aria-haspopup="menu" aria-label={`${name}: account and settings`}
          onClick={(e) => {
            const r = e.currentTarget.getBoundingClientRect()
            const row = matchMedia('(pointer: coarse)').matches ? 44 : 36
            setMenu({ x: r.left, y: r.top - 4 - accountMenu.length * row - 10, items: accountMenu })
          }}
          className={`flex h-11 w-full items-center gap-3 rounded-lg px-2 hover:bg-line ${view.page === 'settings' ? 'bg-line' : ''}`}>
          <span className="flex size-8 flex-none items-center justify-center rounded-full bg-line text-xs font-semibold" aria-hidden>{initials(name)}</span>
          <span className="flex-1 truncate text-left">{name}</span>
          <Settings2 size={16} className="text-muted" />
        </button>
      </div>

      {menu && <Menu at={menu} onClose={closeMenu} />}
    </nav>
  )
}
