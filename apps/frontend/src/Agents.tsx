import { useState, type ReactNode } from 'react'
import { BODY_NAMES, FEELING_NAMES, HEAD_NAMES } from 'visi-react'
import { api, type Agent, type AgentDraft, type App, type Provider } from './api'
import { isGoogle } from './AppsTab'
import { Figure, INDEX } from './Figure'
import { ModelPicker, type ModelLists } from './ModelPicker'
import { ConfirmButton } from './ui'

export const BLANK: AgentDraft = { name: '', instructions: '', head: 'capsule', body: 'slight', hue: 0, mood: 'neutral', pinned: false, group_name: '', apps: [], apps_off: [], provider_id: null, model: '', label: '' }
const HUES = [0, 45, 90, 135, 180, 225, 270, 315]
const pick = <T,>(from: readonly T[]) => from[Math.floor(Math.random() * from.length)]

/** A starting look for a new agent, as unlike the ones already there as possible. */
export function newLook(agents: Pick<AgentDraft, 'head' | 'hue'>[]): Pick<AgentDraft, 'head' | 'body' | 'hue'> {
  const taken = [...agents, INDEX]
  const looks = HEAD_NAMES.flatMap((head) => HUES.map((hue) => {
    const near = taken.reduce((n, a) => n + (a.head === head && a.hue === hue ? 1000 : a.head === head || a.hue === hue ? 1 : 0), 0)
    return { head, hue, near }
  }))
  const least = Math.min(...looks.map((l) => l.near))
  const { head, hue } = pick(looks.filter((l) => l.near === least))
  return { head, hue, body: pick(BODY_NAMES) }
}

const FIELDS = Object.keys(BLANK) as (keyof AgentDraft)[]

function Choice<T extends string | number>({ label, options, value, onChange, render }: {
  label: string; options: readonly T[]; value: T; onChange: (v: T) => void; render?: (v: T) => ReactNode
}) {
  return (
    <fieldset>
      <legend className="mb-2 text-muted">{label}</legend>
      <div className="flex flex-wrap gap-1.5">
        {options.map((o) => (
          <label key={o} className="relative cursor-pointer rounded-full border border-line px-3 py-1 capitalize hover:bg-line has-checked:border-fg has-checked:bg-fg has-checked:text-bg has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-muted">
            <input type="radio" name={label} className="sr-only" checked={value === o} onChange={() => onChange(o)} />
            {render ? render(o) : o}
          </label>
        ))}
      </div>
    </fieldset>
  )
}

type Use = 'On' | 'When needed' | 'Off'

/** Which apps the agent may use. "When needed" exists only for Google's apps, and only while agents work on their own. */
export function AppChoices({ apps, on, off, actAlone, onChange }: {
  apps: App[]; on: string[]; off: string[]; actAlone: boolean; onChange: (patch: Pick<AgentDraft, 'apps' | 'apps_off'>) => void
}) {
  const set = (id: string, use: Use) => {
    const without = (ids: string[]) => ids.filter((x) => x !== id)
    onChange({ apps: use === 'On' ? [...without(on), id] : without(on), apps_off: use === 'Off' ? [...without(off), id] : without(off) })
  }
  return (
    <div className="divide-y divide-line rounded-2xl border border-line">
      {apps.map((a) => {
        const three = actAlone && isGoogle(a)
        const use: Use = on.includes(a.id) ? 'On' : three && !off.includes(a.id) ? 'When needed' : 'Off'
        return (
          <div key={a.id} role="radiogroup" aria-label={a.name} className="flex flex-wrap items-center justify-between gap-x-2 gap-y-1 py-2 pl-4 pr-2 max-sm:pl-3 max-sm:pr-1">
            <span className="min-w-0 [overflow-wrap:anywhere]">{a.name}</span>
            <span className="ml-auto flex flex-none">
              {(three ? ['On', 'When needed', 'Off'] as const : ['On', 'Off'] as const).map((u) => (
                <label key={u} className={`relative cursor-pointer rounded-full px-3 py-1 text-muted hover:text-fg ${u === 'Off' ? 'has-checked:bg-line has-checked:text-fg has-checked:inset-ring has-checked:inset-ring-edge' : 'has-checked:bg-fg has-checked:text-bg'} has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-muted`}>
                  <input type="radio" name={`app-${a.id}`} className="sr-only" checked={use === u} onChange={() => set(a.id, u)} />
                  {u}
                </label>
              ))}
            </span>
          </div>
        )
      })}
    </div>
  )
}

