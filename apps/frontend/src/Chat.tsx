import { ArrowUp, Download, Pencil, RotateCcw, Settings2, Square, SquarePen } from 'lucide-react'
import { memo, useEffect, useLayoutEffect, useRef, useState } from 'react'
import type { Agent, Message, ModelChoice, Provider } from './api'
import { Figure, type Activity } from './Figure'
import { download, toMarkdown } from './format'
import { ModelPicker, type ModelLists } from './ModelPicker'
import { load, stop, useSession } from './sessions'
import { ReplyBody } from './Tools'
import { CopyButton } from './ui'

type Turn = { content?: string; from?: string }

export function ChatPage({ id, title, inset, agent, agents, providers, models, model, onModel, onSend, onAgent, onEditAgent, onConnect }: {
  id: string | null
  title: string
  inset: boolean
  agent: Agent | null
  agents: Agent[]
  providers: Provider[]
  models: ModelLists
  model: ModelChoice | null
  onModel: (m: ModelChoice) => void
  onSend: (turn: Turn) => Promise<boolean>
  onAgent: (id: string | null) => void
  onEditAgent: (id: string) => void
  onConnect: () => void
}) {
  const session = useSession(id)
  const [typing, setTyping] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const busy = session?.phase === 'thinking' || session?.phase === 'speaking'
  const activity: Activity = session?.phase === 'thinking' ? 'thinking' : session?.phase === 'speaking' ? 'speaking' : typing ? 'listening' : 'idle'
  const error = session?.error ?? problem

  useEffect(() => { if (id) void load(id) }, [id])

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
      busy={busy} ready={!!model} placeholder={agent ? `Message ${agent.name}` : 'Ask anything'}
      onTyping={setTyping} onSend={(content) => submit({ content })} onStop={() => id && stop(id)}
    >
      <ModelPicker providers={providers} models={models} value={model} onChange={onModel} onConnect={onConnect} />
    </Composer>
  )

  if (!id) {
    return (
      <div className="flex flex-1 flex-col items-center overflow-y-auto px-6">
        <div className="flex w-full max-w-3xl flex-1 flex-col items-center justify-center pb-[12vh]">
          {agent ? (
            <>
              <div className="size-56"><Figure agent={agent} activity={activity} /></div>
              <h1 className="mb-8 mt-2 text-2xl font-semibold tracking-tight">{agent.name}</h1>
            </>
          ) : (
            <h1 className="mb-10 text-6xl font-semibold tracking-tighter">index</h1>
          )}
          {composer}
          {problem && <p role="alert" className="mt-4 text-muted">{problem}</p>}
          {agents.length > 0 && (
            <div className="mt-5 flex flex-wrap justify-center gap-2" role="group" aria-label="Chat with an agent">
              {agents.map((a) => (
                <button key={a.id} className={`btn ${a.id === agent?.id ? 'btn-primary' : ''}`} aria-pressed={a.id === agent?.id}
                  onClick={() => onAgent(a.id === agent?.id ? null : a.id)}>{a.name}</button>
              ))}
            </div>
          )}
        </div>
      </div>
    )
  }

  const messages = session!.messages
  return (
    <>
      <header className={`flex h-14 flex-none items-center gap-1 pr-3 ${inset ? 'pl-14' : 'pl-6'}`}>
        <h1 className="mr-auto truncate">{title}</h1>
        {agent && (
          <>
            <button className="icon-btn" aria-label={`New chat with ${agent.name}`} title={`New chat with ${agent.name}`} onClick={() => onAgent(agent.id)}><SquarePen size={16} /></button>
            <button className="icon-btn" aria-label={`Edit ${agent.name}`} title={`Edit ${agent.name}`} onClick={() => onEditAgent(agent.id)}><Settings2 size={16} /></button>
          </>
        )}
        <button className="icon-btn" aria-label="Export as Markdown" title="Export as Markdown" disabled={!messages.length || busy}
          onClick={() => download(`${title.replace(/[^\p{L}\p{N} _-]/gu, '').trim() || 'conversation'}.md`, toMarkdown(title, messages, agent?.name))}>
          <Download size={16} />
        </button>
      </header>
      <Transcript messages={messages} busy={busy} waiting={session!.phase === 'thinking' && !agent} canSend={!!model} onSend={submit}
        error={error} />
      <div className="flex-none px-6 pb-5">
        <div className="mx-auto max-w-3xl">
          {agent && (
            <div className="flex items-end gap-3 pl-4">
              <div className="size-24"><Figure agent={agent} activity={activity} failed={!!error} /></div>
              <p className="pb-3 text-muted" aria-live="polite">
                <span className="text-fg">{agent.name}</span>
                {activity === 'thinking' ? ' is thinking' : activity === 'speaking' ? ' is replying' : ''}
              </p>
            </div>
          )}
          {composer}
        </div>
      </div>
    </>
  )
}

