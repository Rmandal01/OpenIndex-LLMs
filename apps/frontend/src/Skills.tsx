import { Plus } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { api, type Skill, type SkillDraft } from './api'
import { ConfirmButton } from './ui'

const BLANK: SkillDraft = { name: '', description: '', instructions: '' }

/** Reusable instructions that every agent can look up. */
export function SkillsPage() {
  const [skills, setSkills] = useState<Skill[] | null>(null)
  const [editing, setEditing] = useState<string | null>(null) // a skill's id, or 'new'
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(() => api.get<Skill[]>('/skills').then(setSkills), [])
  useEffect(() => { load().catch((e: Error) => setError(e.message)) }, [load])

  const save = async (draft: SkillDraft, id?: string) => {
    await (id ? api.put(`/skills/${id}`, draft) : api.post('/skills', draft))
    await load()
    setEditing(null)
  }
  const remove = (id: string) => {
    setError(null)
    api.delete(`/skills/${id}`).then(load).catch((e: Error) => setError(e.message))
  }

  return (
    <div className="flex-1 scroll-pt-14 overflow-y-auto px-6">
      <div className="mx-auto flex max-w-3xl flex-col gap-6 pb-12 pt-14">
        <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
          <div className="contents sm:block sm:flex-1">
            <h1 className="flex-1 text-2xl font-semibold tracking-tight">Skills</h1>
            <p className="text-muted max-sm:order-1 max-sm:w-full sm:mt-1">Instructions for a kind of work, shared by all agents. An agent sees each skill's name and description, and reads the rest when it needs it. Type @ in a message to point an agent to one.</p>
          </div>
          <button className="btn btn-primary flex-none" disabled={editing === 'new'} onClick={() => setEditing('new')}><Plus size={16} />New skill</button>
        </div>
        {error && <p role="alert">{error}</p>}
        {editing === 'new' && <SkillForm initial={BLANK} onSave={save} onCancel={() => setEditing(null)} />}
        {skills?.length === 0 && editing !== 'new' && <p className="text-muted">No skills yet. Write one here, or ask an agent to save how it did something as a skill.</p>}
        {!!skills?.length && (
          <ul className="divide-y divide-line border-y border-line">
            {skills.map((s) => (
              <li key={s.id} className="py-4">
                {editing === s.id ? <SkillForm initial={s} onSave={(draft) => save(draft, s.id)} onCancel={() => setEditing(null)} /> : (
                  <div className="flex flex-wrap items-start gap-3 sm:flex-nowrap">
                    <div className="min-w-32 flex-1">
                      <h2 className="break-words font-medium">{s.name}</h2>
                      <p className="break-words text-muted">{s.description}</p>
                    </div>
                    <div className="flex w-full gap-3 sm:w-auto sm:flex-none">
                      <button className="btn !h-8 !px-3 text-xs" aria-label={`Edit ${s.name}`} onClick={() => setEditing(s.id)}>Edit</button>
                      <ConfirmButton label={`Delete ${s.name}`} confirm="Delete?" className="btn !h-8 !px-3 text-xs" onConfirm={() => remove(s.id)}>Delete</ConfirmButton>
                    </div>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </div>
  )
}

function SkillForm({ initial, onSave, onCancel }: { initial: SkillDraft; onSave: (draft: SkillDraft) => Promise<void>; onCancel: () => void }) {
  const [draft, setDraft] = useState<SkillDraft>({ name: initial.name, description: initial.description, instructions: initial.instructions })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const change = (patch: Partial<SkillDraft>) => setDraft((d) => ({ ...d, ...patch }))
  const save = async () => {
    setBusy(true)
    setError(null)
    try {
      await onSave(draft)
    } catch (e) {
      setError((e as Error).message)
      setBusy(false)
    }
  }
  return (
    <form className="flex flex-col gap-3 rounded-2xl border border-line bg-raised p-5" onSubmit={(e) => { e.preventDefault(); void save() }}>
      <input autoFocus required pattern=".*\S.*" title="Enter a name" maxLength={80} className="field" placeholder="Name" aria-label="Name" value={draft.name} onChange={(e) => change({ name: e.target.value })} />
      <input required pattern=".*\S.*" title="Say when to use it" maxLength={500} className="field" placeholder="When to use it, in a sentence" aria-label="Description" value={draft.description} onChange={(e) => change({ description: e.target.value })} />
      <textarea required rows={6} maxLength={50000} className="field field-sizing-content max-h-[50vh] min-h-32 resize-none" placeholder="Step by step, what to do" aria-label="Instructions"
        value={draft.instructions} onChange={(e) => change({ instructions: e.target.value })} />
      {error && <p role="alert">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button className="btn btn-primary" disabled={busy}>{busy ? 'Saving' : 'Save skill'}</button>
      </div>
    </form>
  )
}
