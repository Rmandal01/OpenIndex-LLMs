import { useEffect, useRef, useState } from 'react'
import { api, type Agent, type Conversation, type SearchHit } from './api'
import { excerpt } from './format'

interface Row { key: string; label: string; detail?: string; run: () => void }

export function Palette({ agents, conversations, actions, onOpen, onAgent, onClose }: {
  agents: Agent[]
  conversations: Conversation[]
  actions: { label: string; keys?: string; run: () => void }[]
  onOpen: (id: string) => void
  onAgent: (id: string) => void
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<SearchHit[]>([])
  const [at, setAt] = useState(0)
  const q = query.trim().toLowerCase()

  useEffect(() => dialog.current?.showModal(), [])
  useEffect(() => {
    if (!q) return setHits([])
    let current = true
    const t = setTimeout(() => {
      api.post<SearchHit[]>('/search', { q: q.slice(0, 1000) }).then((h) => current && setHits(h), () => current && setHits([]))
    }, 120)
    return () => { current = false; clearTimeout(t) }
  }, [q])

  const found: SearchHit[] = q ? hits : conversations.slice(0, 5).map((c) => ({ id: c.id, title: c.title, snippet: '' }))
  const groups: [string, Row[]][] = [
    ['Commands', actions.filter((a) => a.label.toLowerCase().includes(q)).map((a) => ({ key: a.label, label: a.label, detail: a.keys, run: a.run }))],
    ['Agents', agents.filter((a) => a.name.toLowerCase().includes(q)).map((a) => ({ key: a.id, label: `Chat with ${a.name}`, run: () => onAgent(a.id) }))],
    ['Conversations', found.map((h) => ({ key: h.id, label: h.title || 'New chat', detail: excerpt(h.snippet), run: () => onOpen(h.id) }))],
  ]
  if (q) groups.reverse() // when searching, conversations come first
  const rows = groups.flatMap(([, r]) => r)
  const active = Math.min(at, rows.length - 1)
  const choose = (row?: Row) => { if (row) { onClose(); row.run() } }

  useEffect(() => { dialog.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' }) }, [active])

  return (
    <dialog ref={dialog} aria-label="Search and commands" onClose={onClose} onClick={(e) => e.target === e.currentTarget && onClose()}
      className="mx-auto mt-[14vh] w-full max-w-xl overflow-hidden rounded-2xl border border-line bg-raised text-fg shadow-2xl">
      <input
        autoFocus role="combobox" aria-expanded aria-controls="palette-list" aria-activedescendant={rows[active] && `row-${rows[active].key}`}
        value={query} placeholder="Search conversations and commands" aria-label="Search conversations and commands"
        className="w-full border-b border-line bg-transparent px-5 py-4 text-[15px] pointer-coarse:text-base placeholder:text-muted"
        onChange={(e) => { setQuery(e.target.value); setAt(0) }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing || e.keyCode === 229) return // accepting typed Japanese or Chinese, not a command
          if (e.key === 'ArrowDown') { e.preventDefault(); setAt(Math.min(active + 1, rows.length - 1)) }
          if (e.key === 'ArrowUp') { e.preventDefault(); setAt(Math.max(active - 1, 0)) }
          if (e.key === 'Enter') { e.preventDefault(); choose(rows[active]) }
        }}
      />
      <div id="palette-list" role="listbox" className="max-h-[50vh] overflow-y-auto p-2">
        {rows.length === 0 && <p className="px-3 py-6 text-center text-muted">Nothing found</p>}
        {groups.map(([title, items]) => items.length > 0 && (
          <div key={title} role="group" aria-label={title} className="mb-2 last:mb-0">
            <p className="px-3 py-1 text-xs text-muted">{title}</p>
            {items.map((row) => {
              const i = rows.indexOf(row)
              return (
                <div key={row.key} id={`row-${row.key}`} role="option" aria-selected={i === active} onPointerMove={() => setAt(i)} onClick={() => choose(row)}
                  className={`flex cursor-pointer items-center justify-between gap-6 rounded-lg px-3 py-2 ${i === active ? 'bg-line' : ''}`}>
                  <span className="max-w-[60%] flex-none truncate">{row.label}</span>
                  {row.detail && <span className="truncate text-xs text-muted">{row.detail}</span>}
                </div>
              )
            })}
          </div>
        ))}
      </div>
    </dialog>
  )
}
