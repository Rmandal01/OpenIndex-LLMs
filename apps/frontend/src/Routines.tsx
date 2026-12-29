import { Check, CircleAlert, LoaderCircle, Plus } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { api, hosted, type Agent, type App, type Routine, type RoutineDraft, type RoutineRun, type Schedule, type Settings } from './api'
import { isGoogle } from './AppsTab'
import { Avatar } from './Avatar'
import { oftenText, scheduleText } from './format'
import { ConfirmButton } from './ui'

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']
const LOCAL_ZONE = Intl.DateTimeFormat().resolvedOptions().timeZone
const when = (iso: string, timeZone: string) =>
  new Date(iso).toLocaleString(undefined, { weekday: 'short', day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone })

/** Work that agents do on a schedule. */
export function RoutinesPage({ agents, apps, onOpen }: { agents: Agent[]; apps: App[]; onOpen: (agentId: string) => void }) {
  const [routines, setRoutines] = useState<Routine[] | null>(null)
  const [zone, setZone] = useState(LOCAL_ZONE)
  const [editing, setEditing] = useState<string | null>(null) // a routine's id, or 'new'
  const [error, setError] = useState<string | null>(null)
  const load = useCallback(() => api.get<Routine[]>('/routines').then(setRoutines), [])

  useEffect(() => {
    load().catch((e: Error) => setError(e.message))
    api.get<Settings>('/settings').then((s) => s.timezone && setZone(s.timezone), () => {})
    const timer = setInterval(() => load().catch(() => {}), 5000) // runs start and finish on their own
    return () => clearInterval(timer)
  }, [load])

  const save = async (draft: RoutineDraft, id?: string) => {
    await (id ? api.put(`/routines/${id}`, draft) : api.post('/routines', draft))
    await load()
    setEditing(null)
  }
  const act = (work: Promise<unknown>) => {
    setError(null)
    work.then(load).catch((e: Error) => setError(e.message))
  }

  return (
    <div className="flex-1 scroll-pt-14 overflow-y-auto px-6">
      <div className="mx-auto flex max-w-3xl flex-col gap-6 pb-12 pt-14">
        <div className="flex flex-wrap items-start gap-x-6 gap-y-3">
          <div className="contents sm:block sm:flex-1">
            <h1 className="flex-1 text-2xl font-semibold tracking-tight">Routines</h1>
            <p className="text-muted max-sm:order-1 max-sm:w-full sm:mt-1">Work an agent does on a schedule. Each run posts into your chat with that agent. {hosted ? 'Index wakes up for them.' : 'Routines only run while Index is running. If Index was closed at the time, a missed routine runs once when you next open it.'}</p>
            <p className="text-muted max-sm:order-1 max-sm:w-full sm:mt-1">Test runs a routine now and does the real work: anything it sends or changes is really sent or changed.</p>
          </div>
          <button className="btn btn-primary flex-none" disabled={editing === 'new' || !agents.length} onClick={() => setEditing('new')}><Plus size={16} />New routine</button>
        </div>
        {error && <p role="alert">{error}</p>}
        {editing === 'new' && (
          <RoutineForm agents={agents} apps={apps} onSave={save} onCancel={() => setEditing(null)}
            initial={{ agent_id: agents[0].id, name: '', task: '', schedule: { time: '09:00', days: [0, 1, 2, 3, 4] }, timezone: zone, apps: [] }} />
        )}
        {routines?.length === 0 && editing !== 'new' && (
          <p className="text-muted">{agents.length ? 'No routines yet. Add one here, or ask an agent to do something every day.' : 'Routines are done by agents. Create an agent first.'}</p>
        )}
        {!!routines?.length && (
          <ul className="divide-y divide-line border-y border-line">
            {routines.map((r) => {
              const agent = agents.find((a) => a.id === r.agent_id)
              return (
                <li key={r.id} className="py-4">
                  {editing === r.id ? <RoutineForm agents={agents} apps={apps} initial={r} onSave={(draft) => save(draft, r.id)} onCancel={() => setEditing(null)} /> : (
                    <>
                      <div className="flex flex-wrap items-start gap-3 lg:flex-nowrap">
                        {agent && <Avatar agent={agent} size={40} />}
                        <div className="min-w-32 flex-1">
                          <h2 className="break-words font-medium">{r.name}</h2>
                          <p className="text-muted">
                            {agent && <><button className="underline hover:text-fg" onClick={() => onOpen(agent.id)}>{agent.name}</button>{' · '}</>}
                            {scheduleText(r.schedule)}
                          </p>
                          <p className="text-muted">{r.paused ? 'Paused' : r.next_run_at ? `Next run: ${when(r.next_run_at, r.timezone)}` : 'Done'} ({r.timezone})</p>
                          {r.apps && <p className="break-words text-muted">{r.apps.length ? `Uses ${apps.filter((a) => r.apps!.includes(a.id)).map((a) => a.name).join(', ') || 'apps that are gone'}` : 'Uses no apps'}</p>}
                        </div>
                        {/* A line of its own when narrow: a button that wraps when it asks to confirm would leave the pointer. */}
                        <div className="flex w-full flex-wrap gap-2 lg:w-auto lg:flex-none">
                          {r.next_run_at && <button className="btn !h-8 !px-3 text-xs" aria-label={`${r.paused ? 'Resume' : 'Pause'} ${r.name}`}
                            onClick={() => act(api.patch(`/routines/${r.id}`, { paused: !r.paused }))}>{r.paused ? 'Resume' : 'Pause'}</button>}
                          <ConfirmButton label={`Test ${r.name}: runs it now, for real`} confirm="Run it for real?" className="btn !h-8 !px-3 text-xs"
                            onConfirm={() => act(api.post(`/routines/${r.id}/test`, {}))}>Test</ConfirmButton>
                          <button className="btn !h-8 !px-3 text-xs" aria-label={`Edit ${r.name}`} onClick={() => setEditing(r.id)}>Edit</button>
                          <ConfirmButton label={`Delete ${r.name}`} confirm="Delete?" className="btn !h-8 !px-3 text-xs"
                            onConfirm={() => act(api.delete(`/routines/${r.id}`))}>Delete</ConfirmButton>
                        </div>
                      </div>
                      <p className="mt-3 whitespace-pre-wrap break-words">{r.task}</p>
                      <History runs={r.runs} timezone={r.timezone} />
                    </>
                  )}
                </li>
              )
            })}
          </ul>
        )}
      </div>
    </div>
  )
}

