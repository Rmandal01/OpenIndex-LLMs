import { useSyncExternalStore } from 'react'
import { api, chat, connection, GONE, watchTurn, type ChatEvent, type Message, type ModelChoice, type ToolRun } from './api'

/** The live state of one conversation. Kept outside React; only the open chat is streamed, see leave(). */
export interface Session {
  messages: Message[]
  phase: 'loading' | 'idle' | 'thinking' | 'speaking'
  error: string | null
  speaker: string | null // the id of the agent replying now, in a group chat
  refused: string | null // a message that wasn't saved, for the message box to take back
}

const sessions = new Map<string, Session>()
/** A turn this window is sending or watching. */
interface Following {
  abort: AbortController
  sent: boolean
  open: boolean // the server has answered: a sent message is saved
  left: boolean // the user went to another page before it opened
  away: boolean // the same, even if they came back since
  stopping: boolean // the user pressed Stop before it opened
  stopped: boolean // the user pressed Stop
}
const turns = new Map<string, Following>()
const listeners = new Set<() => void>()
let current: string | null = null // the open chat
let missed = false // its stream was dropped, or not opened, because the tab is hidden
const EMPTY: Session = { messages: [], phase: 'loading', error: null, speaker: null, refused: null }

function set(id: string, change: Partial<Session>) {
  sessions.set(id, { ...(sessions.get(id) ?? EMPTY), ...change })
  listeners.forEach((l) => l())
}

export function useSession(id: string | null): Session | null {
  return useSyncExternalStore(
    (l) => (listeners.add(l), () => void listeners.delete(l)),
    () => (id ? (sessions.get(id) ?? EMPTY) : null),
  )
}

let held = false
const hidden = () => typeof document !== 'undefined' && document.hidden && !held
/** Whether its request can be dropped. A sent message can't until the server has it; a watch that is never answered can. */
const droppable = (turn?: Following) => !!turn && (turn.open || !turn.sent)
const running = (id: string) => ['thinking', 'speaking'].includes(sessions.get(id)?.phase ?? '')

/** Fetches the saved messages, showing the ones already here meanwhile. A running turn is left alone. `lost`: its stream just ended early. */
export async function load(id: string, lost = false) {
  if (!lost && current !== id) {
    current = id
    missed = false
  }
  const turn = turns.get(id)
  if (turn) turn.left = false
  if (running(id)) return
  if (!sessions.has(id)) set(id, EMPTY)
  const shown = sessions.get(id)!
  const first = shown.phase === 'loading' // and stays so until the messages arrive, so a failure is tried again
  let messages: Message[]
  try {
    messages = await api.get<Message[]>(`/conversations/${id}/messages`)
  } catch (e) {
    if (sessions.get(id) === shown && (first || lost)) set(id, { error: (e as Error).message })
    return
  }
  if (sessions.get(id) !== shown) return // a turn started, or the chat was deleted, meanwhile
  set(id, { messages, phase: 'idle', ...(first && { error: null }) })
  const last = messages.at(-1)
  // It may still be being answered, or have failed while nobody followed it: the server knows why.
  if (!lost && !shown.error && (first || last?.role === 'user' || last?.status === 'error')) await watch(id)
}

/** The message box has taken the refused message back. */
export const tookBack = (id: string) => set(id, { refused: null })

export const startEmpty = (id: string) => set(id, { messages: [], phase: 'idle' })

/** Stops the turn, whether this window sent it or it runs in the background. */
export function stop(id: string) {
  const turn = turns.get(id)
  if (turn) turn.stopped = true
  if (turn?.sent && !turn.open) {
    turn.stopping = true
    return
  }
  api.post(`/conversations/${id}/stop`, {}).catch((e: Error) => { if (sessions.has(id)) set(id, { error: e.message }) })
}

/**
 * Stops following a chat that is no longer open; its turn goes on. Browsers allow about 6 connections to one address,
 * so a stream for every working agent would leave none for anything else.
 */
