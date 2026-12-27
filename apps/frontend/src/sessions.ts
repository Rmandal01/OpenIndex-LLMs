import { useSyncExternalStore } from 'react'
import { api, chat, connection, GONE, watchTurn, type ChatEvent, type Conversation, type Message, type ModelChoice, type ToolRun } from './api'

/** The live state of one conversation. Kept outside React; only the open chat is streamed, see leave(). */
export interface Session {
  messages: Message[]
  pending: Message[] // written during the turn and not read by the agent yet
  phase: 'loading' | 'idle' | 'thinking' | 'speaking'
  error: string | null
  speaker: string | null // the id of the agent replying now, in a group chat
  refused: string[] // messages that weren't saved, for the message box to take back
  doubt: 'unread' | 'unclear' | null // it wasn't simply refused: Index ended before the agent read it, or may have it after all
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
const savedAs = new Map<string, string>() // the id of a message sent from here, by the one it was saved with
/** What a message is called on the page, which stays the same once it is saved. */
export const keyOf = (id: string) => savedAs.get(id) ?? id
export const foundRunning = new Set<string>() // the ids of replies that had begun before this window followed them
const EMPTY: Session = { messages: [], pending: [], phase: 'loading', error: null, speaker: null, refused: [], doubt: null }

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
  const written = [...shown.messages.filter((m) => unread.has(m.id)), ...shown.pending]
  let working = false
  let messages: Message[]
  try {
    // Asked first: once nothing runs, all that will be saved is saved.
    if (written.length) working = !!(await api.get<Conversation[]>('/conversations')).find((c) => c.id === id)?.activity
    messages = await api.get<Message[]>(`/conversations/${id}/messages`)
  } catch (e) {
    if (sessions.get(id) === shown && (first || lost)) set(id, { error: (e as Error).message })
    return
  }
  if (sessions.get(id) !== shown) return // a turn started, or the chat was deleted, meanwhile
  messages.forEach((m) => accept(m.id, true))
  const unsaved = written.filter((m) => !messages.some((s) => s.id === m.id))
  const pending = unsaved.filter((m) => working || sending.has(m.id))
  // One that nobody had read is gone if Index was ended abruptly, so it goes back to the message box, if it was written here.
  const gone = unsaved.filter((m) => !pending.includes(m) && unread.delete(m.id)).map((m) => m.content)
  set(id, { messages, pending, phase: 'idle', ...(first && { error: null }), ...back(id, gone, 'unread') })
  const last = messages.at(-1)
  // It may still be being answered, or have failed while nobody followed it: the server knows why.
  if (!lost && !shown.error && (first || last?.role === 'user' || last?.status === 'error')) await watch(id)
}

/** Puts a text into the chat's message box. */
export const giveBack = (id: string, text: string) => set(id, back(id, [text]))

/** What to change to put these after the texts that the message box hasn't taken yet. */
function back(id: string, texts: string[], doubt: Session['doubt'] = null): Pick<Session, 'refused' | 'doubt'> {
  const s = sessions.get(id) ?? EMPTY
  return { refused: [...s.refused, ...texts], doubt: s.doubt === 'unclear' || !texts.length ? s.doubt : doubt ?? s.doubt }
}

/** The message box has taken the refused message back. */
export const tookBack = (id: string) => set(id, { refused: [], doubt: null })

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
  if (droppable(turn)) unfollow(id)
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

/** What is typed but not sent, by chat. All new chats share one, so it stays while you choose an agent. */
export const drafts = new Map<string, string>()

/** For a chat that is deleted. */
export function forget(id: string) {
  drafts.delete(id)
  unfollow(id)
}

function unfollow(id: string) {
  turns.get(id)?.abort.abort()
  turns.delete(id)
  sessions.delete(id)
}

/** Resolves once this holds, which is looked at after each change of a chat. */
const until = (holds: () => boolean) => new Promise<void>((resolve) => {
  const look = () => { if (holds()) { listeners.delete(look); resolve() } }
  listeners.add(look)
  look()
})

