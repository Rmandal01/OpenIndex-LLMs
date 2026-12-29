import { Ban, Check, ChevronRight, CircleAlert, CornerDownRight, LoaderCircle, TriangleAlert, Wrench } from 'lucide-react'
import { Fragment, useContext, useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from 'react'
import { api, hosted, type App, type Message, type ToolRun } from './api'
import { ConnectCard, Connecting } from './ConnectCard'
import { reveal } from './format'
import { list } from './google'
import { Link } from './Link'
import { BatchEnd, batchEnded, BatchList, batchMeans, batchOf, batchQuestion, doneLater, LeftAlone, leftAlone } from './Batch'
import { addresses, Email, hasEnded, isMail, mailOf, MaybeSent, Sent } from './Mail'
import { Markdown } from './Markdown'
import { NeedsOk, tooSoon } from './NeedsOk'
import { asksRoutine, RoutineText } from './RoutineQuestion'
import { isShared, Remembered } from './Remembered'

const LABEL: Record<ToolRun['status'], string> = {
  waiting: 'Waiting for your approval', running: 'Running', done: 'Done', error: 'Failed', denied: 'Declined', stopped: 'Stopped',
}

const label = (run: ToolRun) => (run.skipped ? 'Not run' : run.other_way ? 'Tried another way' : LABEL[run.status])

function StatusIcon({ status }: { status: ToolRun['status'] }) {
  if (status === 'running') return <LoaderCircle size={14} className="motion-safe:animate-spin text-muted" />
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

const MAX_WHY = 200

const LINE = 'flex min-h-7 cursor-pointer rounded-lg aria-expanded:mb-2 [[open]>&]:mb-2 list-none items-center gap-2 text-left text-muted hover:text-fg pointer-coarse:min-h-11'

const MAX_NAME = 80

/** A name from outside in Index's sentence. Its background sets it apart, and nothing in it can look like Index's words. */
function Name({ children }: { children: string }) {
  const text = [...reveal(children).replace(/\n/g, '\\n')]
  return <bdi className="rounded bg-line px-1.5 font-normal [overflow-wrap:anywhere]">{text.slice(0, MAX_NAME).join('')}{text.length > MAX_NAME && '…'}</bdi>
}

const EFFECTS: Record<string, string> = {
  folder: '', // in the question
  shared: 'Others may have access to it too.',
  others_can_see: 'Others may be able to see this.',
  access_may_change: 'This can change who is able to open it.',
  guests_see_it: 'Guests see everything shown here.',
  guests_see_each_other: "They also see each other's addresses.",
  sends_mail: 'Google sends them an email.',
  meet_link: 'It adds a link for a video call.',
  replaces: 'This replaces what is there now. Index keeps no copy of it.',
  calendar_may_be_shared: 'Anyone you share your calendar with may see it.',
}

/** What the general question warns about. The backend decides which, see warn.py. */
const WARNINGS: Record<string, string> = {
  sends: "This sends an email right away. It can't be taken back.",
  for_good: "This can't be undone.",
  replaces: 'This replaces what is there now. Index keeps no copy of it.',
  access: 'This gives other people access.',
  may_mail: 'Google may send them an email.',
  link: 'Anyone with the link will be able to open it.',
  link_change: 'Anyone with the link will be able to open and change it.',
  guests: 'The guests will see this event.',
  answer: 'The organizer will see your answer.',
  new_file: 'This makes a new file.',
  no_file_name: "This question can't show the file's name, only its ID.",
  no_mail_name: "This question can't show which email it is, only its ID.",
  all_know: 'Every agent will know this.',
  all_follow: 'Every agent will follow this.',
}
/** What the app says about its tool, with its name before it. A claim, so it never looks like Index's own word. */
const CLAIMS: Record<string, string> = { says_deletes: 'says this can delete or overwrite something.', says_reads: 'says this only reads.' }
const UNKNOWN = "Index can't say whether you can undo this, or who will see it."

/** A date or time as the call gives it, never converted: "Thu, Jan 14, 2027, 12:00". On the same day as `from`, only the time. */
function when(at: string, from?: string): string {
  const [day, time] = at.split('T')
  const clock = time?.replace(/^(\d\d:\d\d):00(?!\d|\.)/, '$1')
  if (clock && day === from?.split('T')[0]) return clock
  const date = new Date(`${day}T00:00:00Z`)
  if (Number.isNaN(date.getTime())) return at
  const words = date.toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })
  return clock ? `${words}, ${clock}` : words
}

