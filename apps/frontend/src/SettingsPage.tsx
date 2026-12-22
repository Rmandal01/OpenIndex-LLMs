import { Cloud, Monitor } from 'lucide-react'
import { useState } from 'react'
import type { Agent, Conversation, Provider } from './api'
import { Avatar } from './Avatar'
import { ConfirmButton } from './ui'

const SHORTCUTS = [
  ['Search and commands', 'Ctrl+K'], ['New chat', 'Ctrl+Shift+O'], ['Show or hide the sidebar', 'Ctrl+B'],
  ['Settings', 'Ctrl+,'], ['Stop a reply', 'Esc'], ['New line in a message', 'Shift+Enter'], ['Options for a chat or agent', 'Right-click'],
]

export function SettingsPage({ name, providers, agents, conversations, theme, onName, onTheme, onConnect, onShow, onDeleteAll }: {
  name: string
  providers: Provider[]
  agents: Agent[]
  conversations: Conversation[]
  theme: 'dark' | 'light'
  onName: (name: string) => void
  onTheme: () => void
  onConnect: () => void
  onShow: (item: { agent: string } | { conversation: string }) => void
  onDeleteAll: () => Promise<void>
}) {
  const [draft, setDraft] = useState(name)
  const hiddenAgents = agents.filter((a) => a.hidden)
  const hiddenChats = conversations.filter((c) => c.hidden && !c.agent_id)

  return (
    <div className="flex-1 overflow-y-auto px-6">
      <div className="mx-auto flex max-w-2xl flex-col gap-10 pb-12 pt-14">
        <h1 className="text-2xl font-semibold tracking-tight">Settings</h1>

        <section>
          <h2 className="mb-3 font-semibold">Your name</h2>
          <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (draft.trim()) onName(draft.trim()) }}>
            <input className="field" maxLength={60} required value={draft} onChange={(e) => setDraft(e.target.value)} aria-label="Your name" />
            <button className="btn" disabled={!draft.trim() || draft.trim() === name}>Save</button>
          </form>
          <p className="mt-2 text-muted">Shown in the sidebar. It stays on this computer.</p>
        </section>

        <section>
          <div className="mb-3 flex items-center justify-between gap-4">
            <div>
              <h2 className="font-semibold">Models</h2>
              <p className="text-muted">Keys are kept in your system's credential store. Messages go straight from this computer to the provider you pick.</p>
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
          <dl className="divide-y divide-line">
            {SHORTCUTS.map(([label, keys]) => (
              <div key={label} className="flex justify-between py-2"><dt className="text-muted">{label}</dt><dd>{keys}</dd></div>
            ))}
          </dl>
        </section>

        <section className="flex items-center justify-between gap-6">
          <div>
            <h2 className="font-semibold">Delete all conversations</h2>
            <p className="text-muted">Permanently erases every conversation from this computer. Agents and providers stay.</p>
          </div>
          <ConfirmButton label="Delete all conversations" confirm="Delete everything?" className="btn" onConfirm={onDeleteAll}>Delete all</ConfirmButton>
        </section>
      </div>
    </div>
  )
}