const RESULT: Record<RoutineRun['status'], string> = { running: 'Running', succeeded: 'Finished', failed: 'Failed' }

const result = (run: RoutineRun) => (run.needs_you ? 'Needs you' : RESULT[run.status])

function History({ runs, timezone }: { runs: RoutineRun[]; timezone: string }) {
  if (!runs.length) return <p className="mt-3 text-xs text-muted">Hasn't run yet</p>
  return (
    <details className="mt-3 text-xs">
      <summary className="text-muted hover:text-fg">Last run: {when(runs[0].started_at, timezone)}, {runs.some((run) => run.needs_you) ? 'needs you' : result(runs[0]).toLowerCase()}</summary>
      <ul className="mt-2 flex flex-col gap-2">
        {runs.map((run) => (
          <li key={run.id} className="flex gap-2">
            {run.status === 'running' ? <LoaderCircle size={14} className="mt-0.5 flex-none motion-safe:animate-spin text-muted" />
              : run.status === 'failed' || run.needs_you ? <CircleAlert size={14} className="mt-0.5 flex-none text-red-400 [[data-theme=light]_&]:text-red-700" />
              : <Check size={14} className="mt-0.5 flex-none text-muted" />}
            <span className="min-w-0 break-words"><span className="text-muted">{when(run.started_at, timezone)}</span> {result(run)}{run.needs_you && ": it needed your OK, and you weren't there. Open the chat to be asked again"}{run.error && `: ${run.error}`}</span>
          </li>
        ))}
      </ul>
    </details>
  )
}

