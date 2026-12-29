import { TriangleAlert } from 'lucide-react'
import { Fragment, type ReactNode } from 'react'
import type { RoutineAsked, ShownRoutine } from './api'
import { oftenText, reveal, scheduleText } from './format'

/** The end of "Let Ada …" */
export function asksRoutine({ before, after }: RoutineAsked): string {
  if (!before) return 'do this by itself?'
  if (!after) return 'delete this routine?'
  if (before.paused !== after.paused) return after.paused ? 'pause this routine?' : 'resume this routine?'
  return 'change this routine?'
}

/** What an agent may do in Google's apps without asking, if it works on its own. The rules are in alone.py. */
const FREE: Record<string, string> = {
  gmail: 'reads and labels your mail, and writes drafts',
  calendar: 'reads your calendars, creates events without guests, and changes those it created',
  drive: 'finds and reads your files, and creates new ones',
  docs: 'reads your documents, and changes those it created',
  sheets: 'reads your spreadsheets, and changes those it created',
  slides: 'reads your presentations, and changes those it created',
}

const nextText = (r: ShownRoutine) => r.next_run_at && new Date(r.next_run_at).toLocaleString('en-US', {
  weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', hour: '2-digit', minute: '2-digit', hourCycle: 'h23', timeZone: r.timezone,
})
const whenText = (r: ShownRoutine) => `${scheduleText(r.schedule)} (${r.timezone})`

function Apps({ of, agent }: { of: ShownRoutine; agent: string }) {
  if (!of.apps) return <>Those that are on for <bdi>{reveal(agent)}</bdi></>
  if (!of.apps.length) return <>None</>
  return of.apps.map(({ name, kind, free, always }) => {
    const does = free && kind ? FREE[kind] : undefined
    return (
      <span key={name} className="block">
        <bdi>{reveal(name)}</bdi>{does ? <>: {does}, without asking.</> : always.length ? ':' : ': asks before every step.'}
        {always.length > 0 && <> On "Always allow", so it may run without asking: <bdi>{always.map(reveal).join(', ')}</bdi>.</>}
      </span>
    )
  })
}

/** All that a yes to a routine means, from what Index checked. Name and task are the agent's words. */
export function RoutineText({ asked: { agent, before, after, outside, review, commands, awake } }: { asked: RoutineAsked }) {
  const r = (after ?? before)!
  const by = <>, written by <bdi>{reveal(agent)}</bdi></>
  const rows: [string, ReactNode, (x: ShownRoutine) => ReactNode, (x: ShownRoutine) => unknown][] = [
    ['Name', before && after?.name === before.name ? null : by, (x) => <bdi>{reveal(x.name)}</bdi>, (x) => x.name],
    ['When', null, whenText, whenText],
    ['Apps', null, (x) => <Apps of={x} agent={agent} />, (x) => JSON.stringify(x.apps && x.apps.map((a) => a.name))],
    ['Task', before && after?.task === before.task ? null : by, (x) => <bdi>{reveal(x.task)}</bdi>, (x) => x.task],
  ]
  const runs = after && !after.paused
  const mail = r.apps?.some((a) => a.kind === 'gmail')
  const often = runs && oftenText(after.schedule)
  return (
    <div className="flex flex-col gap-3">
      <dl className="flex flex-col gap-2 rounded-lg bg-raised p-3">
        {rows.map(([label, who, show, value]) => {
          const changed = before && after && value(before) !== value(after)
          return (
            <Fragment key={label}>
              <dt className="text-[13px] text-muted">{label}{changed && ' now'}{!changed && who}</dt>
              <dd className="-mt-1.5 whitespace-pre-wrap [overflow-wrap:anywhere]">{show(changed ? before : r)}</dd>
              {changed && <><dt className="text-[13px] text-muted">{label} after your yes{who}</dt><dd className="-mt-1.5 whitespace-pre-wrap [overflow-wrap:anywhere]">{show(after)}</dd></>}
            </Fragment>
          )
        })}
      </dl>
      <div className="flex flex-col gap-1">
        {outside && after && <p className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">This chat has read something from outside, such as mail or a web page. Check that this is what you want.</span></p>}
        {runs && commands && <p className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">It can run commands and change files on this computer without asking.</span></p>}
        {often && <p className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">{often}</span></p>}
        {runs && awake && <p className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">It runs so often that your Index stays awake all the time, which costs money.</span></p>}
        {runs && <p>{after.next_run_at ? `Next run: ${nextText(after)}.` : "It has run already, and won't run again."}</p>}
        {after?.paused && <p>It won't run until you resume it.</p>}
        {!after && <p>It won't run again, and its history is deleted too. Messages in the chat stay.</p>}
        {runs && mail && <p>It can't send mail from Gmail while you're away.</p>}
        {runs && review && <p>Auto review may allow steps for you.</p>}
        {runs && <p className="text-muted">Steps that need your yes wait up to 30 minutes. Then the run ends and is marked "Needs you".</p>}
      </div>
    </div>
  )
}