export function AgentsPage({ agents, apps, providers, models, id, guest, actAlone, onChat, onChange, onConnect, onConnectApps }: {
  agents: Agent[]; apps: App[]; providers: Provider[]; models: ModelLists; id: string | null; guest: boolean; actAlone: boolean; onChat: (id: string) => void; onChange: (openId: string | null) => Promise<void>
  onConnect: () => void; onConnectApps: () => void
}) {
  const saved = agents.find((a) => a.id === id)
  // Only what you changed: the agent itself can change meanwhile, for example when you pin it in the sidebar.
  const [edits, setEdits] = useState<Partial<AgentDraft>>({})
  const [look] = useState(() => newLook(agents))
  const start = saved ?? { ...BLANK, ...look }
  const draft: AgentDraft = { ...start, ...edits }
  const [error, setError] = useState<string | null>(null)
  const change = (patch: Partial<AgentDraft>) => setEdits((e) => ({ ...e, ...patch }))
  const changed = FIELDS.some((f) => String(draft[f]) !== String(start[f]))

  const act = async (work: () => Promise<string | null>) => {
    setError(null)
    try {
      await onChange(await work())
      setEdits({})
    } catch (e) {
      setError((e as Error).message)
    }
  }
  const save = () => act(async () => (await (saved ? api.put<Agent>(`/agents/${saved.id}`, draft) : api.post<Agent>('/agents', draft))).id)

  return (
    <div className="flex-1 scroll-pt-14 overflow-y-auto px-6">
      <div className="mx-auto flex max-w-5xl flex-col gap-8 pb-12 pt-14">
        <form className="grid items-start gap-10 lg:grid-cols-2" onSubmit={(e) => { e.preventDefault(); void save() }}>
          <div className="mx-auto aspect-square w-full max-w-md lg:sticky lg:top-14"><Figure agent={draft} editing /></div>
          <div className="flex min-w-0 flex-col gap-6">
            <input required pattern=".*\S.*" title="Give your agent a name" maxLength={80} value={draft.name} onChange={(e) => change({ name: e.target.value })} placeholder="Name your agent" aria-label="Name"
              className="w-full border-b border-line bg-transparent pb-3 text-2xl font-semibold tracking-tight placeholder:text-muted focus:border-muted" />
            <label>
              <span className="mb-2 block text-muted">Label</span>
              <input maxLength={80} value={draft.label} onChange={(e) => change({ label: e.target.value })} placeholder="A few words under its name, such as its job" className="field" />
            </label>
            <label>
              <span className="mb-2 block text-muted">Instructions</span>
              <textarea rows={5} maxLength={50000} value={draft.instructions} onChange={(e) => change({ instructions: e.target.value })}
                placeholder="What it knows, how it should answer, what it should avoid" className="field field-sizing-content max-h-80 min-h-32 resize-none" />
            </label>
            <Choice label="Head" options={HEAD_NAMES} value={draft.head} onChange={(head) => change({ head })} />
            <Choice label="Body" options={BODY_NAMES} value={draft.body} onChange={(body) => change({ body })} />
            <Choice label="Resting mood" options={FEELING_NAMES} value={draft.mood} onChange={(mood) => change({ mood })} />
            <Choice label="Colour shift" options={HUES} value={draft.hue} onChange={(hue) => change({ hue })} render={(h) => `${h}°`} />
            <div className="flex flex-wrap items-end gap-6">
              <label className="min-w-48 flex-1">
                <span className="mb-2 block text-muted">Group</span>
                <input list="agent-groups" maxLength={40} value={draft.group_name} onChange={(e) => change({ group_name: e.target.value })}
                  placeholder="None" className="field" />
                <datalist id="agent-groups">
                  {[...new Set(agents.map((a) => a.group_name).filter(Boolean))].map((g) => <option key={g} value={g} />)}
                </datalist>
              </label>
              <label className="flex h-[38px] items-center gap-2">
                <input type="checkbox" checked={draft.pinned} onChange={(e) => change({ pinned: e.target.checked })} className="size-4 accent-current" />
                Pin to the top of the sidebar
              </label>
            </div>
            {!guest && <div role="group" aria-labelledby="group-model" className="flex flex-wrap items-center gap-2">
              <span className="mr-auto min-w-48 flex-1">
                <span id="group-model" className="block text-muted">Model for group chats and background work</span>
                <span className="block text-xs text-muted">Background work is routines and messages from other agents.</span>
                {draft.provider_id
                  ? <button type="button" className="text-xs underline hover:text-fg" onClick={() => change({ provider_id: null, model: '' })}>Use the model picked in the chat</button>
                  : <span className="text-xs text-muted">Uses the model picked in the chat, or the last one you picked for background work</span>}
              </span>
              <div className="ml-auto min-w-0">{/* on the right in a line of its own too, or its list would be cut off on the left */}
                <ModelPicker providers={providers} models={models} onConnect={onConnect}
                  value={draft.provider_id ? {
                    provider_id: draft.provider_id, id: draft.model,
                    name: models[draft.provider_id]?.models.find((m) => m.id === draft.model)?.name ?? draft.model,
                  } : null}
                  onChange={(m) => change({ provider_id: m.provider_id, model: m.id })} />
              </div>
            </div>}
            {!guest && <fieldset>
              <legend className="mb-2 text-muted">Apps it can use</legend>
              {apps.length === 0
                ? <p className="text-muted">No apps connected. <button type="button" className="underline hover:text-fg" onClick={onConnectApps}>Connect an app</button> to let agents read and act in other tools.</p>
                : (
                  <div className="flex flex-col gap-2">
                    <AppChoices apps={apps} on={draft.apps} off={draft.apps_off} actAlone={actAlone} onChange={change} />
                    {actAlone && apps.some(isGoogle) && <p className="text-xs text-muted">"On" lets it use the app in every chat and routine. "When needed" lets it open the app by itself when a task needs it. Gmail and Google Calendar are stricter: it opens them by itself only for a task you started, and only if the chat hasn't read a web page, a file, mail or anything else from an app before. Otherwise it asks you, as it does for apps that are off. An agent that has saved memories may ask more often.</p>}
                    <p className="text-xs text-muted">It asks before each tool call unless you chose "Always allow" for that tool or Auto review lets it through. {actAlone ? 'In Google apps it also does some things on its own, as Settings explains.' : 'Changes in Google apps always ask.'}</p>
                  </div>
                )}
            </fieldset>}
            {error && <p role="alert">{error}</p>}
            <div className="flex items-center gap-2">
              <button className={`btn ${!saved || changed ? 'btn-primary' : ''}`} disabled={!!saved && !changed}>{saved ? 'Save changes' : 'Create agent'}</button>
              {saved && <button type="button" className={`btn min-w-0 ${changed ? '' : 'btn-primary'}`} onClick={() => onChat(saved.id)}><span className="truncate">Chat with {saved.name}</span></button>}
              {saved && (
                <span className="ml-auto flex-none">{/* so it stays under the pointer when it asks */}
                  <ConfirmButton label="Delete agent" confirm="Delete? Its chats are kept" className="btn"
                    onConfirm={() => act(async () => { await api.delete(`/agents/${saved.id}`); return null })}>Delete</ConfirmButton>
                </span>
              )}
            </div>
          </div>
        </form>
      </div>
    </div>
  )
}