/** The names that each question says. With any other, it would no longer say everything. */
const SAYS: Record<string, string[]> = {
  trash_file: ['file'], rename_file: ['file', 'title'], move_file: ['file', 'folder'], rename_and_move_file: ['file', 'title', 'folder'], change_document: ['file'],
  trash_message: ['subject', 'from'], archive_message: ['subject', 'from'], mark_read_message: ['subject', 'from'],
  trash_thread: ['subject', 'from', 'count'], archive_thread: ['subject', 'from', 'count'], mark_read_thread: ['subject', 'from', 'count'],
  invite: ['title', 'start', 'end', 'all_day', 'guests', 'text', 'timezone'], change_event: ['title', 'start', 'end', 'zone', 'guests', 'added', 'new', 'new_zone'],
}

/** A box that scrolls if what's in it is long, and says so. */
function Tall({ className = '', children }: { className?: string; children: ReactNode }) {
  const box = useRef<HTMLDivElement>(null)
  const [cut, setCut] = useState(false)
  useEffect(() => {
    const el = box.current!
    const look = new ResizeObserver(() => setCut(el.scrollHeight > el.clientHeight + 1))
    look.observe(el)
    return () => look.disconnect()
  }, [])
  return (
    <div>
      {cut && <p className="mb-1 text-xs text-muted">Scroll to see all of it.</p>}
      <div ref={box} className={`max-h-[40vh] overflow-auto ${className}`} tabIndex={0}>{children}</div>
    </div>
  )
}

const emails = (list: unknown): list is string[] => Array.isArray(list) && list.every((g) => typeof g === 'string')

function Rows({ rows }: { rows: Record<string, string> }) {
  return (
    <Tall>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1">
        {Object.entries(rows).filter(([, v]) => v).map(([k, v]) => <Fragment key={k}><dt className="text-muted">{k}</dt><dd className="whitespace-pre-wrap [overflow-wrap:anywhere]"><bdi>{reveal(v)}</bdi></dd></Fragment>)}
      </dl>
    </Tall>
  )
}

