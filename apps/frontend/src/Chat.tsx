import { ArrowUp, BookOpen, Bot, CalendarClock, Download, Info, Pencil, RotateCcw, Settings2, Square, SquarePen, Users } from 'lucide-react'
import { memo, useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { flushSync } from 'react-dom'
import { api, type Agent, type Conversation, type Message, type ModelChoice, type Provider, type Skill } from './api'
import { Avatar } from './Avatar'
import { Details } from './Details'
import { Figure, INDEX, type Activity } from './Figure'
import { download, reveal, toMarkdown } from './format'
import { ModelPicker, type ModelLists } from './ModelPicker'
import { load, stop, tookBack, useSession, watch, type Session } from './sessions'
import { Behind, doing as doingNow, leftOpen, ReplyBody } from './Tools'
import { CopyButton } from './ui'

type Turn = { content?: string; from?: string }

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

function ChatView({ id, conversation, title, inset, agent, agents, members, providers, models, model, details, onDetails, onModel, onSend, onAgent, onEditAgent, onEditGroup, onConnect }: ChatProps & {
  details: boolean; onDetails: () => void
}) {
  const session = useSession(id)
  const [typing, setTyping] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const busy = session?.phase === 'thinking' || session?.phase === 'speaking'
  const tools = busy ? session?.messages.at(-1)?.tools : undefined
  const approval = tools?.find((t) => t.status === 'waiting')
  const signingIn = tools?.some((t) => t.connect && t.status === 'running')
  const activity: Activity = approval ? 'waiting' : session?.phase === 'thinking' ? 'thinking' : session?.phase === 'speaking' ? 'speaking' : typing ? 'listening' : 'idle'
  const error = session?.error ?? problem
  const group = members.length > 0
  const [replied, setReplied] = useState(false)
  useEffect(() => { if (busy) setReplied(true) }, [busy])
  const speaker = group && busy ? agents.find((a) => a.id === session?.speaker) : undefined

  const { activity: working, updated_at, unread } = conversation ?? {}
  // A short background turn can start and finish between two polls, so any change loads the messages again.
  useEffect(() => { if (id) void load(id) }, [id, working, updated_at, unread])
  // Follows a turn started elsewhere, such as by a routine. Every poll asks again, so the next turn is followed too.
  useEffect(() => { if (id && conversation?.activity) void watch(id) }, [id, conversation])

  const submit = async (turn: Turn) => {
    setProblem(null)
    try {
      return await onSend(turn)
    } catch (e) {
      setProblem((e as Error).message)
      return false
    }
  }

  const composer = (
    <Composer
      busy={busy} ready={!!model && session?.phase !== 'loading'} missing={model ? null : providers.length ? 'Choose a model first' : 'Connect a provider first'} members={members} skilled={!!agent || group} placeholder={agent ? `Message ${agent.name}` : group ? 'Message the group, or type @ to pick who answers' : 'Ask anything'}
      warning={approval ? 'Sending this closes the open request without running it.' : signingIn ? 'Sending this cancels the open sign-in.' : null} problem={busy ? problem : null}
      refused={session?.refused ?? NONE} doubt={session?.doubt ?? null} onTookBack={() => tookBack(id!)}
      onTyping={setTyping} onSend={(content) => submit({ content })} onStop={() => id && stop(id)}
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
  const step = tools?.findLast((t) => t.status === 'running' && !t.connect)
  const doing = !approval && step ? ` is ${doingNow(step)}` : { idle: '', listening: '', thinking: ' is thinking', speaking: ' is replying', waiting: ' is waiting for you' }[activity]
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
      <Transcript messages={messages} pending={pending} agents={agents} self={group ? null : agent ?? INDEX} busy={busy} waiting={group && session!.phase === 'thinking' && !speaker} canSend={!!model} onSend={submit}
        error={error} />
      {/* The card itself appears inside a long reply, so its question is also spoken from here. */}
      <p role="alert" className="sr-only">
        {approval?.connect ? `${approval.connect.agent} asks to connect ${approval.connect.name}. The buttons are just before the message box.`
          : approval && `${approval.app}: ${reveal(approval.tool)} needs your approval. The buttons are just before the message box.${approval.reason ? ` Auto review: ${reveal(approval.reason)}` : ''}${approval.why ? ` ${reveal(approval.why)}` : ''}`}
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
                {speaker && <><span className="text-fg">{speaker.name}</span><Doing key={speaker.id} now={doing} atOnce={!!approval} /></>}
              </p>
            </div>
          ) : (
            <div className="flex items-end gap-3 pl-4">
              <div className={figure}><Figure agent={agent ?? INDEX} activity={activity} failed={!!error} /></div>
              <p className="min-w-0 pb-3 text-muted" aria-live="polite"><span className="text-fg">{(agent ?? INDEX).name}</span><Doing now={doing} atOnce={!!approval} /></p>
            </div>
          )}
          {composer}
        </div>
      </div>
    </>
  )
}