function RoutineForm({ agents, apps, initial, onSave, onCancel }: {
  agents: Agent[]; apps: App[]; initial: RoutineDraft; onSave: (draft: RoutineDraft) => Promise<void>; onCancel: () => void
}) {
  const [draft, setDraft] = useState<RoutineDraft>({
    agent_id: initial.agent_id, name: initial.name, task: initial.task, schedule: initial.schedule, timezone: initial.timezone, apps: initial.apps,
  })
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const change = (patch: Partial<RoutineDraft>) => setDraft((d) => ({ ...d, ...patch }))
  const s: Schedule = draft.schedule
  const agent = agents.find((a) => a.id === draft.agent_id)
  const usable = apps.filter((a) => agent?.apps.includes(a.id) || (isGoogle(a) && !agent?.apps_off.includes(a.id)) || (draft.agent_id === initial.agent_id && initial.apps?.includes(a.id)))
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
      <div className="grid gap-3 sm:grid-cols-2">
        <input autoFocus required pattern=".*\S.*" title="Enter a name" maxLength={80} className="field" placeholder="Name" aria-label="Name" value={draft.name} onChange={(e) => change({ name: e.target.value })} />
        <select className="field" aria-label="Agent" value={draft.agent_id} onChange={(e) => change({ agent_id: e.target.value, ...(draft.apps && { apps: [] }) })}>
          {agents.map((a) => <option key={a.id} className="bg-raised" value={a.id}>{a.name}</option>)}
        </select>
      </div>
      <textarea required rows={3} maxLength={10000} className="field field-sizing-content max-h-80 min-h-24 resize-none" placeholder="What the agent should do each time" aria-label="Task"
        value={draft.task} onChange={(e) => change({ task: e.target.value })} />
      <div className="flex flex-wrap items-center gap-3">
        <select className="field !w-auto max-w-full" aria-label="How often" value={'every_minutes' in s ? 'interval' : 'date' in s ? 'once' : 'month_day' in s ? 'month' : 'time'}
          onChange={(e) => {
            const time = 'time' in s ? s.time : '09:00'
            change({ schedule: { time: { time, days: [0, 1, 2, 3, 4] }, month: { time, month_day: 1 }, once: { time, date: new Date(Date.now() + 86_400_000).toLocaleDateString('sv') }, interval: { every_minutes: 60 } }[e.target.value as 'time'] })
          }}>
          <option className="bg-raised" value="time">On days of the week</option>
          <option className="bg-raised" value="month">Every month</option>
          <option className="bg-raised" value="once">Once</option>
          <option className="bg-raised" value="interval">Every few minutes</option>
        </select>
        {'date' in s && <input required type="date" className="field !w-auto" aria-label="Date" value={s.date} onChange={(e) => change({ schedule: { ...s, date: e.target.value } })} />}
        {'month_day' in s && (
          <select className="field !w-auto" aria-label="Day of the month" value={s.month_day} onChange={(e) => change({ schedule: { ...s, month_day: Number(e.target.value) } })}>
            {Array.from({ length: 31 }, (_, i) => <option key={i} className="bg-raised" value={i + 1}>{`Day ${i + 1}${i > 27 ? ', or the last' : ''}`}</option>)}
            <option className="bg-raised" value={-1}>Last day</option>
          </select>
        )}
        {'time' in s
          ? <input required type="time" className="field !w-auto" aria-label="Time" value={s.time} onChange={(e) => change({ schedule: { ...s, time: e.target.value } })} />
          : (
            <label className="flex items-center gap-2">
              Every
              <input required type="number" min={5} max={525600} step={1} className="field !w-24" value={s.every_minutes || ''} onChange={(e) => change({ schedule: { every_minutes: e.target.valueAsNumber || 0 } })} />
              minutes
            </label>
          )}
        <select className="field !w-auto max-w-full" aria-label="Timezone" value={draft.timezone} onChange={(e) => change({ timezone: e.target.value })}>
          {[...new Set([draft.timezone, ...Intl.supportedValuesOf('timeZone')])].map((z) => <option key={z} className="bg-raised">{z}</option>)}
        </select>
      </div>
      {oftenText(s) && <p className="text-muted">{oftenText(s)}</p>}
      {'days' in s && (
        <fieldset className="flex flex-wrap gap-1.5">
          <legend className="sr-only">Days</legend>
          {DAYS.map((name, day) => (
            <label key={name} className="relative cursor-pointer rounded-full border border-line px-3 py-1 hover:bg-line has-checked:border-fg has-checked:bg-fg has-checked:text-bg has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-muted">
              <input type="checkbox" className="sr-only" checked={s.days.includes(day)}
                onChange={(e) => change({ schedule: { ...s, days: e.target.checked ? [...s.days, day].sort() : s.days.filter((d) => d !== day) } })} />
              {name}
            </label>
          ))}
        </fieldset>
      )}
      {draft.apps ? usable.length > 0 && (
        <fieldset className="flex flex-wrap items-center gap-1.5">
          <legend className="mb-1.5 text-muted">Apps it may use, and no others</legend>
          {usable.map((a) => (
            <label key={a.id} className="relative max-w-full cursor-pointer truncate rounded-full border border-line px-3 py-1 hover:bg-line has-checked:border-fg has-checked:bg-fg has-checked:text-bg has-focus-visible:outline-2 has-focus-visible:outline-offset-2 has-focus-visible:outline-muted">
              <input type="checkbox" className="sr-only" checked={draft.apps!.includes(a.id)}
                onChange={(e) => change({ apps: e.target.checked ? [...draft.apps!, a.id] : draft.apps!.filter((id) => id !== a.id) })} />
              {a.name}
            </label>
          ))}
        </fieldset>
      ) : (
        <p className="flex flex-wrap items-center gap-2 text-muted">It uses the apps that are on for {agent?.name}. <button type="button" className="btn !h-8 !px-3 text-xs" onClick={() => change({ apps: [] })}>Choose apps</button></p>
      )}
      {error && <p role="alert">{error}</p>}
      <div className="flex justify-end gap-2">
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button className="btn btn-primary" disabled={busy || ('days' in s && !s.days.length)}>{busy ? 'Saving' : 'Save routine'}</button>
      </div>
    </form>
  )
}
