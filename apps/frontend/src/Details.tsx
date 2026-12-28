import { Pencil, Trash2, X } from 'lucide-react'
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api, type Agent, type Memory, type Routine } from './api'
import { Avatar } from './Avatar'
import { scheduleText } from './format'
import { want } from './found'
import { Library } from './Library'
import type { Reply } from './made'
import { ConfirmButton, Switch } from './ui'

const here = Intl.DateTimeFormat().resolvedOptions().timeZone
const when = (iso: string, timeZone = here) => new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short', timeZone })

/** What an agent does on its own and what it remembers, beside its chat. */
export function Details({ agent, guest, onEdit, onOpen, onClose }: { agent: Agent; guest: boolean; onOpen: (conversation: string) => void; onEdit: () => void; onClose: () => void }) {
  const [routines, setRoutines] = useState<Routine[] | null>(null)
  const [memories, setMemories] = useState<Memory[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const panel = useRef<HTMLElement>(null)
  const close = useRef<HTMLButtonElement>(null)
  const memoryHeading = useRef<HTMLHeadingElement>(null)

  // Focus moves in when the panel opens and back to the name when it closes.
  useLayoutEffect(() => {
    const opener = document.activeElement as HTMLElement | null
    const box = panel.current!
    close.current!.focus()
    return () => { if (box.contains(document.activeElement)) queueMicrotask(() => opener?.focus()) } // later, as a covered chat can't take the focus yet
  }, [])

  const refresh = useCallback(() => Promise.all([
    api.get<Routine[]>('/routines').then((all) => setRoutines(all.filter((r) => r.agent_id === agent.id))),
    api.get<Memory[]>(`/memories?agent_id=${encodeURIComponent(agent.id)}`).then(setMemories),
  ]).then(() => {}, (e: Error) => setError(e.message)), [agent.id])
  // `agent` is new on every poll, which picks up what the agent adds while it works.
  useEffect(() => { void refresh() }, [agent, refresh])

  const change = async (request: Promise<unknown>) => {
    setError(null)
    try {
      await request
    } catch (e) {
      setError((e as Error).message)
    }
    await refresh()
  }

  const show = (reply: Reply) => {
    want(reply.id)
    if (getComputedStyle(panel.current!).position === 'absolute') { // it covers the chat
      (document.activeElement as HTMLElement | null)?.blur() // the message gets the focus, not the name
      onClose()
    }
    onOpen(reply.conversation_id)
  }

  return (
    <aside ref={panel} aria-label={`Details of ${agent.name}`} className="appear flex w-80 flex-none flex-col overflow-y-auto scroll-pt-14 border-l border-line px-5 pb-6 @max-3xl:absolute @max-3xl:inset-0 @max-3xl:w-full @max-3xl:border-0 @max-3xl:bg-bg"
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return
        e.preventDefault() // keeps Esc from stopping a reply
        onClose()
      }}>
      <div className="sticky top-0 z-[1] flex h-14 flex-none items-center justify-end gap-1 bg-bg">
        <button className="icon-btn" aria-label={`Edit ${agent.name}`} title={`Edit ${agent.name}`} onClick={onEdit}><Pencil size={16} /></button>
        <button ref={close} className="icon-btn" aria-label="Close details" title="Close (Esc)" onClick={onClose}><X size={16} /></button>
      </div>
      <div className="flex items-center gap-3">
        <Avatar agent={agent} size={80} />
        <div className="min-w-0">
          <h2 className="truncate text-lg font-semibold">{agent.name}</h2>
          {agent.label && <p className="break-words text-muted">{agent.label}</p>}
        </div>
      </div>
      {error && <p role="alert" className="mt-4 break-words">{error}</p>}

      {!guest && <h3 className="mt-6 font-semibold">Routines</h3>}
      {!guest && routines?.length === 0 && <p className="mt-2 text-muted">No routines yet. Ask {agent.name} to do something on a schedule.</p>}
      <ul>
        {!guest && routines?.map((r) => (
          <li key={r.id} className="mt-3 flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <p className="break-words">{r.name}</p>
              <p className="text-xs text-muted">{scheduleText(r.schedule)}{r.timezone !== here && ` (${r.timezone})`}</p>
              <p className="text-xs text-muted">{r.paused ? 'Off' : r.next_run_at ? `Next: ${when(r.next_run_at, r.timezone)}` : 'Done'}{r.runs.some((run) => run.needs_you) ? '. Needs you' : r.runs[0]?.status === 'failed' && '. Last run failed'}</p>
            </div>
            {r.next_run_at && <Switch on={!r.paused} label={r.name} onClick={() => void change(api.patch(`/routines/${r.id}`, { paused: !r.paused }))} />}
          </li>
        ))}
      </ul>

      <Library agent={agent} onShow={show} />

      <h3 ref={memoryHeading} tabIndex={-1} className="mt-6 font-semibold">Memories</h3>
      {memories?.length === 0 && <p className="mt-2 text-muted">Nothing remembered yet.</p>}
      <ul>
        {memories?.map((m) => (
          <li key={m.id} className="mt-3 flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <p className="whitespace-pre-wrap break-words">{m.content}</p>
              <p className="text-xs text-muted">{when(m.created_at)}{!m.agent_id && ', shared with all agents'}</p>
            </div>
            <ConfirmButton label={`Delete memory: ${m.content}`} confirm={m.agent_id ? 'Delete?' : 'Delete for all agents?'} className="icon-btn"
              onConfirm={() => { memoryHeading.current?.focus(); void change(api.delete(`/memories/${m.id}`)) }}>
              <Trash2 size={14} />
            </ConfirmButton>
          </li>
        ))}
      </ul>
    </aside>
  )
}