export function leave(id: string) {
  if (current === id) current = null
  const turn = turns.get(id)
  if (!turn) return
  if (droppable(turn)) forget(id)
  else turn.left = turn.away = true // the answer may still be a refusal
}

/** All tabs share those 6 connections, so a hidden one doesn't stream either. Its chat stays as it was until it is shown again. */
function pause(id: string) {
  missed = true
  turns.get(id)?.abort.abort()
  turns.delete(id)
}

/** Keeps the open chat streaming while this tab is hidden behind the sign-in tab it has just opened, which needs the address from there. */
export function hold(on: boolean) {
  held = on
  if (current && hidden() && droppable(turns.get(current))) pause(current)
}

async function resume(id: string) {
  await watch(id)
  if (turns.has(id) || current !== id || !running(id)) return
  set(id, { phase: 'idle', speaker: null }) // it ended meanwhile
  await load(id, true)
}

if (typeof document !== 'undefined') {
  document.addEventListener('visibilitychange', () => {
    if (!current) return
    if (hidden()) {
      if (droppable(turns.get(current))) pause(current)
    } else if (missed) {
      missed = false
      void resume(current)
    }
  })
}

/** Index answers again, so what it couldn't load can be. */
connection.back = async () => {
  const id = current
  if (!id || sessions.get(id)?.error !== GONE) return
  set(id, { error: null })
  await load(id)
  const now = sessions.get(id)
  if (current !== id || !now || now.error || running(id) || now.messages.at(-1)?.role !== 'user') return
  set(id, { error: 'Index stopped before it replied.' }) // which also offers to try again
}

export function forget(id: string) {
  turns.get(id)?.abort.abort()
  turns.delete(id)
  sessions.delete(id)
}

const message = (role: Message['role'], content: string): Message => ({
  id: crypto.randomUUID(), role, content, status: 'complete',
  provider_name: null, model: null, input_tokens: null, output_tokens: null, tools: [], agent_id: null, agent_name: null,
  source: 'user', source_name: null,
})

/**
 * Runs one turn: a new message, an edit (content and from), a regeneration (from), or a retry (neither).
 * In a group chat several agents may reply in turn, each in a message of its own.
 * Resolves to false if the turn was refused before anything was saved, or another one is running.
 */
export async function send(id: string, model: ModelChoice, turn: { content?: string; from?: string }): Promise<boolean> {
  if (running(id)) return false
  turns.get(id)?.abort.abort() // a watch that has found no turn yet
  const before = sessions.get(id)?.messages ?? []
  const at = turn.from ? before.findIndex((m) => m.id === turn.from) : -1
  let messages = at >= 0 ? before.slice(0, at) : before
  // The turn is refused if another one has arrived since, which it would delete unseen.
  const seen = before.slice(messages.length).filter((m) => m.source !== 'user').length
  if (turn.content) messages = [...messages, message('user', turn.content)]
  set(id, { messages, phase: 'thinking', error: null, speaker: null, refused: null })
  let mine: Following | undefined
  try {
    // If the model never answers, a regeneration keeps the old reply.
    await follow(id, true, messages, turn.content ? messages : before, (signal) => {
      mine = turns.get(id)
      return chat(id, { provider_id: model.provider_id, model: model.id, content: turn.content, from_id: turn.from, seen }, signal)
    })
    return true
  } catch (e) {
    // An edit goes back to its own form, unless that is gone too.
    const refused = (!turn.from || mine?.away) && turn.content || null
    if (sessions.has(id)) set(id, { messages: before, phase: 'idle', error: (e as Error).message, refused })
    return false
  }
}

/** Shows the turn in progress, if there is one, until it ends. Does nothing if this window already follows one. */
export async function watch(id: string): Promise<void> {
  if (turns.has(id)) return
  if (hidden()) {
    missed = true
    return
  }
  const shown = sessions.get(id)?.messages ?? []
  await follow(id, false, shown, shown, (signal) => watchTurn(id, signal)).catch(() => {}) // nothing is running
}