const unread = new Set<string>() // the ids of messages from here that the server only holds until the agent reads them
const sending = new Set<string>() // the ids of messages the server hasn't accepted yet

/** Notes that the server has a message, and whether it is saved. */
function accept(messageId: string, saved: boolean) {
  if (sending.delete(messageId)) unread.add(messageId)
  if (saved) unread.delete(messageId)
}

const handed = new Map<string, Promise<void>>() // the chats with messages on their way, until the last one has arrived or failed

/**
 * Hands a message to the turn that runs. If the answer gets lost, it asks again: the server counts the same id once.
 * Resolves to the error if there is no yes in the end.
 */
async function handOver(id: string, m: Message): Promise<(Error & { status?: number }) | null> {
  for (const pause of [500, 2000, null]) {
    let timer
    try {
      // One that is never answered must not hold up those behind it.
      const late = new Promise((_, reject) => { timer = setTimeout(() => reject(new Error(GONE)), 15000) })
      await Promise.race([api.post(`/conversations/${id}/messages`, { id: m.id, content: m.content, reply_to_id: m.reply_to_id ?? undefined }), late])
      return null
    } catch (e) {
      const { status } = e as { status?: number }
      if (pause === null || (status && status < 500)) return sending.has(m.id) ? e as Error : null
    } finally {
      clearTimeout(timer)
    }
    await new Promise((resolve) => setTimeout(resolve, pause))
    if (!sending.has(m.id)) return null // the turn, or the saved messages, had it meanwhile
  }
  return null
}

/**
 * Sends a message while a turn runs, for the agent to read after the step in progress. If the turn ends first, it starts
 * the next one. Resolves to false if it wasn't sent.
 * Messages go one after another: sent at once, they could arrive in another order. One that fails lets the next one go.
 */
async function interject(id: string, model: ModelChoice, content: string, replyTo?: string): Promise<boolean> {
  const m = message('user', content, replyTo)
  const pending = () => sessions.get(id)?.pending ?? []
  const drop = () => { if (sessions.has(id)) set(id, { pending: pending().filter((p) => p.id !== m.id) }) }
  sending.add(m.id)
  set(id, { pending: [...pending(), m] })
  const before = handed.get(id)
  let next = () => {}
  const mine = new Promise<void>((resolve) => { next = () => { resolve(); if (handed.get(id) === mine) handed.delete(id) } })
  handed.set(id, mine)
  try {
    await before
    // The chat may have been left meanwhile, or opened again, so only the server knows whether a turn runs.
    let asked = false
    for (;;) {
      await until(() => !running(id) || turns.get(id)?.open !== false) // the server may not know of the turn yet
      if (!running(id) && asked) break
      asked = true
      const error = await handOver(id, m)
      if (!error) {
        const late = sending.has(m.id) && !running(id) && pending().includes(m) // the turn ended before this answer came
        accept(m.id, false)
        if (late) {
          drop()
          set(id, { messages: [...sessions.get(id)!.messages, m] })
          await load(id, true)
        }
        return true
      }
      if (error.status !== 409) {
        drop()
        const doubt = !error.status || error.status >= 500 ? 'unclear' : null
        set(id, { ...back(id, [content], doubt), ...(!running(id) && { error: error.message }) })
        throw error
      }
      await until(() => !running(id)) // the turn has just ended
    }
    drop()
    const sent = begin(id, model, { content, replyTo })
    if (current !== id) leave(id)
    await until(() => !running(id) || turns.get(id)?.open !== false) // so the next message finds the turn
    next()
    return await sent
  } finally {
    sending.delete(m.id)
    next()
  }
}

const message = (role: Message['role'], content: string, reply_to_id: string | null = null): Message => ({
  id: crypto.randomUUID(), role, content, status: 'complete',
  provider_name: null, model: null, input_tokens: null, output_tokens: null, tools: [], agent_id: null, agent_name: null,
  source: 'user', source_name: null, reply_to_id,
})

