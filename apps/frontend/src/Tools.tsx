import { Ban, Check, ChevronRight, CircleAlert, CornerDownRight, LoaderCircle, Wrench } from 'lucide-react'
import { useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { api, type ToolRun } from './api'
import { ConnectCard } from './ConnectCard'
import { reveal } from './format'
import { list } from './google'
import { Markdown } from './Markdown'

const LABEL: Record<ToolRun['status'], string> = {
  waiting: 'Waiting for your approval', running: 'Running', done: 'Done', error: 'Failed', denied: 'Declined', stopped: 'Stopped',
}

const label = (run: ToolRun) => (run.skipped ? 'Not run' : run.other_way ? 'Tried another way' : LABEL[run.status])

function StatusIcon({ status }: { status: ToolRun['status'] }) {
  if (status === 'running') return <LoaderCircle size={14} className="animate-spin text-muted" />
  if (status === 'done') return <Check size={14} className="text-muted" />
  if (status === 'error') return <CircleAlert size={14} className="text-red-400 [[data-theme=light]_&]:text-red-700" />
  if (status === 'denied') return <Ban size={14} className="text-muted" />
  return <Wrench size={14} />
}

/** Letters written from right to left, which also turn around the order of what stands next to them. */
const RIGHT_TO_LEFT = /[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff\u{10800}-\u{10fff}\u{1e800}-\u{1efff}]/u

/** A tool's input. Each text stands in a box of its own, so a line break in it can't look like another field. */
function Value({ value }: { value: unknown }) {
  if (typeof value === 'string') {
    // Browsers don't show the last line break of a text, so it gets a second one.
    return value
      ? <pre className="min-w-0 whitespace-pre-wrap break-words rounded bg-raised px-1.5 [overflow-wrap:anywhere]">{reveal(value).replace(/\n$/, '\n\n')}</pre>
      : <span className="font-sans italic text-muted">empty text</span>
  }
  const json = JSON.stringify(value)
  // A short list, such as a row of a table, stays on one line if its texts need no escaping and keep their order.
  const row = Array.isArray(value) && value.every((v) => v === null || typeof v !== 'object') && !json.includes('\\') && !RIGHT_TO_LEFT.test(json)
  if (value === null || typeof value !== 'object' || row || !Object.keys(value).length) return <span className="min-w-0 [overflow-wrap:anywhere]">{reveal(json)}</span>
  return <Fields of={value} />
}

function Fields({ of }: { of: object }) {
  return (
    <dl className="flex w-full flex-col gap-1">
      {Object.entries(of).map(([name, value]) => (
        <div key={name} className="flex flex-wrap gap-x-2">
          <dt className="text-muted [overflow-wrap:anywhere]">{Array.isArray(of) ? Number(name) + 1 : reveal(name).replace(/\n/g, '\\n') || '""'}</dt>
          <dd className={`flex min-w-0 max-w-full ${value !== null && typeof value === 'object' ? 'w-full border-l border-line pl-3' : ''}`}><Value value={value} /></dd>
        </div>
      ))}
    </dl>
  )
}

/** Where a Google app's file opens. The address is ours, and only the id comes from the model. */
const PATHS: Record<string, string> = { document: 'document', spreadsheet: 'spreadsheets', presentation: 'presentation' }
const FILES: Record<string, { arg: string; kind: string }> = {
  'Google Docs': { arg: 'documentId', kind: 'document' },
  'Google Sheets': { arg: 'spreadsheetId', kind: 'spreadsheet' },
  'Google Slides': { arg: 'presentationId', kind: 'presentation' },
}

/** Where the Google file that a tool call is about opens, if there is one. */
function fileOf(run: ToolRun): { url: string; kind: string } | null {
  const edited = FILES[run.app]
  const { id, kind } = run.made ?? { id: edited && run.args[edited.arg], kind: edited?.kind }
  return typeof id === 'string' && /^[\w-]+$/.test(id) && Object.hasOwn(PATHS, kind) ? { url: `https://docs.google.com/${PATHS[kind]}/d/${id}/edit`, kind } : null
}

function FileLink({ file, className }: { file: { url: string; kind: string }; className: string }) {
  return <a className={`inline-block underline ${className}`} href={file.url} target="_blank" rel="noopener noreferrer">Open the {file.kind}</a>
}

const MAX_WHY = 200 // also for a document's title

const LINE = 'flex min-h-7 cursor-pointer rounded-lg aria-expanded:mb-2 [[open]>&]:mb-2 list-none items-center gap-2 text-left text-muted hover:text-fg pointer-coarse:min-h-11'

/** A tool call: a box with Allow and Deny while it waits for the user, otherwise a quiet line. */
export function ToolCard({ run }: { run: ToolRun }) {
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [late, setLate] = useState(false) // it was answered elsewhere, or a message closed it
  const waiting = run.status === 'waiting'
  const id = useId()
  const summary = useRef<HTMLElement>(null)
  const builtIn = run.app === 'Index'
  const alwaysAsks = !builtIn && run.can_always_allow === false
  const file = fileOf(run)
  const title = [...reveal(run.document?.title ?? '').replace(/\n/g, '\\n')]
  const why = run.status === 'error' && !run.other_way ? [...reveal(run.result)] : []
  const command = builtIn && run.tool === 'run_command' && typeof run.args.command === 'string' ? reveal(run.args.command) : null

  const decide = async (decision: 'allow' | 'always' | 'deny') => {
    setSent(true)
    summary.current?.focus() // the buttons are about to go
    setError(null)
    try {
      await api.post(`/approvals/${encodeURIComponent(run.id)}`, { decision })
    } catch (e) {
      setError((e as Error).message)
      const gone = (e as { status?: number }).status === 404
      setLate(gone)
      setSent(gone)
    }
  }

  return (
    <div className={`text-sm ${waiting ? 'my-3 rounded-2xl border border-muted bg-raised' : 'my-1'}`}>
      <details open={waiting} className="group/tool peer">
        <summary ref={summary} className={waiting ? 'flex cursor-pointer list-none items-center gap-2 px-4 py-2.5' : LINE}>
          <StatusIcon status={run.other_way ? 'stopped' : run.status} />
          <span className="min-w-0 [overflow-wrap:anywhere]"><span className="text-muted">{run.app} ·</span> {reveal(run.tool)}</span>
          <span className={run.status === 'done' ? 'sr-only' : `flex-none text-xs text-muted ${waiting ? 'ml-auto' : ''}`}>{label(run)}</span>
          <ChevronRight size={14} className="flex-none text-muted motion-safe:transition-transform group-open/tool:rotate-90" />
        </summary>
        <div className={waiting ? 'border-t border-line px-4 py-3' : 'my-1 ml-1.5 border-l border-line pl-4'}>
          <p className="mb-1 text-xs text-muted">{command === null ? 'Input' : 'Command'}</p>
          {command === null
            ? <div className={`${waiting ? 'max-h-[40vh]' : 'max-h-60'} overflow-auto rounded-lg bg-bg p-2 font-mono text-xs`}><Value value={run.args} /></div>
            : <pre className={`${waiting ? '' : 'max-h-60'} overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs`}>{command}</pre>}
          {file && <FileLink file={file} className="mt-2 text-xs" />}
          {run.result && (
            <>
              <p className="mb-1 mt-3 text-xs text-muted">Result</p>
              <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs">{reveal(run.result.replace(/\r\n/g, '\n'))}</pre>
            </>
          )}
        </div>
      </details>
      {why.length > 0 && <p className="mb-2 ml-[22px] [overflow-wrap:anywhere] peer-open:hidden">{why.slice(0, MAX_WHY).join('')}{why.length > MAX_WHY && '…'}</p>}
      {waiting && (
        <div role="group" aria-labelledby={`${id}-reason ${id}-why ${id}-covers ${id}-warning ${id}-question`} className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-3">
          {run.reason && <p id={`${id}-reason`} className="w-full min-w-0 break-words">Auto review: {reveal(run.reason)}</p>}
          {run.why && <p id={`${id}-why`} className="w-full min-w-0 break-words">{reveal(run.why)}</p>}
          {command !== null && <p id={`${id}-warning`} className="w-full">This runs with your access to the whole computer, not only the workspace folder. It can read, change or delete anything you can.</p>}
          {run.for_reply
            ? <p id={`${id}-covers`} className="w-full min-w-0 break-words">
                Allows changes to {title.length ? <bdi className="rounded bg-bg px-1.5">{title.slice(0, MAX_WHY).join('')}{title.length > MAX_WHY && '…'}</bdi> : `this ${file?.kind ?? 'file'}`} until this reply ends.{run.document?.others !== false && ' Others may be able to see it.'}
              </p>
            : alwaysAsks && !run.why && <p className="w-full text-muted">This kind of change in Google asks every time.</p>}
          <span id={`${id}-question`} className="mr-auto text-muted">{command === null ? 'Run this tool?' : 'Run this command?'}</span>
          <button className="btn !h-8 !px-3 text-xs" disabled={sent} onClick={() => decide('deny')}>Deny</button>
          {!builtIn && !alwaysAsks && <button className="btn !h-8 !px-3 text-xs" disabled={sent} title={`Run ${reveal(run.tool)} without asking from now on`} onClick={() => decide('always')}>Always allow</button>}
          <button className="btn btn-primary !h-8 !px-3 text-xs" disabled={sent} onClick={() => decide('allow')}>{run.for_reply ? 'Allow for this reply' : 'Allow once'}</button>
          {error && <p role={late ? 'status' : 'alert'} className={`w-full ${late ? 'text-muted' : 'text-red-400 [[data-theme=light]_&]:text-red-700'}`}>{error}</p>}
        </div>
      )}
    </div>
  )
}

/** A handoff that worked is one line. One that failed keeps its card, which shows why. */
const isHandoff = (run: ToolRun) => run.app === 'Index' && run.tool === 'hand_off' && (run.status === 'running' || run.status === 'done')

function Handoff({ run }: { run: ToolRun }) {
  return (
    <p className="my-3 flex gap-2 text-sm text-muted">
      <CornerDownRight size={14} className="mt-[3px] flex-none" />
      <span className="min-w-0 break-words">Handed to <span className="text-fg">{String(run.args.to)}</span>: {String(run.args.task)}</span>
    </p>
  )
}

/** Google's apps that an agent turned on for itself, without a card. */
const turnedOn = (run: ToolRun) => run.app === 'Index' && run.tool === 'connect_app' && run.status === 'done' && run.alone ? [String(run.args.app), ...(run.also ?? [])] : null

function TurnedOn({ names, here }: { names: string[]; here: boolean }) {
  return (
    <p className="my-1 flex gap-2 py-1 text-sm text-muted">
      <Check size={14} className="mt-[3px] flex-none" />
      <span className="min-w-0 break-words">{here ? 'Loaded' : 'Turned on'} {reveal(list(names))}{here && ' for this chat'}</span>
    </p>
  )
}

const MADE = ['document', 'spreadsheet', 'presentation']

/** The files a reply made or changed whose address isn't in its text, each once. */
function filesOf(text: string, tools: ToolRun[]) {
  const files = new Map<string, { url: string; kind: string; title?: string }>()
  for (const run of tools) {
    const file = run.status === 'done' && (run.made ? MADE.includes(run.made.kind) : run.document) && fileOf(run)
    if (!file || text.includes(file.url.replace(/\/edit$/, ''))) continue
    const title = [run.document?.title, run.made && run.args.title].find((t) => typeof t === 'string' && t.trim()) as string | undefined
    files.set(file.url, { ...file, title: title ?? files.get(file.url)?.title })
  }
  return [...files.values()]
}

const READ = /^(list|get|read|search|download|suggest)_/
const NEW = ['document', 'spreadsheet', 'presentation', 'folder']

/** Says that steps failed or weren't done, since the reply may not. A later step may have been about something else, so it makes none good. */
export function leftOpen(tools: ToolRun[]): string | null {
  const open = tools.filter((run) => !run.other_way && !(run.connect && run.status === 'error') && ['error', 'denied', 'stopped'].includes(run.status)) // a connect card that failed stays and says why
  if (!open.length) return null
  if (tools.every((run) => run.skipped && !run.connect)) return 'Stopped when you wrote. Nothing was done.'
  const steps = open.length === 1 ? '1 step' : `${open.length} steps`
  if (open.every((run) => run.status === 'error')) return `${steps} didn't work`
  // One that was stopped while it ran may still have had its effect
  return `${steps} ${open.length === 1 ? "wasn't" : "weren't"} ${open.some((run) => run.status === 'stopped' && !run.skipped) ? 'finished' : 'done'}`
}

/** What the agent is doing, to follow its name: "Ines is reading your mail". Never a tool's name. */
export function doing(run: ToolRun): string {
  const { app, tool } = run
  const read = READ.test(tool)
  if (app === 'Gmail') return read ? 'reading your mail' : tool === 'create_draft' ? 'writing a draft' : 'working in Gmail'
  if (app === 'Google Calendar') return read ? 'looking at your calendar' : tool === 'create_event' ? 'adding an event' : 'working in Google Calendar'
  if (app === 'Google Drive') {
    if (tool === 'create_file') return `creating a ${NEW.find((kind) => run.args.contentMimeType === `application/vnd.google-apps.${kind}`) ?? 'file'}`
    return /^(search|list)_/.test(tool) ? 'looking through your files' : read ? 'reading a file' : 'working in Google Drive'
  }
  if (Object.hasOwn(FILES, app)) return `${read ? 'reading' : 'working on'} a ${FILES[app].kind}`
  if (app !== 'Index') return `working in ${reveal(app)}`
  return { run_command: 'running a command', read_file: 'reading a file', write_file: 'writing a file', connect_app: 'opening an app', read_skill: 'reading a skill', remember: 'making a note' }[tool] ?? 'working'
}

/** What a finished reply doesn't show: every step with its tool, input and result, and the model. */
export function Behind({ id, tools, model }: { id: string; tools: ToolRun[]; model: string }) {
  return (
    <div id={id} className="mt-2 border-l border-line pl-4">
      {tools.map((run) => turnedOn(run) ? <TurnedOn key={run.id} names={turnedOn(run)!} here={!!run.app_id} />
        : isHandoff(run) ? <Handoff key={run.id} run={run} />
        : <ToolCard key={run.id} run={run} />)}
      <p className="py-1 text-xs text-muted [overflow-wrap:anywhere]">{model}</p>
    </div>
  )
}

/** A reply as a person would write it: its text, and what needs the user. The steps are in Behind. */
export function ReplyBody({ text, tools, finished = false }: { text: string; tools: ToolRun[]; finished?: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const focused = useRef(false)
  useLayoutEffect(() => { // an answered question goes away, which must not drop the focus
    if (focused.current && document.activeElement === document.body) box.current?.focus()
  })
  if (!tools.length) return <Markdown text={text} />

  const out: ReactNode[] = []
  let pos = 0
  const write = (to: number) => {
    if (text.slice(pos, to).trim()) out.push(<Markdown key={`t${pos}`} text={text.slice(pos, to)} />)
    pos = Math.max(pos, to)
  }
  for (const run of tools) {
    write(run.at)
    // Only hidden once it is answered, since it still has to tell the page about the new app.
    if (run.connect) out.push(<div key={run.id} hidden={!['waiting', 'running', 'error'].includes(run.status)}><ConnectCard run={run} /></div>)
    else if (run.status === 'waiting') out.push(<ToolCard key={run.id} run={run} />)
  }
  write(text.length)
  return (
    <div ref={box} tabIndex={-1} className="outline-none" onFocus={(e) => { focused.current = e.target !== e.currentTarget }} onBlur={(e) => { if (e.relatedTarget) focused.current = false }}>
      {out}
      {finished && filesOf(text, tools).map((file) => (
        <p key={file.url} className="mt-2 text-[15px]">
          <a className="underline [overflow-wrap:anywhere]" href={file.url} target="_blank" rel="noopener noreferrer">{file.title ? <bdi>{reveal(file.title).replace(/\n/g, ' ')}</bdi> : `Open the ${file.kind}`}</a>
        </p>
      ))}
    </div>
  )
}
