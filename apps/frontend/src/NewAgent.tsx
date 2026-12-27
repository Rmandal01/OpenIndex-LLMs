import { useEffect, useRef, useState } from 'react'
import { BLANK, newLook } from './Agents'
import { api, type Agent } from './api'
import { Avatar } from './Avatar'
import { Figure } from './Figure'

/** Some looks to choose from, unlike each other and the agents already there. */
export function newLooks(agents: Agent[], count = 6) {
  const looks: ReturnType<typeof newLook>[] = []
  while (looks.length < count) looks.push(newLook([...agents, ...looks]))
  return looks
}

/** Makes an agent from a name and a face. Everything else can wait: it is on the agent's own page. */
export function NewAgentDialog({ agents, google, onCreated, onClose }: {
  agents: Agent[]
  google: boolean // whether it may open Google's apps by itself, which is worth knowing before it exists
  onCreated: (id: string, open: boolean) => void // not `open` if the dialog was closed meanwhile
  onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [looks, setLooks] = useState(() => newLooks(agents))
  const [picked, setPicked] = useState(0)
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const draft = { ...BLANK, ...looks[picked], name: name.trim() }

  useEffect(() => dialog.current?.showModal(), [])
  const close = () => dialog.current?.close()

  const create = async () => {
    setBusy(true)
    setError(null)
    try {
      const { id } = await api.post<Agent>('/agents', draft)
      const open = !!dialog.current?.open
      close() // first, as closing gives the focus back to where it was
      onCreated(id, open)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }

  return (
    <dialog ref={dialog} aria-labelledby="new-agent-title" onClose={onClose} onClick={(e) => e.target === e.currentTarget && !name && close()}
      className="m-auto w-full max-w-sm overflow-hidden rounded-3xl border border-line bg-raised text-fg shadow-2xl">
      <form className="flex max-h-[85vh] flex-col gap-5 overflow-y-auto px-6 py-6" onSubmit={(e) => { e.preventDefault(); if (!busy) void create() }}>
        <h2 id="new-agent-title" className="text-lg font-semibold">New agent</h2>
        <div className="mx-auto size-40 flex-none"><Figure agent={draft} editing /></div>
        <input className="field" required pattern=".*\S.*" title="Give your agent a name" maxLength={80} value={name} onChange={(e) => setName(e.target.value)} placeholder="Name" aria-label="Name" />
        <fieldset>
          <legend className="sr-only">Face</legend>
          <div className="flex justify-between">
            {looks.map((look, i) => (
              <label key={i} className="relative cursor-pointer rounded-2xl border border-transparent p-1 hover:bg-line has-checked:border-fg has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-muted">
                <input type="radio" name="face" className="sr-only" aria-label={`Face ${i + 1} of ${looks.length}`} checked={i === picked} onChange={() => setPicked(i)} />
                <Avatar agent={{ ...BLANK, ...look }} size={40} />
              </label>
            ))}
          </div>
          <button type="button" className="mt-2 text-[13px] text-muted underline hover:text-fg pointer-coarse:min-h-11" onClick={() => { setLooks(newLooks(agents)); setPicked(0) }}>Show other faces</button>
        </fieldset>
        {google && <p className="text-[13px] text-muted">It can open your Google apps when a task needs them. You can change that on its page.</p>}
        {error && <p role="alert">{error}</p>}
        <div className="flex justify-end gap-2">
          <button type="button" className="btn" onClick={close}>Cancel</button>
          <button className="btn btn-primary" disabled={busy || !name.trim()}>{busy ? 'Creating' : 'Create'}</button>
        </div>
      </form>
    </dialog>
  )
}