/**
 * Runs one turn: a new message, an edit (content and from), a regeneration (from), or a retry (neither).
 * In a group chat several agents may reply in turn, each in a message of its own.
 * A new message goes to the turn that is running, if there is one.
 * Resolves to false if the turn was refused before anything was saved, or it can't start because another one is running.
 */
export async function send(id: string, model: ModelChoice, turn: { content?: string; from?: string; replyTo?: string }): Promise<boolean> {
  if (turn.content && !turn.from && (running(id) || handed.has(id))) return interject(id, model, turn.content, turn.replyTo)
  return !running(id) && begin(id, model, turn)
}

async function begin(id: string, model: ModelChoice, turn: { content?: string; from?: string; replyTo?: string }): Promise<boolean> {
  turns.get(id)?.abort.abort() // a watch that has found no turn yet
  const before = sessions.get(id)?.messages ?? []
  const at = turn.from ? before.findIndex((m) => m.id === turn.from) : -1
  let messages = at >= 0 ? before.slice(0, at) : before
  // The turn is refused if another one has arrived since, which it would delete unseen.
  const seen = before.slice(messages.length).filter((m) => m.source !== 'user').length
  if (turn.content) messages = [...messages, message('user', turn.content, turn.replyTo ?? before[at]?.reply_to_id)] // an edit answers what it did before
  set(id, { messages, phase: 'thinking', error: null, speaker: null })
  let mine: Following | undefined
  try {
    // If the model never answers, a regeneration keeps the old reply.
    await follow(id, true, messages, turn.content ? messages : before, (signal) => {
      mine = turns.get(id)
      return chat(id, { provider_id: model.provider_id, model: model.id, content: turn.content, from_id: turn.from, seen, reply_to_id: turn.replyTo }, signal)
    })
    return true
  } catch (e) {
    // An edit goes back to its own form, unless that is gone too.
    const refused = (!turn.from || mine?.away) && turn.content ? [turn.content] : []
    if (sessions.has(id)) set(id, { messages: before, phase: 'idle', error: (e as Error).message, ...back(id, refused) })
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
  const pending = () => sessions.get(id)?.pending ?? []
  const finish = (error: string | null) => {
    const accepted = pending().filter((m) => !sending.has(m.id)) // saved, though nobody read them
    const left = pending().filter((m) => sending.has(m.id))
    set(id, { messages: [...(counts() ? [...messages, reply!] : fallback), ...accepted], pending: left, phase: 'idle', error, speaker: null })
  }

  let opened = 0
  try {
    const events = await open(turn.abort.signal)
    turn.open = true
    if (sessions.has(id)) set(id, {}) // a message may be waiting for this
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
          if (reply) foundRunning.add(reply.id)
          fallback = messages = reply ? event.messages.slice(0, -1) : event.messages
          const accepted = event.pending ?? []
          event.messages.forEach((m) => accept(m.id, true))
          accepted.forEach((m) => accept(m.id, false))
          set(id, { error: null, speaker: reply?.agent_id ?? null, pending: [...accepted, ...pending().filter((m) => sending.has(m.id))] })
        } else if (event.type === 'start') {
          if (event.user_id) {
            savedAs.set(event.user_id, messages.at(-1)!.id)
            messages = [...messages.slice(0, -1), { ...messages.at(-1)!, id: event.user_id }]
            fallback = messages
          }
          reply = {
            ...message('assistant', ''), id: event.id, provider_name: event.provider_name, model: event.model,
            agent_id: event.agent_id, agent_name: event.agent_name,
          }
          set(id, { speaker: event.agent_id })
        } else if (event.type === 'model') {
          reply = { ...reply!, model: event.model, chosen_model: event.chosen_model, switch_reason: event.switch_reason }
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
        } else if (event.type === 'queued') {
          accept(event.message.id, false)
          if (!pending().some((m) => m.id === event.message.id)) set(id, { pending: [...pending(), event.message] })
        } else if (event.type === 'user') {
          fallback = messages = [...messages, event.message]
          accept(event.message.id, true)
          set(id, { pending: pending().filter((m) => m.id !== event.message.id) })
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
