import { TriangleAlert } from 'lucide-react'
import { Fragment, type ReactNode } from 'react'
import type { Mail, Person, ToolRun } from './api'
import { reveal } from './format'

export const isMail = (run: ToolRun) => run.app === 'Index' && run.tool === 'send_draft'

const only = (value: unknown, keys: string[]): value is Record<string, unknown> =>
  value !== null && typeof value === 'object' && !Array.isArray(value) && Object.keys(value).every((k) => keys.includes(k))
const text = (value: unknown) => typeof value === 'string'
const person = (p: unknown) => only(p, ['address', 'name', 'ascii', 'misleading']) && text(p.address) && !!p.address && text(p.name ?? '') && text(p.ascii ?? '') && typeof (p.misleading ?? false) === 'boolean'

/** The email that this step is about, or null if the page can't show all of it. Then it must not be sent from here. */
export function mailOf(run: ToolRun): Mail | null {
  const m: unknown = run.mail
  if (!only(m, ['from', 'from_name', 'from_ascii', 'from_misleading', 'to', 'cc', 'bcc', 'subject', 'text', 'addresses', 'formatting_lost', 'reply', 'outside', 'maybe_sent'])) return null
  if (!m.from || !text(m.from) || !text(m.from_name ?? '') || !text(m.from_ascii ?? '') || !text(m.subject) || !(text(m.text) || m.text === undefined && run.status !== 'waiting')) return null
  if (![m.formatting_lost, m.reply, m.outside, m.from_misleading].every((v) => v === undefined || typeof v === 'boolean')) return null
  if (m.maybe_sent !== undefined && !(text(m.maybe_sent) && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(\.\d+)?Z$/.test(m.maybe_sent as string) && !Number.isNaN(Date.parse(m.maybe_sent as string)))) return null
  const lists = [m.to, m.cc, m.bcc]
  if (!lists.every((list) => Array.isArray(list) && list.every(person))) return null
  const shown = new Set((lists.flat() as Person[]).map((p) => p.address)).size
  if (!Number.isInteger(m.addresses) || (m.addresses as number) < 1 || (m.addresses as number) > shown) return null // it goes to more than the lists show
  return m as unknown as Mail
}

export const addresses = (n: number) => (n === 1 ? '1 address' : `${n} addresses`)

/** Warns that the same email may have gone out before: Index never heard how that ended. */
export function MaybeSent({ at }: { at: string }) {
  const date = new Date(at), now = new Date()
  const day = date.toDateString() !== now.toDateString() && date.toLocaleDateString('en-US', { month: 'short', day: 'numeric', ...(date.getFullYear() !== now.getFullYear() && { year: 'numeric' }) })
  const time = date.toLocaleTimeString('en-US', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })
  return (
    <p className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">An email with this subject to the same people may already have gone out {day && `on ${day} `}at {time}. Look in Sent first.</span></p>
  )
}

/** An address, and only after it what the draft calls it, since anyone can write any name there. */
function Address({ address, name, ascii, misleading }: Person) {
  const said = name && <>“<bdi>{reveal(name).replace(/\n/g, '\\n')}</bdi>”</>
  return (
    <>
      <bdi>{reveal(address).replace(/\n/g, '\\n')}</bdi>
      {ascii && <span className="text-muted"> (written out: <bdi>{reveal(ascii)}</bdi>)</span>}
      {said && !misleading && <span className="text-muted"> named {said} in the draft</span>}
      {said && misleading && <span className="flex gap-2"><TriangleAlert size={14} aria-hidden className="mt-[3px] flex-none" /><span className="min-w-0">The draft gives another address as the name: {said}</span></span>}
    </>
  )
}