/** Index's question for a call that it covers completely, or null. Then the general question shows the whole input. */
function covered(run: ToolRun): { question: ReactNode; full: string[]; more?: ReactNode } | null {
  const { ask = '', names: n, effects } = run
  if (!run.google || !Object.hasOwn(SAYS, ask) || !n || typeof n !== 'object' || !Array.isArray(effects)) return null
  if (!Object.keys(n).every((k) => SAYS[ask].includes(k)) || !effects.every((e) => Object.hasOwn(EFFECTS, e))) return null
  const text = (...keys: string[]) => keys.every((k) => typeof n[k] === 'string')
  const folder = effects.includes('folder')
  const { file, title, subject, from } = n as Record<string, string>
  const it = <>{folder && 'the folder '}<Name>{file}</Name>{folder && ask !== 'rename_file' && ' with everything in it'}</>
  if (ask === 'trash_file' && text('file')) return { question: <>move {it} to the trash in Google Drive?</>, full: [file] }
  if (ask === 'rename_file' && text('file', 'title')) return { question: <>rename {it} to <Name>{title}</Name>?</>, full: [file, title] }
  if (ask === 'move_file' && text('file', 'folder')) return { question: <>move {it} into the folder <Name>{n.folder as string}</Name>?</>, full: [file, n.folder as string] }
  if (ask === 'rename_and_move_file' && text('file', 'title', 'folder')) {
    return { question: <>rename {it} to <Name>{title}</Name> and move it into the folder <Name>{n.folder as string}</Name>?</>, full: [file, title, n.folder as string] }
  }
  if (ask === 'change_document' && text('file')) return { question: <>change {it}?</>, full: [file] }
  const [, does, what] = /^(trash|archive|mark_read)_(message|thread)$/.exec(ask) ?? []
  if (does && text('subject', 'from') && (what === 'message' || typeof n.count === 'number')) {
    const named = subject ? <Name>{subject}</Name> : 'without a subject'
    const mail = what === 'message' ? <>the email {named} from <Name>{from}</Name></> : <>the conversation {named}, begun by <Name>{from}</Name>,</>
    const many = what === 'thread' && (n.count === 1 ? " It's one email." : ` That's ${n.count} emails.`)
    return {
      question: <>{does === 'trash' ? <>move {mail} to the trash in Gmail?</> : does === 'archive' ? <>archive {mail} in Gmail?</> : <>mark {mail} as read in Gmail?</>}{many}</>, full: [subject, from],
      more: does === 'archive' ? <p>It leaves your inbox and stays in Gmail.</p> : undefined,
    }
  }
  if (ask === 'invite' && text('title', 'start', 'end') && emails(n.guests)) {
    const { guests, start, end } = n as { guests: string[]; start: string; end: string }
    const { description = '', location = '', ...unknown } = (n.text ?? {}) as Record<string, string>
    if (Object.keys(unknown).length || ![description, location, n.timezone ?? ''].every((t) => typeof t === 'string')) return null
    const rows = { When: `${when(start)}${start === end ? '' : ` to ${when(end, start)}`}${n.timezone ? ` (${n.timezone})` : ''}`, [guests.length === 1 ? 'Guest' : 'Guests']: guests.join('\n'), Where: location, Text: description }
    return {
      question: <>invite {guests.length === 1 ? 'one guest' : `${guests.length} guests`} to {title ? <Name>{title}</Name> : 'an event without a title'}?</>, full: [title],
      more: <Rows rows={rows} />,
    }
  }
  if (ask === 'change_event' && text('title', 'start', 'end') && emails(n.guests) && emails(n.added) && n.new && typeof n.new === 'object') {
    const { title: name, start, end, timezone = '', text: texts, ...unknown } = n.new as Record<string, unknown>
    const { description, location, ...others } = (texts ?? {}) as Record<string, unknown>
    if (Object.keys({ ...unknown, ...others }).length || ![name, start, end, timezone, description, location, n.zone, n.new_zone].every((t) => t === undefined || typeof t === 'string')) return null
    const [from, to] = [start, end] as (string | undefined)[]
    const now = n as { start: string; end: string; zone?: string; new_zone?: string } // the zones only if it isn't all in the user's own
    const zone = now.new_zone === undefined ? '' : ` (${now.new_zone || "your calendar's time zone"})`
    const emptied = (t: unknown) => (t === '' ? 'Nothing any more' : (t as string) ?? '')
    const rows = { // what is new comes before the guests, who can be many
      Now: `${when(now.start)}${now.start === now.end ? '' : ` to ${when(now.end, now.start)}`}${now.zone ? ` (${now.zone})` : ''}`,
      'New title': (name as string) ?? '', [from ? 'New time' : 'New end']: from ? `${when(from)}${to && to !== from ? ` to ${when(to, from)}` : ''}${zone}` : to ? `${when(to)}${zone}` : '',
      'New time zone': from || to ? '' : (timezone as string), [n.added.length === 1 ? 'New guest' : 'New guests']: n.added.join('\n'), 'New place': emptied(location), 'New text': emptied(description),
      [n.guests.length === 1 ? 'Guest now' : 'Guests now']: n.guests.join('\n'),
    }
    return { question: <>change {title ? <>the event <Name>{title}</Name></> : 'an event without a title'}?</>, full: [title], more: <Rows rows={rows} /> }
  }
  return null
}

