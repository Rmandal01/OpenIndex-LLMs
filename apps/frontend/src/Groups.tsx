import { useEffect, useRef, useState } from 'react'
import type { Agent, Conversation } from './api'
import { Avatar } from './Avatar'

const MIN = 2
const MAX = 6

/** Creates a group chat, or changes the name and members of one. */
export function GroupDialog({ agents, group, onSave, onClose }: {
  agents: Agent[]
  group: Conversation | null // null creates a group
  onSave: (g: { title: string; agent_ids: string[] }) => Promise<void>
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [title, setTitle] = useState(group?.title ?? '')
  const [picked, setPicked] = useState<string[]>(group?.agent_ids.filter((id) => agents.some((a) => a.id === id)) ?? []) // the lead is first
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => dialog.current?.showModal(), [])

  // Closing the dialog itself returns focus to where it was; its close event then tells the parent.
  const close = () => dialog.current?.close()
  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await onSave({ title: title.trim(), agent_ids: picked })
      close()
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <dialog ref={dialog} aria-labelledby="group-title" onClose={onClose} onClick={(e) => e.target === e.currentTarget && close()}
      className="m-auto w-full max-w-lg overflow-hidden rounded-3xl border border-line bg-raised text-fg shadow-2xl">
      <form className="flex max-h-[85vh] flex-col gap-4 px-8 py-7" onSubmit={(e) => { e.preventDefault(); void save() }}>
        <h2 id="group-title" className="text-lg font-semibold">{group ? 'Edit group chat' : 'New group chat'}</h2>
        {agents.length < MIN ? <p className="text-muted">A group chat needs at least two agents. Create another agent first.</p> : (
          <>
            <input className="field flex-none" maxLength={80} value={title} onChange={(e) => setTitle(e.target.value)} placeholder={group?.title ? 'Name' : 'Name (optional)'} aria-label="Group name" />
            <p className="text-muted">Choose {MIN} to {MAX} agents. The lead answers when you don't @mention anyone.</p>
            <ul aria-label="Agents" className="-mx-2 min-h-0 overflow-y-auto">
              {agents.map((a) => {
                const on = picked.includes(a.id)
                return (
                  <li key={a.id} className="flex items-center gap-3 rounded-xl px-2 hover:bg-line">
                    <label className="flex min-w-0 flex-1 cursor-pointer items-center gap-3 py-1.5">
                      <input type="checkbox" className="size-4 flex-none accent-current" checked={on} disabled={!on && picked.length >= MAX}
                        onChange={() => setPicked(on ? picked.filter((id) => id !== a.id) : [...picked, a.id])} />
                      <Avatar agent={a} size={36} />
                      <span className="truncate">{a.name}</span>
                    </label>
                    {on && (
                      <label className="flex flex-none cursor-pointer items-center gap-2 py-1.5 text-xs text-muted">
                        <input type="radio" name="lead" className="size-4 accent-current" aria-label={`${a.name} leads`} checked={picked[0] === a.id}
                          onChange={() => setPicked([a.id, ...picked.filter((id) => id !== a.id)])} />
                        Lead
                      </label>
                    )}
                  </li>
                )
              })}
            </ul>
          </>
        )}
        {error && <p role="alert">{error}</p>}
        <div className="flex flex-none items-center justify-end gap-2">
          {agents.length >= MIN && <span className="mr-auto text-xs text-muted">{picked.length} of {MAX} chosen</span>}
          <button type="button" className="btn" onClick={close}>Cancel</button>
          {agents.length >= MIN && (
            <button className="btn btn-primary" disabled={busy || picked.length < MIN || picked.length > MAX || (!!group?.title && !title.trim())}>{busy ? 'Saving' : group ? 'Save changes' : 'Create group'}</button>
          )}
        </div>
      </form>
    </dialog>
  )
}
