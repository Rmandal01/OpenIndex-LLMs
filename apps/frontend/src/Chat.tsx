import { ArrowUp, BookOpen, Bot, CalendarClock, Download, Info, Pencil, Reply, RotateCcw, Settings2, Square, SquarePen, Users, X } from 'lucide-react'
import { Fragment, memo, useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { api, type Agent, type Conversation, type Message, type ModelChoice, type Provider, type Skill, type ToolRun } from './api'
import { Avatar } from './Avatar'
import { Details } from './Details'
import { useEven } from './even'
import { Figure, INDEX, type Activity } from './Figure'
import { download, excerpt, reveal, toMarkdown } from './format'
import { ModelPicker, type ModelLists } from './ModelPicker'
import { foundRunning, keyOf, load, stop, tookBack, useSession, watch, type Session } from './sessions'
import { guardQuestions, tooSoon } from './NeedsOk'
import { Behind, hasBody, leftOpen, ReplyBody, workingOn } from './Tools'
import { CopyButton } from './ui'

type Turn = { content?: string; from?: string; replyTo?: string }

/** Who wrote a message, as in "Replying to …"; null: the user. */
export const writer = (m: Message, self?: string) => (m.role === 'user' && m.source === 'user' ? null : reveal(m.role === 'user' ? m.source_name ?? 'an agent' : m.agent_name ?? self ?? 'the agent'))

interface ChatProps {
  id: string | null
  conversation: Conversation | null // from the latest poll
  title: string
  inset: boolean
  agent: Agent | null
  agents: Agent[]
  members: Agent[] // of a group chat, lead first; empty for other chats
  providers: Provider[]
  models: ModelLists
  model: ModelChoice | null
  onModel: (m: ModelChoice) => void
  onSend: (turn: Turn) => Promise<boolean>
  onSeen: (id: string) => void // a reply has ended in view
  onAgent: (id: string | null) => void
  onEditAgent: (id: string) => void
  onEditGroup: () => void
  onConnect: () => void
  guest: boolean
}

export function ChatPage(props: ChatProps) {
  const { agent, onEditAgent } = props
  const [details, setDetails] = useState(false)
  return (
    <div className="@container flex min-h-0 flex-1">
      {/* Where there is no room for both, the details lie over the chat, which must not take the focus behind them. */}
      <div className="flex min-w-0 flex-1 flex-col @max-3xl:[&:has(+aside)]:invisible"><ChatView {...props} details={details} onDetails={() => setDetails(!details)} /></div>
      {agent && details && <Details agent={agent} guest={props.guest} onEdit={() => onEditAgent(agent.id)} onClose={() => setDetails(false)} />}
    </div>
  )
}

function ChatView({ id, conversation, title, inset, agent, agents, members, providers, models, model, details, onDetails, onModel, onSend, onSeen, onAgent, onEditAgent, onEditGroup, onConnect }: ChatProps & {
  details: boolean; onDetails: () => void
}) {
  const session = useSession(id)
  const [typing, setTyping] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const busy = session?.phase === 'thinking' || session?.phase === 'speaking'
  const tools = busy ? session?.messages.at(-1)?.tools : undefined
  const questions = tools?.filter((t) => t.status === 'waiting') ?? []
  const approval = questions.at(0)
  const signingIn = tools?.some((t) => t.connect && t.status === 'running')
  const activity: Activity = approval ? 'waiting' : session?.phase === 'thinking' ? 'thinking' : session?.phase === 'speaking' ? 'speaking' : typing ? 'listening' : 'idle'
  const error = session?.error ?? problem
  const group = members.length > 0
  const [replied, setReplied] = useState(false)
  useEffect(() => {
    if (busy) setReplied(true)
    else if (replied && id && document.hasFocus()) onSeen(id) // also a reply that was only followed here, such as after coming back
  }, [busy])
  const speaker = group && busy ? agents.find((a) => a.id === session?.speaker) : undefined

  const { activity: working, updated_at, unread } = conversation ?? {}
  // A short background turn can start and finish between two polls, so any change loads the messages again.
  useEffect(() => { if (id) void load(id) }, [id, working, updated_at, unread])
  // Follows a turn started elsewhere, such as by a routine. Every poll asks again, so the next turn is followed too.
  useEffect(() => { if (id && conversation?.activity) void watch(id) }, [id, conversation])

  const [quoteId, setQuoteId] = useState<string | null>(null) // the message the next one answers
  const quote = session?.messages.find((m) => m.id === quoteId) // gone if an edit has removed it
  const self = group ? undefined : (agent ?? INDEX).name
  const reply = useCallback((id: string) => {
    setQuoteId(id)
    document.getElementById('composer')?.focus()
  }, [])

  const submit = async (turn: Turn) => {
    setProblem(null)
    try {
      return await onSend(turn)
    } catch (e) {
      setProblem((e as Error).message)
      return false
    }
  }

  const decline = async (run: ToolRun) => {
    setProblem(null)
    try {
      await api.post(`/approvals/${encodeURIComponent(run.id)}`, { decision: 'deny' })
      return true
    } catch (e) {
      setProblem((e as Error).message)
      return false
    }
  }

  const write = async (content: string) => {
    setQuoteId(null)
    const sent = await submit({ content, replyTo: quote?.id })
    if (!sent && quote) setQuoteId((now) => now ?? quote.id)
    return sent
  }

  const composer = (
    <Composer
      questions={questions} onDecline={decline}
      busy={busy} ready={!!model && session?.phase !== 'loading'} missing={model ? null : providers.length ? 'Choose a model first' : 'Connect a provider first'} members={members} skilled={!!agent || group} placeholder={agent ? `Message ${agent.name}` : group ? 'Message the group, or type @ to pick who answers' : 'Ask anything'}
      warning={approval ? 'Sending this closes the open request without running it.' : signingIn ? 'Sending this cancels the open sign-in.' : null} problem={busy ? problem : null}
      refused={session?.refused ?? NONE} doubt={session?.doubt ?? null} onTookBack={() => tookBack(id!)}
      onTyping={setTyping} quote={quote ? { from: writer(quote, self), text: excerpt(quote.content) } : null} onUnquote={() => setQuoteId(null)} onSend={write} onStop={() => id && stop(id)}
    >
      <ModelPicker providers={providers} models={models} value={model} onChange={onModel} onConnect={onConnect} />
    </Composer>
  )

  if (!id) {
    return (
      <div className="flex flex-1 flex-col items-center overflow-y-auto px-6">
        <div className="flex w-full max-w-3xl flex-1 flex-col items-center justify-center pb-[12vh]">
          <div className="size-56 flex-none sm:size-64"><Figure agent={agent ?? INDEX} activity={activity} /></div>
          {agent ? (
            <>
              <h1 className="mb-8 mt-2 text-2xl font-semibold tracking-tight">
                <button className="rounded-xl px-3 py-1 hover:bg-line" aria-expanded={details} title="Details" onClick={onDetails}>{agent.name}</button>
              </h1>
            </>
          ) : (
            <h1 className="mb-8 mt-2 text-4xl font-semibold tracking-tighter">index</h1>
          )}
          {composer}
          {problem && <p role="alert" className="mt-4 text-muted">{problem}</p>}
          {!providers.length && (
            <p className="mt-4 max-w-xl text-center text-muted">
              To answer you, Index needs an AI provider, such as OpenAI or Google. You connect one with an API key from its website, and using it may cost money.{' '}
              <button className="text-fg underline" onClick={onConnect}>Choose a provider and get a key</button>
            </p>
          )}
          {agents.length > 0 && (
            <div className="mt-5 flex w-full flex-wrap justify-center gap-2" role="group" aria-label="Chat with an agent">
              {agents.map((a) => (
                <button key={a.id} className={`flex w-24 flex-col items-center gap-1 rounded-2xl border px-2 py-2 max-sm:w-[max(4.5rem,calc((100%-1.5rem)/4))] max-sm:px-1 hover:bg-line ${a.id === agent?.id ? 'border-fg bg-line' : 'border-line'}`} aria-pressed={a.id === agent?.id}
                  onClick={() => onAgent(a.id === agent?.id ? null : a.id)}><Avatar agent={a} size={56} /><span className="w-full truncate text-center">{a.name}</span></button>
              ))}
            </div>
          )}
        </div>
      </div>
    )
  }

  const { messages, pending } = session!
  const replying = busy && messages.at(-1)?.role === 'assistant' ? messages.at(-1) : undefined
  const step = !busy ? '' : replying ? workingOn(replying.content, replying.tools ?? []) : 'Thinking'
  const said = approval ? <span> is waiting for you</span> : <span className="sr-only"><Doing now={step && `: ${step}`} /></span>
  const figure = 'size-14 flex-none sm:size-18'
  return (
    <>
      <header className={`flex h-14 flex-none items-center gap-1 pr-3 ${inset ? 'pl-14' : 'pl-6'}`}>
        {agent && (
          <button className="-ml-2 mr-1 flex min-w-0 flex-none items-center gap-2 rounded-lg px-2 py-1 font-medium hover:bg-line" aria-expanded={details} title="Details" onClick={onDetails}>
            <Avatar agent={agent} size={36} /><span className="max-w-48 truncate">{agent.name}</span>
          </button>
        )}
        <h1 className={`mr-auto truncate ${agent ? 'text-muted' : ''}`}>{title}</h1>
        {agent && (
          <>
            <button className="icon-btn" aria-label={`New chat with ${agent.name}`} title={`New chat with ${agent.name}`} onClick={() => onAgent(agent.id)}><SquarePen size={16} /></button>
            <button className="icon-btn" aria-label={`Edit ${agent.name}`} title={`Edit ${agent.name}`} onClick={() => onEditAgent(agent.id)}><Settings2 size={16} /></button>
          </>
        )}
        {group && (
          <>
            <span role="img" aria-label={`Members: ${members.map((a) => a.name).join(', ')}`} title={members.map((a) => a.name).join(', ')} className="mr-1 flex flex-none max-sm:-space-x-3 sm:gap-1">
              {members.map((a) => <Avatar key={a.id} agent={a} size={36} />)}
            </span>
            <button className="icon-btn" aria-label="Edit group" title="Edit group" onClick={onEditGroup}><Settings2 size={16} /></button>
          </>
        )}
        <button className="icon-btn" aria-label="Export as Markdown" title="Export as Markdown" disabled={!messages.length || busy}
          onClick={() => download(`${title.replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'conversation'}.md`, toMarkdown(title, messages, agent?.name))}>
          <Download size={16} />
        </button>
      </header>
      <Transcript messages={messages} pending={pending} agents={agents} self={group ? null : agent ?? INDEX} busy={busy} ready={session!.phase !== 'loading'} working={step} worker={group ? speaker : agent ?? INDEX} canSend={!!model} onSend={submit} onReply={reply}
        error={error} />
      {/* The card itself appears inside a long reply, so its question is also spoken from here. */}
      <p role="alert" className="sr-only">
        {approval?.connect ? `${approval.connect.agent} asks to connect ${approval.connect.name}. The buttons are just before the message box.`
          : approval && `${agent?.name ?? speaker?.name ?? 'Index'} needs your OK for a step in ${reveal(approval.app)}. The question is just before the message box.${approval.reason ? ` Auto review: ${reveal(approval.reason)}` : ''}${approval.why ? ` ${reveal(approval.why)}` : ''}`}
      </p>
      <p role="status" className="sr-only">
        {replied && !busy && !error && (messages.at(-1)?.role === 'assistant' && messages.at(-1)?.status === 'complete' ? 'Reply finished' : 'Reply stopped')}
      </p>
      <div className="flex-none px-6 pb-5">
        <div className="mx-auto max-w-3xl">
          {/* The live figure always has the same size, so nothing moves when a reply starts or ends. */}
          {group ? (
            <div className="flex h-14 items-end gap-2 pl-4 sm:h-18">
              {members.map((a) => a.id === speaker?.id
                ? <div key={a.id} className={figure}><Figure agent={a} activity={activity} /></div>
                : <span key={a.id} className={`pb-1 ${speaker ? 'order-2 max-sm:hidden' : ''}`}><Avatar agent={a} size={48} /></span>)}
              {/* Stays on the page while empty, so screen readers announce each new speaker. */}
              <p className="order-1 min-w-0 pb-3 text-muted" aria-live="polite" aria-atomic>
                {speaker && <><span className="text-fg">{speaker.name}</span><Fragment key={speaker.id}>{said}</Fragment></>}
              </p>
            </div>
          ) : (
            <div className="flex items-end gap-3 pl-4">
              <div className={figure}><Figure agent={agent ?? INDEX} activity={activity} failed={!!error} /></div>
              <p className="min-w-0 pb-3 text-muted" aria-live="polite"><span className="text-fg">{(agent ?? INDEX).name}</span>{said}</p>
            </div>
          )}
          {composer}
        </div>
      </div>
    </>
  )
}

type Author = Pick<Agent, 'name' | 'head' | 'body' | 'hue' | 'mood'> & { id?: string } // Index itself has none

/** What the agent does now. Steps can take a moment each, so one stays for a second, to be read and read aloud. */
function useSteady(now: string) {
  const [shown, setShown] = useState(now)
  const until = useRef(0)
  const direct = !now
  useEffect(() => {
    if (now === shown) return
    const timer = setTimeout(() => {
      until.current = direct ? 0 : Date.now() + 1000
      setShown(now)
    }, direct ? 0 : Math.max(0, until.current - Date.now()))
    return () => clearTimeout(timer)
  }, [now, shown, direct])
  return direct ? now : shown
}

const Doing = ({ now }: { now: string }) => useSteady(now)

/** One line for all that an agent does before it writes. Read aloud beside the message box, where it stays on the page. */
function WorkingLine({ now, worker }: { now: string; worker?: Author }) {
  const shown = useSteady(now)
  return (
    <p aria-hidden className="rise flex min-h-7 items-center gap-3">
      <span className="sway flex w-10 flex-none justify-center">{worker && <Avatar agent={worker} size={28} />}</span>
      <span key={shown} className="rise"><span className="shimmer text-[15px]">{shown}</span></span>
    </p>
  )
}

/** A message's place in the list. One that comes while the chat is open eases in, once, unless it asks for the user's OK. */
function Place({ id, fresh, asks, found, children }: { id: string; fresh: boolean; asks: boolean; found: boolean; children: React.ReactNode }) {
  const [comes, setComes] = useState(fresh ? 'rise' : '')
  if (comes && asks) setComes('') // for good, or it would ease in again once answered
  return <div id={`m-${id}`} tabIndex={-1} className={`${comes} rounded-2xl outline-offset-8 ${found ? 'outline-2 outline-muted' : 'outline-none'}`}>{children}</div>
}

function Transcript({ messages, pending, agents, self, busy, ready, working, worker, canSend, error, onSend, onReply }: {
  messages: Message[]; pending: Message[]; agents: Agent[]; self: Author | null; busy: boolean; ready: boolean; working: string; worker?: Author; canSend: boolean; error: string | null; onSend: (turn: Turn) => Promise<boolean>; onReply: (id: string) => void
}) {
  const box = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const top = useRef(0)
  const send = useRef(onSend)
  send.current = onSend
  const [stableSend] = useState(() => (turn: Turn) => {
    follow.current = true
    return send.current(turn)
  })
  // The text of each message being edited. Kept here because a message's row is gone while its edit is being sent.
  const [drafts, setDrafts] = useState<Record<string, string | undefined>>({})
  const [setDraft] = useState(() => (id: string, text?: string) => setDrafts((d) => ({ ...d, [id]: text })))
  const [found, setFound] = useState<string | null>(null) // the message a quote was followed to, marked for a moment
  useEffect(() => {
    if (!found) return
    const row = document.getElementById(`m-${found}`)!
    follow.current = false
    row.focus({ preventScroll: true })
    row.scrollIntoView({ block: 'center', behavior: matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth' })
    const timer = setTimeout(() => setFound(null), 1500)
    return () => clearTimeout(timer)
  }, [found])
  const count = messages.length
  const original = (m: Message) => (m.reply_to_id ? messages.find((o) => o.id === m.reply_to_id) : undefined)
  const lastRole = messages.at(-1)?.role
  const last = useEven(messages.at(-1), busy)
  const typing = last !== messages.at(-1)
  const written = last?.role === 'assistant' && hasBody(last.content, last.tools ?? [])
  const unwritten = (busy || typing) && last?.role === 'assistant' && !written // nothing to show of it yet
  const all = [...messages.slice(0, -1), ...(last ? [last] : []), ...pending]
  const here = useRef<Set<string> | null>(null) // the messages that have been on the page; null: the chat is just being opened
  useEffect(() => { if (ready) here.current = new Set([...(here.current ?? []), ...all.filter((m) => m !== last || !unwritten).map((m) => keyOf(m.id))]) })

  useEffect(() => { if (lastRole === 'user') follow.current = true }, [count, lastRole])
  const unread = useRef(0)
  const asked = useRef<string | undefined>(undefined) // the question that was last scrolled to
  const held = useRef(-1) // where that was
  useLayoutEffect(() => {
    if (pending.length > unread.current) follow.current = true // what was just sent is shown
    unread.current = pending.length
    if (!follow.current || !box.current) return
    box.current.scrollTop = box.current.scrollHeight
    // A question that doesn't fit is read from its top.
    const question = box.current.querySelector<HTMLElement>('[data-question]')
    if (!question || question.dataset.question === asked.current) return
    asked.current = question.dataset.question
    const above = box.current.getBoundingClientRect().top - question.getBoundingClientRect().top
    if (above <= 0) return
    box.current.scrollTop -= above + 16
    held.current = box.current.scrollTop
    follow.current = false
  })

  const asking = all.some((m) => m.tools?.some((t) => t.status === 'waiting'))
  useEffect(() => { if (asking) return guardQuestions(box.current!) }, [asking])

  const now = working || (typing && !written ? 'Thinking' : '')
  const line = now && <WorkingLine now={now} worker={worker} />

  return (
    <div ref={box} className="min-h-0 flex-1 overflow-y-auto px-6"
      // Safari forgets a wheel movement if the reply grows before the page has scrolled, so that alone also stops following.
      onWheel={(e) => { if (e.deltaY < 0 && e.currentTarget.scrollTop > 0) follow.current = false }}
      onScroll={(e) => {
        const b = e.currentTarget
        if (b.scrollTop === held.current) {
          top.current = b.scrollTop
          return
        }
        held.current = -1
        follow.current = b.scrollHeight - b.scrollTop - b.clientHeight < (b.scrollTop < top.current ? 1 : 60) // even a small step up counts
        top.current = b.scrollTop
      }}>
      <div className="mx-auto flex max-w-3xl flex-col gap-6 pb-8 pt-4">
        {all.map((m, i) => (
          <Fragment key={keyOf(m.id)}>
          {i === count && line}
          {!(m === last && unwritten) && (
            <Place id={m.id} fresh={!!here.current && !here.current.has(keyOf(m.id))} asks={(m.tools ?? []).some((t) => t.status === 'waiting' || t.connect)} found={found === m.id}>
              <MessageRow message={m} original={original(m)} self={self?.name} onFind={setFound} onReply={onReply} author={self ?? agents.find((a) => a.id === m.agent_id)} last={i === count - 1} unread={i >= count} idle={!busy && !(typing && m === last)} coming={m === last && (busy || typing) && !foundRunning.has(m.id)} canSend={canSend} onSend={stableSend} draft={drafts[m.id]} onDraft={setDraft} />
            </Place>
          )}
          </Fragment>
        ))}
        {!pending.length && line}
        {error && !busy && (
          <div role="alert" className="flex items-center justify-between gap-4 rounded-xl border border-line px-4 py-3">
            <p className="min-w-0 break-words">{error}</p>
            {lastRole === 'user' && canSend && <button className="btn" onClick={() => stableSend({})}>Try again</button>}
          </div>
        )}
      </div>
    </div>
  )
}

const MessageRow = memo(function MessageRow({ message: m, original, self, onFind, onReply, author, last, unread, idle, coming, canSend, onSend, draft, onDraft }: {
  message: Message; original?: Message; self?: string; onFind: (id: string) => void; onReply: (id: string) => void; author?: Author; last: boolean; unread: boolean; idle: boolean; coming: boolean; canSend: boolean; onSend: (turn: Turn) => Promise<boolean>
  draft?: string; onDraft: (id: string, text?: string) => void
}) {
  const edit = useRef<HTMLButtonElement>(null)
  const [behind, setBehind] = useState(false)
  const behindId = useId()
  const [watched] = useState(last && !idle) // its buttons come once it is written
  const actions = 'flex h-7 items-center pointer-coarse:h-11 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100'

  const answer = <button className="icon-btn" aria-label="Reply" title="Reply" onClick={() => onReply(m.id)}><Reply size={14} /></button>

  if (m.role === 'user' && m.source !== 'user') {
    const from = m.source === 'routine' ? `Routine: ${m.source_name ?? 'deleted'}` : `Message from ${m.source_name ?? 'an agent'}`
    return (
      <article className="group" aria-label={from}>
        <div className="rounded-2xl border border-line px-4 py-3">
          <p className="mb-1 flex items-center gap-2 text-xs text-muted">
            {m.source === 'routine' ? <CalendarClock size={14} className="flex-none" /> : <Bot size={14} className="flex-none" />}
            <span className="min-w-0 truncate">{from}</span>
          </p>
          <p className="whitespace-pre-wrap break-words text-[15px]">{m.content}</p>
        </div>
        <div className={actions}>{answer}<CopyButton text={m.content} /></div>
      </article>
    )
  }

  if (m.role === 'user') {
    const save = async (content: string) => {
      onDraft(m.id)
      if (!(await onSend({ content, from: m.id }))) onDraft(m.id, content) // refused, so nothing typed is lost
    }
    const from = original && writer(original, self)
    if (draft !== undefined) return <EditMessage draft={draft} onCancel={() => { flushSync(() => onDraft(m.id)); edit.current?.focus() }} onSave={save} />
    return (
      <div className="group flex flex-col items-end gap-1">
        <div className="flex max-w-[80%] flex-col rounded-3xl bg-line px-4 py-2.5">
          {original && (
            <button className="mb-1.5 flex min-w-0 flex-col border-l-2 border-muted py-0.5 pl-2 pr-1 text-left text-xs text-muted hover:text-fg pointer-coarse:min-h-11 pointer-coarse:justify-center"
              aria-label={from ? `Go to the message from ${from}` : 'Go to your message'} onClick={() => onFind(original.id)}>
              <span className="max-w-full truncate">{from ? <bdi>{from}</bdi> : 'You'}</span>
              <span className="max-w-full truncate">{excerpt(original.content) || 'No text'}</span>
            </button>
          )}
          <p className="whitespace-pre-wrap break-words text-[15px]">{m.content}</p>
        </div>
        {unread && <p className="mr-4 text-xs text-muted">Not read yet</p>}
        <div className={actions}>
          {!unread && (idle || !last) && answer}
          <CopyButton text={m.content} />
          <button ref={edit} className="icon-btn" aria-label="Edit" title="Edit" disabled={!idle || !canSend} onClick={() => onDraft(m.id, m.content)}><Pencil size={14} /></button>
        </div>
      </div>
    )
  }

  const tokens = m.output_tokens != null && `, ${(m.input_tokens ?? 0).toLocaleString()} tokens in, ${m.output_tokens.toLocaleString()} out`
  const open = leftOpen(m.tools ?? [])
  return (
    <article className="group grid grid-cols-[auto_minmax(0,1fr)] gap-x-3" aria-label={m.agent_name ?? author?.name}>
      <div className="sm:row-span-2">{author ? <Avatar agent={author} size={40} /> : <span className="block size-10 rounded-full bg-line" />}</div>
      <p className="mb-1 truncate font-medium max-sm:self-center">{m.agent_name ?? author?.name}</p>
      <div className="max-sm:col-span-2">
      <ReplyBody text={m.content} tools={m.tools ?? []} agent={m.agent_name ?? author?.name} finished={idle || !last} coming={coming && m.status === 'complete'} />
      {(idle || !last) && (
        <div className={`mt-2 ${watched ? 'appear' : ''} ${last || behind || open || m.status !== 'complete' ? 'flex h-7 items-center pointer-coarse:h-11' : actions}`}>
          {answer}
          {m.content.trim() && <CopyButton text={m.content} />}
          {last && <button className="icon-btn" aria-label="Regenerate" title="Regenerate" disabled={!canSend} onClick={() => onSend({ from: m.id })}><RotateCcw size={14} /></button>}
          <button className="icon-btn" aria-label="Details of this reply" title="Details" aria-expanded={behind} aria-controls={behindId} onClick={() => setBehind(!behind)}><Info size={14} /></button>
          <span className="ml-2 text-xs text-muted">{[m.status === 'stopped' ? 'Stopped' : m.status === 'error' && 'Incomplete', open].filter(Boolean).join(', ')}</span>
        </div>
      )}
      {behind && (idle || !last) && <Behind id={behindId} tools={m.tools ?? []} agentId={m.agent_id ?? author?.id} model={`${m.model ?? ''}${tokens || ''}`} />}
      </div>
    </article>
  )
})

/** Whether a key belongs to an input method, such as the Enter that accepts Japanese text. Safari only shows it by the 229. */
const composing = (e: React.KeyboardEvent) => e.nativeEvent.isComposing || e.keyCode === 229

function EditMessage({ draft, onCancel, onSave }: { draft: string; onCancel: () => void; onSave: (text: string) => void }) {
  const [text, setText] = useState(draft)
  return (
    <form className="rounded-3xl border border-line bg-raised p-4" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onSave(text) }}>
      <textarea autoFocus aria-label="Edit message" value={text} onChange={(e) => setText(e.target.value)} className="field-sizing-content max-h-80 w-full resize-none bg-transparent text-[15px] pointer-coarse:text-base"
        onKeyDown={(e) => {
          if (e.key === 'Escape') { e.preventDefault(); onCancel() } // keeps Esc from stopping a reply
          if (e.key === 'Enter' && !e.shiftKey && !composing(e)) { e.preventDefault(); e.currentTarget.form!.requestSubmit() }
        }} />
      <div className="mt-3 flex items-center justify-end gap-2">
        <p className="mr-auto text-xs text-muted">Replies after this message will be replaced.</p>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button className="btn btn-primary" disabled={!text.trim()}>Send</button>
      </div>
    </form>
  )
}

const DOUBT = {
  unread: "This wasn't read. Send it again if you still want to.",
  unclear: 'Index may have received this. Check the chat before you send it again.',
}
const round = '!size-9 flex-none !p-0 pointer-coarse:!size-11'

interface Mention { name: string; agent?: Agent; note?: string }

/** The @mention being typed at the caret, and the names it could become. */
export function mentionAt<T extends { name: string }>(text: string, caret: number, members: T[]): { start: number; matches: T[] } | null {
  const found = /(?<![\p{L}\p{N}_])@([^@\n]*)$/u.exec(text.slice(0, caret))
  if (!found) return null
  const typed = found[1].toLowerCase()
  if (members.some((m) => typed.startsWith(`${m.name.toLowerCase()} `))) return null // already a whole name
  const matches = members.filter((m) => m.name.toLowerCase().startsWith(typed))
  return matches.length ? { start: found.index, matches } : null
}

const NONE: string[] = []

const YES = ['yes', 'y', 'yes please', 'yeah', 'yep', 'yup', 'ok', 'okay', 'k', 'sure', 'go ahead', 'do it', 'allow', 'allow it', 'approve', 'approved', '👍']
const NO = ['no', 'n', 'no thanks', 'no thank you', 'nope', "don't", 'dont', 'do not']

/** Whether a text is only a plain yes or no. */
export function answerIn(text: string): 'yes' | 'no' | null {
  const plain = text.toLowerCase().replace(/’/g, "'").replace(/[\s.,!]+/g, ' ').trim()
  return YES.includes(plain) ? 'yes' : NO.includes(plain) ? 'no' : null
}

function Composer({ quote, onUnquote, questions, onDecline, busy, ready, missing, warning, problem, members, skilled, placeholder, children, refused, doubt, onTookBack, onTyping, onSend, onStop }: {
  quote: { from: string | null; text: string } | null; onUnquote: () => void // the message this one answers
  busy: boolean; ready: boolean; missing: string | null; members: Agent[]; skilled: boolean; placeholder: string; children: React.ReactNode
  warning: string | null; problem: string | null // what sending does now, and why the last message wasn't sent
  refused: string[]; doubt: Session['doubt']; onTookBack: () => void
  questions: ToolRun[]; onDecline: (run: ToolRun) => Promise<boolean> // what waits for the user's yes or no
  onTyping: (typing: boolean) => void; onSend: (text: string) => Promise<boolean>; onStop: () => void
}) {
  const [text, setText] = useState(refused.join('\n\n'))
  const input = useRef<HTMLTextAreaElement>(null)
  const [caret, setCaret] = useState(0)
  const [at, setAt] = useState(0)
  const [tried, setTried] = useState(false) // to send without a model
  const [closed, setClosed] = useState<number | null>(null) // where the @ is whose list was closed with Esc
  const listId = useId()
  const [skills, setSkills] = useState<Skill[]>([])
  const wanted = skilled && text.includes('@')
  useEffect(() => { if (wanted) api.get<Skill[]>('/skills').then(setSkills, () => {}) }, [wanted])
  const mention = mentionAt<Mention>(text, caret, [
    ...(members.length ? [{ name: 'everyone', note: 'All members' }] : []),
    ...members.map((a) => ({ name: a.name, agent: a })),
    ...(skilled ? skills.map((s) => ({ name: s.name, note: 'Skill' })) : []),
  ])
  const options = mention && mention.start !== closed ? mention.matches : []
  const active = Math.min(at, options.length - 1)
  useEffect(() => { document.getElementById(`${listId}-${active}`)?.scrollIntoView({ block: 'nearest' }) }, [listId, active])
  const back = useRef(text) // the messages put back last
  /** Puts messages that weren't sent back, before what was typed since and after those put back earlier. Returns the text then. */
  const giveBack = (messages: string[]) => {
    let now = input.current?.value ?? ''
    for (const sent of messages) {
      if (`\n\n${now}\n\n`.includes(`\n\n${sent}\n\n`)) continue
      const earlier = back.current && now.startsWith(back.current) ? back.current : ''
      back.current = earlier ? `${earlier}\n\n${sent}` : sent
      now = earlier ? back.current + now.slice(earlier.length) : now.trim() ? `${sent}\n\n${now}` : sent
    }
    setText(now)
    return now
  }
  const [doubted, setDoubted] = useState<{ text: string; doubt: Session['doubt'] } | null>(null) // the text with that message in it, until it changes
  useLayoutEffect(() => { input.current!.setSelectionRange(text.length, text.length) }, []) // to go on typing there
  const typing = text.length > 0
  const answer = questions.length && !quote ? answerIn(text) : null // with a quote, it answers that message
  const says = answer === 'yes' ? `To allow this, ${questions.some((q) => q.connect) ? 'use the buttons' : 'press Yes'} above. Sending it as a message closes the question without allowing it.`
    : answer === 'no' && questions.length === 1 ? 'Sending this says No to the question above.' : null
  const asked = useRef(0) // when the question appeared
  const question = questions.at(-1)?.id
  useLayoutEffect(() => { asked.current = performance.now() }, [question])
  const note = text.trim() && (says ?? warning ?? (doubted?.text === text ? DOUBT[doubted.doubt!] : null))
  useEffect(() => onTyping(typing), [typing, onTyping])
  useEffect(() => { // it may have been sent from a page that is gone, so submit can't always do this
    if (!refused.length) return
    const next = giveBack(refused)
    if (doubt) setDoubted({ text: next, doubt })
    onTookBack()
  }, [refused])
  useEffect(() => {
    if (!busy) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !e.defaultPrevented && !document.querySelector('dialog[open]')) onStop() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, onStop])

  const submit = async (asMessage = false) => {
    if (text.trim()) setTried(!!missing)
    if (!text.trim() || !ready) return
    if (answer === 'yes' && !asMessage) return // only its button allows something, since a typed yes may be meant for another question
    const no = answer === 'no' && questions.length === 1 ? questions[0] : null
    if (no && tooSoon(asked.current)) return
    const sent = text
    setText('')
    setDoubted(null)
    setCaret(0)
    setClosed(null)
    if (!(await (no ? onDecline(no) : onSend(sent)))) giveBack([sent]) // nothing was saved
  }

  const pick = (chosen: Mention) => {
    const before = `${text.slice(0, mention!.start)}@${chosen.name} `
    flushSync(() => setText(before + text.slice(caret).replace(/^ /, '')))
    input.current!.setSelectionRange(before.length, before.length)
    setCaret(before.length)
    setAt(0)
  }

  /** Keys for the open @ list. Returns whether the key was used. */
  const onListKey = (e: React.KeyboardEvent) => {
    if (!options.length || composing(e)) return false
    if (e.key === 'ArrowDown') setAt((active + 1) % options.length)
    else if (e.key === 'ArrowUp') setAt((active - 1 + options.length) % options.length)
    else if ((e.key === 'Enter' || e.key === 'Tab') && !e.shiftKey) pick(options[active])
    else if (e.key === 'Escape') setClosed(mention!.start)
    else return false
    e.preventDefault() // also keeps Esc from stopping the reply
    return true
  }

  return (
    <form className="relative w-full rounded-[28px] border border-line bg-raised p-2 focus-within:border-muted" onSubmit={(e) => { e.preventDefault(); void submit() }}
      onClick={(e) => { if (e.target === e.currentTarget) input.current?.focus() }}>
      {options.length > 0 && (
        <div id={listId} role="listbox" aria-label="Mentions" className="appear absolute bottom-full left-4 z-20 mb-2 max-h-72 w-72 overflow-y-auto rounded-xl border border-line bg-raised p-1 shadow-xl">
          {options.map((o, i) => (
            <div key={`${o.note ?? ''}-${o.name}`} id={`${listId}-${i}`} role="option" aria-selected={i === active} aria-label={o.note ? `${o.name}, ${o.note}` : o.name}
              onPointerDown={(e) => e.preventDefault()} onPointerMove={() => setAt(i)} onClick={() => pick(o)}
              className={`flex cursor-pointer items-center gap-3 rounded-lg px-3 py-1.5 ${i === active ? 'bg-line outline-2 -outline-offset-2 outline-muted' : ''}`}>
              {o.agent ? <Avatar agent={o.agent} size={36} />
                : <span className="flex size-9 flex-none items-center justify-center text-muted">{o.note === 'Skill' ? <BookOpen size={16} /> : <Users size={16} />}</span>}
              <span className="min-w-0 flex-1 truncate">{o.name}</span>
              {o.note && <span className={`flex-none text-xs ${i === active ? '' : 'text-muted'}`}>{o.note}</span>}
            </div>
          ))}
        </div>
      )}
      {quote && (
        <div className="mx-4 mt-2 flex items-center gap-2 border-l-2 border-muted pl-3">
          <p id={`${listId}-quote`} className="rise min-w-0 flex-1">
            <span className="block truncate text-xs text-muted">Replying to {quote.from === null ? 'your message' : <bdi>{quote.from}</bdi>}</span>
            <span className="block truncate">{quote.text || 'No text'}</span>
          </p>
          <button type="button" className="icon-btn appear pointer-coarse:!size-11" aria-label="Don't reply to this message" title="Don't reply to this message (Esc)" onClick={() => { onUnquote(); input.current?.focus() }}><X size={14} /></button>
        </div>
      )}
      <textarea
        ref={input} id="composer" autoFocus rows={1} value={text} placeholder={placeholder} aria-label={placeholder} aria-describedby={[quote && `${listId}-quote`, note && `${listId}-note`].filter(Boolean).join(' ') || undefined}
        {...(skilled && {
          role: 'combobox', 'aria-autocomplete': 'list', 'aria-haspopup': 'listbox', 'aria-expanded': options.length > 0,
          'aria-controls': options.length ? listId : undefined, 'aria-activedescendant': options.length ? `${listId}-${active}` : undefined,
        })}
        onChange={(e) => {
          const { value, selectionStart } = e.target
          setText(value)
          setTried(false)
          setCaret(selectionStart)
          setAt(0)
          if (closed !== null && value[closed] !== '@') setClosed(null)
        }}
        onSelect={(e) => { const t = e.currentTarget; setCaret(t.selectionStart === t.selectionEnd ? t.selectionStart : 0) }}
        onBlur={() => setCaret(0)}
        className="field-sizing-content block max-h-[40vh] w-full resize-none bg-transparent px-4 pb-2 pt-3 text-[15px] pointer-coarse:text-base placeholder:text-muted"
        onKeyDown={(e) => {
          if (onListKey(e)) return
          if (e.key === 'Escape' && quote && !composing(e)) { e.preventDefault(); onUnquote() } // keeps Esc from stopping a reply
          if (e.key === 'Enter' && !e.shiftKey && !composing(e)) { e.preventDefault(); void submit() }
        }}
      />
      {tried && missing && <p role="alert" className="rise px-4 pb-2">{missing}.</p>}
      {problem && <p role="alert" className="rise break-words px-4 pb-2">{problem}</p>}
      {note && <p id={`${listId}-note`} role="status" className="rise px-4 pb-2 text-muted">{note}</p>}
      {answer === 'yes' && <button type="button" className="btn mb-2 ml-4 !h-8 pointer-coarse:!h-11" onClick={() => { void submit(true); input.current?.focus() }}>Send as a message instead</button>}
      <div className="flex items-center justify-end gap-2">
        {children}
        {busy && <button type="button" aria-label="Stop" title="Stop (Esc)" className={`btn press appear ${round}`}
          onClick={() => { onStop(); if (!matchMedia('(hover: none)').matches) input.current?.focus() }}><Square size={12} fill="currentColor" /></button>}
        <button aria-label="Send" title={missing ?? 'Send (Enter)'} className={`btn btn-primary press ${round}`} disabled={!(ready || missing) || !text.trim()}><ArrowUp size={18} /></button>
      </div>
    </form>
  )
}