/** A step that waits for the user, asked in the conversation. The icon and the buttons are what no reply can make; the line at its side is decoration. */
export function Question({ run, agent = 'this agent' }: { run: ToolRun; agent?: string }) {
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [late, setLate] = useState(false) // it was answered elsewhere, or a message closed it
  const id = useId()
  const builtIn = run.app === 'Index'
  const command = builtIn && run.tool === 'run_command' && typeof run.args.command === 'string' ? reveal(run.args.command) : null
  const file = fileOf(run)
  const batch = batchOf(run) // null: it can't be shown, so there is no yes to it
  const own = command === null && batch === undefined ? covered(run) : null
  const mail = isMail(run) ? mailOf(run) : undefined // null: it can't be shown, so it can't be sent either
  const whole = mail ? 'mail' : batch ? 'batch' : run.routine ? 'routine' : null // what this card shows all of. Index takes no yes to it from a page that doesn't say so, as an older one can't
  const long = own?.full.filter((name) => [...reveal(name)].length > MAX_NAME) ?? []
  const effects = own ? run.effects!.map((e) => EFFECTS[e]).filter(Boolean) : []
  const warn = own || run.for_reply || run.routine || command !== null || mail !== undefined || batch !== undefined ? [] : run.warn ?? ['unknown']
  const warnings = warn.filter((w) => Object.hasOwn(WARNINGS, w) || w === 'says_deletes')
  const reads = !warnings.length && warn.length === 1 && warn[0] === 'says_reads'
  const always = !own && mail === undefined && batch === undefined && !builtIn && run.can_always_allow !== false // one tool can do more than the sentence says
  const tool = <p className="text-xs text-muted [overflow-wrap:anywhere]">{reveal(run.app)} · {reveal(run.tool)}</p>
  const input = <Tall className="rounded-lg bg-raised p-3"><Value value={run.args} /></Tall>

  const [shown] = useState(() => performance.now())

  const decide = async (decision: 'allow' | 'always' | 'deny') => {
    if (tooSoon(shown)) return
    setSent(true)
    setError(null)
    try {
      await api.post(`/approvals/${encodeURIComponent(run.id)}`, { decision, ...(decision === 'allow' && whole && { shown: whole }) })
    } catch (e) {
      setError((e as Error).message)
      const gone = (e as { status?: number }).status === 404
      setLate(gone)
      setSent(gone)
    }
  }

  return (
    <div role="group" aria-labelledby={`${id}-question`} aria-describedby={`${id}-notes`} className="my-3 flex flex-col gap-3 border-l-2 border-fg pl-4 text-sm">
      <div className="flex flex-col gap-1">
        <NeedsOk />
        <p id={`${id}-question`} className="text-chat font-medium [overflow-wrap:anywhere]">
          {mail !== undefined ? <><bdi>{reveal(agent)}</bdi> wants to send this draft</> : <>Let <bdi>{reveal(agent)}</bdi> {batch ? batchQuestion(batch) : own?.question ?? (run.routine ? asksRoutine(run.routine) : command !== null ? `run this command on ${hosted ? "this Index's" : 'your'} computer?`
            : run.for_reply ? `change this ${file?.kind ?? 'file'}?` : builtIn ? 'take this step?' : <>take this step in <bdi>{reveal(run.app)}</bdi>?</>)}</>}
        </p>
      </div>
      {long.map((name) => <p key={name} className="[overflow-wrap:anywhere]"><span className="text-muted">In full: </span><bdi className="rounded bg-line px-1.5">{reveal(name)}</bdi></p>)}
      <div id={`${id}-notes`} className="flex flex-col gap-1 empty:hidden">
        {mail?.maybe_sent && <MaybeSent at={mail.maybe_sent} />}
        {run.reason && <p className="break-words"><span className="text-muted">Auto review: </span>{reveal(run.reason)}</p>}
        {run.why && <p className="break-words">{reveal(run.why)}</p>}
        {command !== null && <p>This runs with your access to the whole computer, not only the workspace folder. It can read, change or delete anything you can.</p>}
        {mail && <p>It goes to {addresses(mail.addresses)}{mail.reply && ', as a reply in a conversation,'} and can't be taken back.</p>}
        {mail?.outside && <p>This chat has read mail or files, which may have shaped this draft.</p>}
        {mail === null && <p>Index can't show you all of this email, so it can't be sent from here. You find the draft in Gmail.</p>}
        {batch && <p>{batchMeans(batch)} Your yes counts once, for exactly these. A no counts for all of them.</p>}
        {batch === null && <p>Index can't show you everything that this is about, so you can't allow it here.</p>}
        {run.for_reply && <p>Your yes counts until this reply ends.</p>}
        {warnings.map((w) => (
          <p key={w} className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">{Object.hasOwn(WARNINGS, w) ? WARNINGS[w] : <><Name>{run.app}</Name> {CLAIMS[w]}</>}</span></p>
        ))}
        {warnings.length < warn.length && <p className="text-muted">{reads ? <><Name>{run.app}</Name> {CLAIMS.says_reads}</> : UNKNOWN}</p>}
        {effects.length > 0 && <p>{effects.join(' ')}</p>}
        {!own && run.for_reply && run.document?.others !== false && <p>Others may be able to see it.</p>}
      </div>
      {own?.more}
      {mail && <Email mail={mail} />}
      {batch && <BatchList batch={batch} />}
      {run.routine ? <RoutineText asked={run.routine} /> : mail !== undefined || batch !== undefined ? null : command !== null ? <pre className="whitespace-pre-wrap break-words rounded-lg bg-raised p-3 text-[13px]">{command}</pre> // whole, since its end matters as much
        : own ? (
          <details className="group/tool">
            <summary className="flex min-h-7 w-fit cursor-pointer list-none items-center gap-1 rounded-lg text-[13px] text-muted hover:text-fg pointer-coarse:min-h-11">Details<ChevronRight size={12} className="motion-safe:transition-transform group-open/tool:rotate-90" /></summary>
            <div className="mt-1 flex flex-col gap-2">{tool}{input}</div>
          </details>
        ) : <div className="flex flex-col gap-2">{tool}{input}</div>}
      {file && <FileLink file={file} className="w-fit" />}
      <div className="flex flex-wrap gap-2">
        {mail !== null && batch !== null && <button className="btn btn-primary !h-8 min-w-16 pointer-coarse:!h-11" disabled={sent} onClick={() => decide('allow')}>{mail ? 'Send' : 'Yes'}</button>}
        <button className="btn !h-8 min-w-16 pointer-coarse:!h-11" disabled={sent} onClick={() => decide('deny')}>{mail === undefined ? 'No' : "Don't send"}</button>
        {always && <button className="btn !h-8 max-w-full pointer-coarse:!h-11" disabled={sent} onClick={() => decide('always')}><span className="truncate">Always allow this kind of step in {reveal(run.app)}</span></button>}
      </div>
      {error && <p role={late ? 'status' : 'alert'} className={late ? 'text-muted' : 'text-red-400 [[data-theme=light]_&]:text-red-700'}>{error}</p>}
    </div>
  )
}

/** A step that is over, in the details of a reply: a quiet line that opens to its input and result. */
export function ToolCard({ run }: { run: ToolRun }) {
  const file = fileOf(run)
  const why = run.status === 'error' && !run.other_way ? [...reveal(run.result)] : []
  const command = run.app === 'Index' && run.tool === 'run_command' && typeof run.args.command === 'string' ? reveal(run.args.command) : null
  const mail = isMail(run) ? mailOf(run) : null
  return (
    <div className="my-1 text-sm">
      <details className="group/tool peer">
        <summary className={LINE}>
          <StatusIcon status={run.other_way ? 'stopped' : run.status} />
          <span className="min-w-0 [overflow-wrap:anywhere]"><span className="text-muted">{run.app} ·</span> {reveal(run.tool)}</span>
          <span className={run.status === 'done' ? 'sr-only' : 'flex-none text-xs text-muted'}>{label(run)}</span>
          <ChevronRight size={14} className="flex-none text-muted motion-safe:transition-transform group-open/tool:rotate-90" />
        </summary>
        <div className="my-1 ml-1.5 border-l border-line pl-4">
          <p className="mb-1 text-xs text-muted">{mail ? 'Email' : command === null ? 'Input' : 'Command'}</p>
          {mail ? <Email mail={mail} /> : command === null
            ? <div className="max-h-60 overflow-auto rounded-lg bg-bg p-2 font-mono text-xs"><Value value={run.args} /></div>
            : <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs">{command}</pre>}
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
export function filesOf(text: string, tools: ToolRun[]) {
  const linked = text.replace(/(`+)[^`][\s\S]*?\1/g, '') // an address in code is no link
  const files = new Map<string, { url: string; kind: string; title?: string }>()
  for (const run of tools) {
    const file = run.status === 'done' && (run.made ? MADE.includes(run.made.kind) : run.document) && fileOf(run)
    if (!file || linked.includes(file.url.replace(/\/edit$/, ''))) continue
    const title = [run.document?.title, run.made && run.args.title].find((t) => typeof t === 'string' && t.trim()) as string | undefined
    files.set(file.url, { ...file, title: title ?? files.get(file.url)?.title })
  }
  return [...files.values()]
}

const READ = /^(list|get|read|search|download|suggest)_/
const NEW = ['document', 'spreadsheet', 'presentation', 'folder']

/** The steps that BatchEnd says the end of. */
const inBatch = (tools: ToolRun[], finished = true) => tools.flatMap((run) => {
  const batch = run.status === 'waiting' ? null : batchOf(run)
  return batch && batchEnded(batch, finished) ? batch.items.map((i) => i.id) : []
})

/** Says that steps failed or weren't done, since the reply may not. A later step may have been about something else, so it makes none good. */
export function leftOpen(tools: ToolRun[]): string | null {
  const listed = [...inBatch(tools), ...tools.filter(leftAlone).map((run) => run.id)]
  const open = tools.filter((run) => !run.other_way && !hasEnded(run) && !listed.includes(run.id) && !(run.connect && run.status === 'error') && ['error', 'denied', 'stopped'].includes(run.status)) // a connect card that failed stays and says why
  if (!open.length) return null
  if (tools.every((run) => run.skipped && !run.connect)) return 'Stopped when you wrote. Nothing was done.'
  const steps = open.length === 1 ? '1 step' : `${open.length} steps`
  if (open.every((run) => run.status === 'error')) {
    const app = open[0].app // named if all of them are about one that the user knows
    return `${steps}${open.every((run) => run.app === app) && !['Index', 'Unknown app'].includes(app) ? ` in ${reveal(app)}` : ''} didn't work`
  }
  // One that was stopped while it ran may still have had its effect
  return `${steps} ${open.length === 1 ? "wasn't" : "weren't"} ${open.some((run) => run.status === 'stopped' && !run.skipped) ? 'finished' : 'done'}`
}

/** Says that another model than the chosen one took over. The chosen one may have written the beginning. */
export function switched({ model, chosen_model: chosen, switch_reason: reason }: Pick<Message, 'model' | 'chosen_model' | 'switch_reason'>): string | null {
  if (!model || !chosen || !reason) return null
  const name = (id: string) => reveal(id.replace(/^models\//, ''))
  return `Finished by ${name(model)}, because ${name(chosen)} ${reason === 'limit' ? 'has no requests left for now' : 'was overloaded'}.`
}

/** The apps that these steps need the user to sign in to again, and that still need it. */
export const signedOutOf = (tools: ToolRun[], apps: App[]) =>
  apps.filter((a) => a.state === 'error' && tools.some((run) => run.status === 'error' && run.sign_in_needed && run.app_id === a.id))

/** Asks the user to sign in to an app again. Connect does it, as it also knows what Google needs. */
export function SignInAgain({ tools }: { tools: ToolRun[] }) {
  const { apps, openApps, onConnected } = useContext(Connecting)
  const asked = tools.some((run) => run.sign_in_needed)
  useEffect(() => { if (asked) onConnected() }, [asked, onConnected]) // the page's list may be older than the step
  const names = signedOutOf(tools, apps).map((a) => reveal(a.name))
  if (!names.length) return null
  return (
    <div className="mt-2 flex flex-wrap items-center gap-x-3 gap-y-2">
      <p className="min-w-0 break-words"><bdi>{list(names)}</bdi> {names.length === 1 ? 'needs' : 'need'} you to sign in again.</p>
      <button className="btn !h-8 pointer-coarse:!h-11" onClick={openApps}>Open Apps</button>
    </div>
  )
}

/** How a finished reply ended, and what its steps left open. The newest one leaves out what SignInAgain says. */
export function Ended({ status, tools, last }: { status: Message['status']; tools: ToolRun[]; last: boolean }) {
  const { apps } = useContext(Connecting)
  const out = last ? signedOutOf(tools, apps) : []
  const left = leftOpen(tools.filter((run) => !(run.sign_in_needed && out.some((a) => a.id === run.app_id))))
  return [status === 'stopped' ? 'Stopped' : status === 'error' && 'Incomplete', left].filter(Boolean).join(', ')
}

const GOOGLE = ['Gmail', 'Google Calendar', 'Google Drive', 'Google Docs', 'Google Sheets', 'Google Slides']

/** What an agent does with a tool, for the ones that Index knows; '': with any other tool of that app. */
const DOING: Record<string, Record<string, string>> = {
  Gmail: {
    search_threads: 'Searching your emails', get_thread: 'Reading an email', get_message: 'Reading an email', get_draft: 'Reading a draft',
    list_drafts: 'Looking at your drafts', list_labels: 'Looking at your labels', list_filters: 'Looking at your mail filters',
    create_draft: 'Writing a draft', update_draft: 'Changing a draft', create_label: 'Adding a label',
    label_thread: 'Sorting your emails', label_message: 'Sorting your emails', unlabel_thread: 'Sorting your emails', unlabel_message: 'Sorting your emails', update_message_labels: 'Sorting your emails',
    trash_thread: 'Moving a conversation to the trash', trash_message: 'Moving an email to the trash', '': 'Working on your emails',
  },
  'Google Calendar': {
    list_calendars: 'Looking at your calendar', list_events: 'Looking at your calendar', get_event: 'Looking at your calendar', search_events: 'Looking at your calendar', suggest_time: 'Looking for a free time',
    create_event: 'Adding an event', update_event: 'Changing an event', respond_to_event: 'Answering an invitation', delete_event: 'Deleting an event', '': 'Working on your calendar',
  },
  'Google Drive': {
    search_files: 'Searching your files', list_recent_files: 'Looking at your recent files', read_file_content: 'Reading a file', download_file_content: 'Reading a file',
    get_file_metadata: 'Checking a file', get_file_permissions: 'Checking a file', list_file_revisions: 'Checking a file',
    update_file: 'Changing a file', copy_file: 'Copying a file', trash_file: 'Moving a file to the trash', share_file: 'Sharing a file', '': 'Working on your files',
  },
  'Google Docs': { update_doc: 'Writing in the document' },
  'Google Sheets': { update_values: 'Filling in the spreadsheet', append_values: 'Filling in the spreadsheet', update_formulas: 'Filling in the spreadsheet' },
  'Google Slides': { update_presentation: 'Changing the slides' },
  Index: {
    send_draft: 'Sending your email', run_command: 'Running a command', read_file: 'Reading a file', write_file: 'Writing a file', read_skill: 'Reading a skill', save_skill: 'Saving a skill',
    remember: 'Making a note', forget: 'Removing a note', message_agent: 'Writing to another agent', hand_off: 'Passing this on',
    create_routine: 'Setting up a routine', list_routines: 'Looking at the routines', change_routine: 'Changing a routine', run_routine: 'Starting a routine', delete_routine: 'Deleting a routine', '': 'Working',
  },
}

/** What the agent is doing, in a few words: "Searching your emails". Never a tool's name, and nothing that the agent wrote. */
export function doing({ app, tool, args }: ToolRun): string {
  if (app === 'Index' && tool === 'connect_app') return `Opening ${GOOGLE.find((name) => name === args.app) ?? 'an app'}`
  if (app === 'Google Drive' && tool === 'create_file') return `Creating a ${NEW.find((kind) => args.contentMimeType === `application/vnd.google-apps.${kind}`) ?? 'file'}`
  const known = Object.hasOwn(DOING, app) ? DOING[app] : {}
  if (tool && Object.hasOwn(known, tool)) return known[tool]
  if (Object.hasOwn(FILES, app)) return `${READ.test(tool) ? 'Reading' : 'Working on'} the ${FILES[app].kind}`
  return known[''] ?? `Working in ${reveal(app)}`
}

/** What to say while a reply is being made. Nothing while its text comes in or while it waits for the user. */
export function workingOn(text: string, tools: ToolRun[]): string {
  if (tools.some((run) => run.status === 'waiting' || run.connect && run.status === 'running')) return ''
  const step = tools.findLast((run) => run.status === 'running')
  return step ? doing(step) : text.slice(tools.at(-1)?.at ?? 0).trim() ? '' : 'Thinking'
}

/** Whether a reply has something to show yet, apart from what the agent is doing. */
export const hasBody = (text: string, tools: ToolRun[]) => !!text.trim() || tools.some((run) => run.connect || run.status === 'waiting')

/** What a finished reply doesn't show: every step with its tool, input and result, and the model. */
export function Behind({ id, tools, model, agentId = null }: { id: string; tools: ToolRun[]; model: string; agentId?: string | null }) {
  return (
    <div id={id} className="mt-2 border-l border-line pl-4">
      {tools.map((run) => turnedOn(run) ? <TurnedOn key={run.id} names={turnedOn(run)!} here={!!run.app_id} />
        : isHandoff(run) ? <Handoff key={run.id} run={run} />
        : run.memory && !isShared(run) ? <Remembered key={run.id} run={run} agentId={agentId} />
        : <ToolCard key={run.id} run={run} />)}
      <p className="py-1 text-xs text-muted [overflow-wrap:anywhere]">{model}</p>
    </div>
  )
}

const BUBBLE = 'my-2 w-fit max-w-full rounded-3xl bg-raised px-4 py-1.5 first:mt-0 last:mb-0 [&>*+*]:mt-3'

/** A reply as a person would write it: its text, and what needs the user. The steps are in Behind. */
export function ReplyBody({ text, tools, agent, finished = false, coming = false }: { text: string; tools: ToolRun[]; agent?: string; finished?: boolean; coming?: boolean }) {
  const box = useRef<HTMLDivElement>(null)
  const focused = useRef(false)
  useLayoutEffect(() => { // an answered question goes away, which must not drop the focus
    if (focused.current && document.activeElement === document.body) box.current?.focus()
  })
  if (!tools.length) return text.trim() ? <div className={BUBBLE}><Markdown text={text} coming={coming} /></div> : null

  const asks = tools.some((run) => run.connect || run.status === 'waiting')
  const out: ReactNode[] = []
  let pos = 0
  let parts: ReactNode[] = [] // of one bubble
  const write = (to: number, end = false) => { // only the words at the end can be new
    if (text.slice(pos, to).trim()) parts.push(<Markdown key={`t${pos}`} text={text.slice(pos, to)} coming={coming && !asks && end} />)
    pos = Math.max(pos, to)
  }
  const close = () => {
    if (parts.length) out.push(<div key={`b${out.length}`} className={BUBBLE}>{parts}</div>)
    parts = []
  }
  for (const run of tools) {
    write(run.at)
    if (hasEnded(run)) {
      close()
      out.push(<Sent key={run.id} run={run} />)
    }
    const batch = run.status === 'waiting' ? null : batchOf(run)
    if (batch && batchEnded(batch, finished)) {
      close()
      out.push(<BatchEnd key={run.id} batch={batch} tools={tools} />)
    }
    if (leftAlone(run) && !doneLater(run, tools) && !inBatch(tools).includes(run.id)) {
      close()
      out.push(<LeftAlone key={run.id} run={run} />)
    }
    if (!run.connect && run.status !== 'waiting') continue
    // Only hidden once it is answered, since it still has to tell the page about the new app.
    const hidden = !['waiting', 'running', 'error'].includes(run.status)
    if (!hidden) close()
    if (run.connect) out.push(<div key={run.id} hidden={hidden} data-question={run.status === 'waiting' ? run.id : undefined}><ConnectCard run={run} /></div>)
    else out.push(<div key={run.id} data-question={run.id}><Question run={run} agent={agent} /></div>)
  }
  write(text.length, true)
  for (const file of finished ? filesOf(text, tools) : []) {
    parts.push(<p key={file.url} className="text-chat"><Link href={file.url} text="">{file.title ? <bdi>{reveal(file.title).replace(/\n/g, ' ')}</bdi> : `Open the ${file.kind}`}</Link></p>)
  }
  close()
  return (
    <div ref={box} tabIndex={-1} className="outline-none" onFocus={(e) => { focused.current = e.target !== e.currentTarget }} onBlur={(e) => { if (e.relatedTarget) focused.current = false }}>
      {out}
      {/* What every agent knows from now on, never only in the details. */}
      {finished && tools.filter(isShared).map((run) => <Remembered key={run.id} run={run} agentId={null} />)}
    </div>
  )
}