type Author = Pick<Agent, 'name' | 'head' | 'body' | 'hue' | 'mood'>

/** What the agent does now. Steps can take a moment each, so one stays for a second, to be read and read aloud. A question comes at once. */
function Doing({ now, atOnce }: { now: string; atOnce: boolean }) {
  const [shown, setShown] = useState(now)
  const until = useRef(0)
  const direct = atOnce || !now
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

function Transcript({ messages, pending, agents, self, busy, waiting, canSend, error, onSend }: {
  messages: Message[]; pending: Message[]; agents: Agent[]; self: Author | null; busy: boolean; waiting: boolean; canSend: boolean; error: string | null; onSend: (turn: Turn) => Promise<boolean>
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
  const count = messages.length
  const lastRole = messages.at(-1)?.role

  useEffect(() => { if (lastRole === 'user') follow.current = true }, [count, lastRole])
  const unread = useRef(0)
  useLayoutEffect(() => {
    if (pending.length > unread.current) follow.current = true // what was just sent is shown
    unread.current = pending.length
    if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight
  })

  return (
    <div ref={box} className="min-h-0 flex-1 overflow-y-auto px-6"
      // Safari forgets a wheel movement if the reply grows before the page has scrolled, so that alone also stops following.
      onWheel={(e) => { if (e.deltaY < 0 && e.currentTarget.scrollTop > 0) follow.current = false }}
      onScroll={(e) => {
        const b = e.currentTarget
        follow.current = b.scrollHeight - b.scrollTop - b.clientHeight < (b.scrollTop < top.current ? 1 : 60) // even a small step up counts
        top.current = b.scrollTop
      }}>
      <div className="mx-auto flex max-w-3xl flex-col gap-6 pb-8 pt-4">
        {[...messages, ...pending].map((m, i) => (
          <MessageRow key={m.id} message={m} author={self ?? agents.find((a) => a.id === m.agent_id)} last={i === count - 1} unread={i >= count} idle={!busy} canSend={canSend} onSend={stableSend} draft={drafts[m.id]} onDraft={setDraft} />
        ))}
        {waiting && <p className="waiting text-muted" role="status">Thinking</p>}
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

const MessageRow = memo(function MessageRow({ message: m, author, last, unread, idle, canSend, onSend, draft, onDraft }: {
  message: Message; author?: Author; last: boolean; unread: boolean; idle: boolean; canSend: boolean; onSend: (turn: Turn) => Promise<boolean>
  draft?: string; onDraft: (id: string, text?: string) => void
}) {
  const edit = useRef<HTMLButtonElement>(null)
  const [behind, setBehind] = useState(false)
  const behindId = useId()
  const actions = 'flex h-7 items-center pointer-coarse:h-11 opacity-0 group-focus-within:opacity-100 group-hover:opacity-100 [@media(hover:none)]:opacity-100'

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
        <div className={actions}><CopyButton text={m.content} /></div>
      </article>
    )
  }

  if (m.role === 'user') {
    const save = async (content: string) => {
      onDraft(m.id)
      if (!(await onSend({ content, from: m.id }))) onDraft(m.id, content) // refused, so nothing typed is lost
    }
    if (draft !== undefined) return <EditMessage draft={draft} onCancel={() => { flushSync(() => onDraft(m.id)); edit.current?.focus() }} onSave={save} />
    return (
      <div className="group flex flex-col items-end gap-1">
        <p className="max-w-[80%] whitespace-pre-wrap break-words rounded-3xl bg-line px-4 py-2.5 text-[15px]">{m.content}</p>
        {unread && <p className="mr-4 text-xs text-muted">Not read yet</p>}
        <div className={actions}>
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
      <ReplyBody text={m.content} tools={m.tools ?? []} finished={idle || !last} />
      {(idle || !last) && (
        <div className={`mt-2 ${last || behind || open || m.status !== 'complete' ? 'flex h-7 items-center pointer-coarse:h-11' : actions}`}>
          {m.content.trim() && <CopyButton text={m.content} />}
          {last && <button className="icon-btn" aria-label="Regenerate" title="Regenerate" disabled={!canSend} onClick={() => onSend({ from: m.id })}><RotateCcw size={14} /></button>}
          <button className="icon-btn" aria-label="Details of this reply" title="Details" aria-expanded={behind} aria-controls={behindId} onClick={() => setBehind(!behind)}><Info size={14} /></button>
          <span className="ml-2 text-xs text-muted">{[m.status === 'stopped' ? 'Stopped' : m.status === 'error' && 'Incomplete', open].filter(Boolean).join(', ')}</span>
        </div>
      )}
      {behind && (idle || !last) && <Behind id={behindId} tools={m.tools ?? []} model={`${m.model ?? ''}${tokens || ''}`} />}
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

function Composer({ busy, ready, missing, warning, problem, members, skilled, placeholder, children, refused, doubt, onTookBack, onTyping, onSend, onStop }: {
  busy: boolean; ready: boolean; missing: string | null; members: Agent[]; skilled: boolean; placeholder: string; children: React.ReactNode
  warning: string | null; problem: string | null // what sending does now, and why the last message wasn't sent
  refused: string[]; doubt: Session['doubt']; onTookBack: () => void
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
  const note = text.trim() && (warning ?? (doubted?.text === text ? DOUBT[doubted.doubt!] : null))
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

  const submit = async () => {
    if (text.trim()) setTried(!!missing)
    if (!text.trim() || !ready) return
    const sent = text
    setText('')
    setDoubted(null)
    setCaret(0)
    setClosed(null)
    if (!(await onSend(sent))) giveBack([sent]) // nothing was saved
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
        <div id={listId} role="listbox" aria-label="Mentions" className="absolute bottom-full left-4 z-20 mb-2 max-h-72 w-72 overflow-y-auto rounded-xl border border-line bg-raised p-1 shadow-xl">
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
      <textarea
        ref={input} id="composer" autoFocus rows={1} value={text} placeholder={placeholder} aria-label={placeholder} aria-describedby={note ? `${listId}-note` : undefined}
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
          if (e.key === 'Enter' && !e.shiftKey && !composing(e)) { e.preventDefault(); void submit() }
        }}
      />
      {tried && missing && <p role="alert" className="px-4 pb-2">{missing}.</p>}
      {problem && <p role="alert" className="break-words px-4 pb-2">{problem}</p>}
      {note && <p id={`${listId}-note`} role="status" className="px-4 pb-2 text-muted">{note}</p>}
      <div className="flex items-center justify-end gap-2">
        {children}
        {busy && <button type="button" aria-label="Stop" title="Stop (Esc)" className={`btn ${round}`}
          onClick={() => { onStop(); if (!matchMedia('(hover: none)').matches) input.current?.focus() }}><Square size={12} fill="currentColor" /></button>}
        <button aria-label="Send" title={missing ?? 'Send (Enter)'} className={`btn btn-primary ${round}`} disabled={!(ready || missing) || !text.trim()}><ArrowUp size={18} /></button>
      </div>
    </form>
  )
}