function Transcript({ messages, busy, waiting, canSend, error, onSend }: {
  messages: Message[]; busy: boolean; waiting: boolean; canSend: boolean; error: string | null; onSend: (turn: Turn) => Promise<boolean>
}) {
  const box = useRef<HTMLDivElement>(null)
  const follow = useRef(true)
  const send = useRef(onSend)
  send.current = onSend
  const [stableSend] = useState(() => (turn: Turn) => {
    follow.current = true
    return send.current(turn)
  })
  const count = messages.length
  const lastRole = messages.at(-1)?.role

  useEffect(() => { if (lastRole === 'user') follow.current = true }, [count, lastRole])
  useLayoutEffect(() => {
    if (follow.current && box.current) box.current.scrollTop = box.current.scrollHeight
  })

  return (
    <div ref={box} className="min-h-0 flex-1 overflow-y-auto px-6"
      onScroll={(e) => { const b = e.currentTarget; follow.current = b.scrollHeight - b.scrollTop - b.clientHeight < 60 }}>
      <div className="mx-auto flex max-w-3xl flex-col gap-6 pb-8 pt-4">
        {messages.map((m, i) => (
          <MessageRow key={m.id} message={m} last={i === count - 1} idle={!busy} canSend={canSend} onSend={stableSend} />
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

const MessageRow = memo(function MessageRow({ message: m, last, idle, canSend, onSend }: {
  message: Message; last: boolean; idle: boolean; canSend: boolean; onSend: (turn: Turn) => Promise<boolean>
}) {
  const [editing, setEditing] = useState(false)
  const actions = 'flex h-7 items-center opacity-0 group-focus-within:opacity-100 group-hover:opacity-100'

  if (m.role === 'user') {
    if (editing) return <EditMessage message={m} onCancel={() => setEditing(false)} onSave={(content) => { setEditing(false); void onSend({ content, from: m.id }) }} />
    return (
      <div className="group flex flex-col items-end gap-1">
        <p className="max-w-[80%] whitespace-pre-wrap break-words rounded-3xl bg-line px-4 py-2.5 text-[15px]">{m.content}</p>
        <div className={actions}>
          <CopyButton text={m.content} />
          <button className="icon-btn" aria-label="Edit" title="Edit" disabled={!idle || !canSend} onClick={() => setEditing(true)}><Pencil size={14} /></button>
        </div>
      </div>
    )
  }

  const tokens = m.output_tokens != null && `${(m.input_tokens ?? 0).toLocaleString()} tokens in, ${m.output_tokens.toLocaleString()} out`
  return (
    <article className="group">
      <ReplyBody text={m.content} tools={m.tools ?? []} />
      {(idle || !last) && (
        <div className={`mt-2 ${last ? 'flex h-7 items-center' : actions}`}>
          <CopyButton text={m.content} />
          {last && <button className="icon-btn" aria-label="Regenerate" title="Regenerate" disabled={!canSend} onClick={() => onSend({ from: m.id })}><RotateCcw size={14} /></button>}
          <span className="ml-2 truncate text-xs text-muted" title={tokens || undefined}>
            {m.model}{m.status === 'stopped' && ', stopped'}{m.status === 'error' && ', incomplete'}
          </span>
        </div>
      )}
    </article>
  )
})

function EditMessage({ message, onCancel, onSave }: { message: Message; onCancel: () => void; onSave: (text: string) => void }) {
  const [text, setText] = useState(message.content)
  return (
    <form className="rounded-3xl border border-line bg-raised p-4" onSubmit={(e) => { e.preventDefault(); if (text.trim()) onSave(text) }}>
      <textarea autoFocus aria-label="Edit message" value={text} onChange={(e) => setText(e.target.value)} className="field-sizing-content max-h-80 w-full resize-none bg-transparent text-[15px]"
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel()
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); e.currentTarget.form!.requestSubmit() }
        }} />
      <div className="mt-3 flex items-center justify-end gap-2">
        <p className="mr-auto text-xs text-muted">Replies after this message will be replaced.</p>
        <button type="button" className="btn" onClick={onCancel}>Cancel</button>
        <button className="btn btn-primary" disabled={!text.trim()}>Send</button>
      </div>
    </form>
  )
}

function Composer({ busy, ready, placeholder, children, onTyping, onSend, onStop }: {
  busy: boolean; ready: boolean; placeholder: string; children: React.ReactNode
  onTyping: (typing: boolean) => void; onSend: (text: string) => Promise<boolean>; onStop: () => void
}) {
  const [text, setText] = useState('')
  const input = useRef<HTMLTextAreaElement>(null)
  const typing = text.length > 0
  useEffect(() => onTyping(typing), [typing, onTyping])
  useEffect(() => {
    if (!busy) return
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && !e.defaultPrevented) onStop() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, onStop])

  const submit = async () => {
    if (!text.trim() || busy || !ready) return
    const sent = text
    setText('')
    if (!(await onSend(sent))) setText((now) => now || sent) // nothing was saved, so give the message back
  }

  return (
    <form className="w-full rounded-[28px] border border-line bg-raised p-2 focus-within:border-muted" onSubmit={(e) => { e.preventDefault(); void submit() }}
      onClick={(e) => { if (e.target === e.currentTarget) input.current?.focus() }}>
      <textarea
        ref={input} autoFocus rows={1} value={text} onChange={(e) => setText(e.target.value)} placeholder={placeholder} aria-label={placeholder}
        className="field-sizing-content block max-h-[40vh] w-full resize-none bg-transparent px-4 pb-2 pt-3 text-[15px] placeholder:text-muted"
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void submit() }
        }}
      />
      <div className="flex items-center justify-end gap-2">
        {children}
        {busy ? (
          <button type="button" aria-label="Stop" title="Stop (Esc)" className="btn btn-primary !w-9 !p-0" onClick={onStop}><Square size={12} fill="currentColor" /></button>
        ) : (
          <button aria-label="Send" title={ready ? 'Send (Enter)' : 'Choose a model first'} className="btn btn-primary !w-9 !p-0" disabled={!ready || !text.trim()}><ArrowUp size={18} /></button>
        )}
      </div>
    </form>
  )
}