/**
 * Applies a turn's events to the session until it ends, or the user leaves the chat. Rejects if it couldn't be opened.
 * `fallback` is what is really saved if the model never answers. `again`: whether to reconnect if the connection drops.
 */
async function follow(
  id: string, sent: boolean, messages: Message[], fallback: Message[],
  open: (signal: AbortSignal) => Promise<AsyncIterable<ChatEvent[]>>, again = true,
): Promise<void> {
  let reply = null as Message | null // the one in progress; finished replies move to messages
  const turn: Following = { abort: new AbortController(), sent, open: false, left: false, away: false, stopping: false, stopped: false }
  turns.set(id, turn)
  const has = () => !!(reply?.content || reply?.tools.length)
  /** Whether the server saves it. A card about an app it couldn't reach doesn't make a reply. */
  const counts = () => !!(reply?.content || reply?.tools.some((t) => t.name !== 'connect'))
  const show = () => set(id, { messages: has() ? [...messages, reply!] : messages, phase: reply?.content ? 'speaking' : 'thinking' })
  const finish = (error: string | null) =>
    set(id, { messages: counts() ? [...messages, reply!] : fallback, phase: 'idle', error, speaker: null })

  let opened = 0
  try {
    const events = await open(turn.abort.signal)
    turn.open = true
    opened = Date.now()
    if (turn.stopping) stop(id)
    if (turn.left) leave(id)
    else if (hidden()) pause(id)
    let finished = false
    for await (const batch of events) {
      if (turns.get(id) !== turn) return
      for (const event of batch) {
        if (event.type === 'snapshot') {
          const last = event.messages.at(-1)
          reply = last?.role === 'assistant' && last.seq === undefined ? last : null // a saved one is finished
          fallback = messages = reply ? event.messages.slice(0, -1) : event.messages
          set(id, { error: null, speaker: reply?.agent_id ?? null })
        } else if (event.type === 'start') {
          if (event.user_id) {
            messages = [...messages.slice(0, -1), { ...messages.at(-1)!, id: event.user_id }]
            fallback = messages
          }
          reply = {
            ...message('assistant', ''), id: event.id, provider_name: event.provider_name, model: event.model,
            agent_id: event.agent_id, agent_name: event.agent_name,
          }
          set(id, { speaker: event.agent_id })
        } else if (event.type === 'delta') {
          reply = { ...reply!, content: reply!.content + event.text }
        } else if (event.type === 'tool') {
          const run = event.run
          const tools: ToolRun[] = reply!.tools.some((t) => t.id === run.id) ? reply!.tools.map((t) => (t.id === run.id ? run : t)) : [...reply!.tools, run]
          reply = { ...reply!, tools }
        } else if (event.type === 'done') {
          reply = { ...reply!, input_tokens: event.input_tokens, output_tokens: event.output_tokens }
          if (counts()) fallback = messages = [...messages, reply]
          reply = null
          if (!event.more) {
            finished = true
            finish(null)
          }
        } else {
          if (reply) reply = { ...reply, status: 'error' }
          finished = true
          finish(event.message)
        }
      }
      if (!finished) show()
    }
    if (finished) return
  } catch (e) {
    if (turns.get(id) !== turn) return
    if (!turn.open) throw e
  } finally {
    if (turns.get(id) === turn) turns.delete(id)
  }
  if (!sessions.has(id)) return
  // The turn was stopped, or only the connection was lost: a hosted Index ends each after some minutes. The server knows which.
  if (!turn.stopped && (again || Date.now() - opened > 5000)) {
    if (hidden()) return pause(id)
    try {
      return await follow(id, false, messages, fallback, (signal) => watchTurn(id, signal), false)
    } catch { /* nothing is running, or it can't be reached */ }
    if (!sessions.has(id)) return
  }
  if (reply) {
    const tools = reply.tools.map((t): ToolRun => (t.status === 'waiting' || t.status === 'running' ? { ...t, status: 'stopped' } : t))
    reply = { ...reply, status: 'stopped', tools }
  }
  finish(null)
  await load(id, true) // if the turn does go on, the next poll follows it
}