/** All of an email: nothing is cut, folded or scrolled, and no link in it works. Its text is only there before it is sent. */
export function Email({ mail: { from, from_name, from_ascii, from_misleading, to, cc, bcc, subject, text, formatting_lost } }: { mail: Mail }) {
  const list = (all: Person[]) => all.length > 0 && <ul>{all.map((p, i) => <li key={i}><Address {...p} /></li>)}</ul>
  const rows: [string, ReactNode][] = [
    ['From', <Address address={from} name={from_name} ascii={from_ascii} misleading={from_misleading} />], ['To', list(to)], ['Cc', list(cc)], ['Bcc', list(bcc)],
    ['Subject', subject.trim() ? <bdi>{reveal(subject).replace(/\n/g, '\\n')}</bdi> : <span className="text-muted">No subject</span>],
  ]
  return (
    <>
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 [overflow-wrap:anywhere]">
        {rows.filter(([, value]) => value).map(([name, value]) => <Fragment key={name}><dt className="text-muted">{name}</dt><dd>{value}</dd></Fragment>)}
      </dl>
      {text !== undefined && (
        <>
          {text.trim() ? <p dir="auto" className="whitespace-pre-wrap rounded-lg bg-raised p-3 [overflow-wrap:anywhere]"><bdi>{reveal(text).replace(/\n$/, '\n\n')}</bdi></p> : <p className="text-muted">The email has no text.</p>}
          <p className="text-muted">This is the whole email.{formatting_lost && " It's sent as plain text, without the draft's formatting."}</p>
        </>
      )}
    </>
  )
}

/** What the user can open afterwards. These addresses are ours: none comes from a step. */
const HELP: Record<string, { text: string; url: string }> = {
  drafts: { text: 'Open Drafts in Gmail', url: 'https://mail.google.com/mail/#drafts' },
  sent: { text: 'Open Sent in Gmail', url: 'https://mail.google.com/mail/#sent' },
  enable_api: { text: 'Open the Gmail API in Google Cloud', url: 'https://console.cloud.google.com/apis/library/gmail.googleapis.com' },
}

/** Why an email wasn't sent, by the backend's key. Its result is written for the agent. */
const WHY: Record<string, string> = {
  already: 'This draft was sent before, so Index didn\'t send it again.',
  gone: "This draft isn't in Gmail any more. It may have been sent or deleted.",
  changed: 'The draft was changed after you saw it here, so it wasn\'t sent. Ask again to see it as it is now.',
  attachment: "The email wasn't sent: it has an attachment, a picture or something else that Index can't show you. You can send it in Gmail.",
  no_plain_text: "The email wasn't sent: the draft has no plain text, and Index can only send that. You can send it in Gmail.",
  too_long: "The email wasn't sent: it's too long to show you here. You can send it in Gmail.",
  too_many: "The email wasn't sent: it goes to more addresses than Index can show you. You can send it in Gmail.",
  reply_to: "The email wasn't sent: answers to it would go to another address. Look at the draft in Gmail.",
  unclear: "The email wasn't sent: Index can't show you a part of it reliably. You can send it in Gmail.",
  no_recipient: "The email wasn't sent: nobody is in it as a recipient yet.",
  api_off: "The email wasn't sent: the Gmail API is off in your Google project. Switch it on there, wait a few minutes and ask again.",
  no_right: "The email wasn't sent: Google didn't give Index the right to. Sign in to Google again under Apps, and allow Gmail.",
  unreachable: "The email wasn't sent: Gmail can't be reached.",
  refused: "The email wasn't sent: Google didn't accept it.",
  not_asked: "The email wasn't sent: Index only sends after a message of yours. The draft is in Gmail.",
}

/** Whether sending has ended, and Index recorded how. While it runs, `sent` already says "maybe". */
export const hasEnded = (run: ToolRun) => isMail(run) && !['waiting', 'running'].includes(run.status) && ['yes', 'no', 'maybe'].includes(run.sent!)

/** How sending an email ended, by Index's own record and never by what the agent says. */
export function Sent({ run }: { run: ToolRun }) {
  const mail = mailOf(run)
  const help = run.help !== undefined && Object.hasOwn(HELP, run.help) ? HELP[run.help] : null
  const why = run.not_sent !== undefined && Object.hasOwn(WHY, run.not_sent) ? WHY[run.not_sent] : "The email wasn't sent."
  return (
    <div className="my-3 flex flex-col gap-1 text-sm">
      <p className={run.sent === 'yes' ? 'text-muted' : ''}>{run.sent === 'yes' ? `Email sent${mail ? ` to ${addresses(mail.addresses)}` : ''}` : run.sent === 'no' ? why : 'The email may have been sent. Look in Gmail before you send it again.'}</p>
      {help && <a className="w-fit underline" href={help.url} target="_blank" rel="noopener noreferrer">{help.text}</a>}
    </div>
  )
}
