import type { ReactNode } from 'react'
import type { Batch, BatchItem, ToolRun } from './api'
import { reveal } from './format'

const only = (o: unknown, keys: string[]): o is Record<string, unknown> => !!o && typeof o === 'object' && !Array.isArray(o) && Object.keys(o).every((k) => keys.includes(k))
const text = (v: unknown): v is string => typeof v === 'string'

const OUTCOMES = ['done', 'failed', 'not_done']
const isMail = (what: string) => what === 'archive' || what === 'mark_read'
const DO: Record<Batch['do'], { ask: (things: string) => string; done: string; means: string }> = {
  archive: { ask: (things) => `archive ${things}`, done: 'archived', means: 'They leave your inbox and stay in Gmail.' },
  mark_read: { ask: (things) => `mark ${things} as read`, done: 'marked as read', means: 'They no longer stand out as unread.' },
  rename: { ask: (things) => `rename ${things}`, done: 'renamed', means: 'Only their names change.' },
  move: { ask: (things) => `move ${things}`, done: 'moved', means: 'They leave the folder they are in now.' },
}

function complete(item: unknown, what: string): boolean {
  const keys = isMail(what) ? ['subject', 'from', 'date', 'count'] : what === 'rename' ? ['file', 'title'] : ['file']
  if (!only(item, ['id', 'outcome', ...keys]) || !text(item.id) || !item.id || !(item.outcome === undefined || OUTCOMES.includes(item.outcome as string))) return false
  if (!isMail(what)) return keys.every((k) => text(item[k]) && item[k])
  return text(item.subject) && text(item.from) && !!item.from && text(item.date) && !Number.isNaN(Date.parse(item.date)) && (item.count === undefined || Number.isInteger(item.count) && (item.count as number) > 1)
}

/** The steps that one answer counts for: undefined if this step stands only for itself, null if the page can't show all of them. */
export function batchOf(run: ToolRun): Batch | null | undefined {
  const b: unknown = run.batch
  if (b === undefined) return undefined
  if (!only(b, ['do', 'items', 'folder']) || !text(b.do) || !Object.hasOwn(DO, b.do) || !Array.isArray(b.items)) return null
  if (b.do === 'move' ? !text(b.folder) || !b.folder : b.folder !== undefined) return null
  if (b.items.length < 2 || !b.items.every((i) => complete(i, b.do as string))) return null
  if (b.items[0].id !== run.id || new Set(b.items.map((i) => i.id)).size !== b.items.length) return null
  return b as unknown as Batch
}

const things = ({ do: what, items }: Batch, n = items.length) => {
  const one = !isMail(what) ? 'file' : items.some((i) => i.count) ? 'conversation' : 'email'
  return `${n} ${one}${n === 1 ? '' : 's'}`
}

const Outside = ({ children }: { children: string }) => <bdi>{reveal(children).replace(/\n/g, '\\n')}</bdi>
const title = (item: BatchItem) => (item.file !== undefined ? <Outside>{item.file}</Outside> : item.subject!.trim() ? <Outside>{item.subject!}</Outside> : <span className="text-muted">No subject</span>)
const day = (date: string) => new Date(date).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })

export const batchQuestion = (batch: Batch): ReactNode => <>{DO[batch.do].ask(things(batch))}{batch.folder !== undefined && <> into the folder <span className="rounded bg-line px-1.5 font-normal"><Outside>{batch.folder}</Outside></span></>}?</>

export const batchMeans = (batch: Batch) => DO[batch.do].means

/** All that a yes counts for: nothing is cut, folded or scrolled. */
export function BatchList({ batch }: { batch: Batch }) {
  return (
    <ol className="flex flex-col divide-y divide-line rounded-lg bg-raised px-3 [overflow-wrap:anywhere]">
      {batch.items.map((item) => (
        <li key={item.id} className="py-2">
          <p>{title(item)}</p>
          {item.title !== undefined && <p><span className="text-muted">New name: </span><Outside>{item.title}</Outside></p>}
          {item.from !== undefined && <p className="text-muted">{item.count ? `${item.count} emails, the newest from ` : 'From '}<Outside>{item.from}</Outside>, {day(item.date!)}</p>}
        </li>
      ))}
    </ol>
  )
}

/** Why Index left something out after the yes, by the backend's key. Its result is written for the agent. */
const WHY: Record<string, string> = {
  new_mail: 'because a new email came in after you were asked',
  not_checked: "because Index couldn't check whether a new email had come in",
  event_changed: 'because it was changed after you were asked',
  event_not_checked: "because Index couldn't check whether it had been changed",
  moved_on: 'because who can open it or the folder may have changed after you were asked',
}

/** Whether Index left this step out after the yes, for a reason that the page has words for. */
export const leftAlone = (run: ToolRun) => run.status === 'error' && run.not_done !== undefined && Object.hasOwn(WHY, run.not_done)
/** Whether the same call was done later, after another question. */
export const doneLater = (run: ToolRun, tools: ToolRun[]) => tools.slice(tools.indexOf(run) + 1).some((r) => r.status === 'done' && r.name === run.name && JSON.stringify(r.args) === JSON.stringify(run.args))

/** What the user reads about such a step that had a question of its own. */
export function LeftAlone({ run }: { run: ToolRun }) {
  const { subject, file, title } = (run.names ?? {}) as Record<string, unknown>
  const name = [file, subject, title].find((n): n is string => typeof n === 'string' && !!n.trim())
  return <p className="my-3 text-sm [overflow-wrap:anywhere]">Nothing was done with {name ? <span className="rounded bg-line px-1.5"><Outside>{name}</Outside></span> : run.google === 'gmail' ? 'this conversation' : run.google === 'calendar' ? 'this event' : 'this file'}, {WHY[run.not_done!]}.</p>
}

/** Whether there is a result to show. If none was done, the end of the reply says so. */
export const batchEnded = ({ items }: Batch, finished: boolean) => (finished || items.every((i) => i.outcome)) && !items.every((i) => i.outcome === 'not_done')

/** How the steps ended, by Index's own record. */
export function BatchEnd({ batch, tools }: { batch: Batch; tools: ToolRun[] }) {
  const why = (id: string) => {
    const key = tools.find((run) => run.id === id)?.not_done
    return key !== undefined && Object.hasOwn(WHY, key) && <span className="text-muted">: left alone, {WHY[key]}</span>
  }
  const { items } = batch
  const by = (outcome?: string) => items.filter((i) => i.outcome === outcome)
  const done = by('done').length
  const rest: [string, BatchItem[]][] = [["Didn't work", by('failed')], ['Not done', by('not_done')], [`May have been ${DO[batch.do].done}`, by()]]
  return (
    <div className="my-3 flex flex-col gap-1 text-sm [overflow-wrap:anywhere]">
      <p className="text-muted">{done === items.length ? things(batch) : `${done} of ${things(batch)}`} {DO[batch.do].done}</p>
      {rest.filter(([, some]) => some.length).map(([name, some]) => (
        <div key={name}><p>{name}:</p><ul className="list-disc pl-5">{some.map((i) => <li key={i.id}>{title(i)}{why(i.id)}</li>)}</ul></div>
      ))}
    </div>
  )
}
