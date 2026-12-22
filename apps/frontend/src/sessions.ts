import { useSyncExternalStore } from 'react'
import { api, chat, type Message, type ModelChoice, type ToolRun } from './api'

/** The live state of one conversation. Kept outside React so replies keep streaming while you look at another page. */
export interface Session {
  messages: Message[]
  phase: 'loading' | 'idle' | 'thinking' | 'speaking'
  error: string | null
}

const sessions = new Map<string, Session>()
const aborts = new Map<string, AbortController>()
const listeners = new Set<() => void>()
const EMPTY: Session = { messages: [], phase: 'loading', error: null }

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

export async function load(id: string) {
  if (sessions.has(id)) return
  set(id, EMPTY)
  try {
    const messages = await api.get<Message[]>(`/conversations/${id}/messages`)
    set(id, { messages, phase: 'idle' })
  } catch (e) {
    sessions.delete(id)
    set(id, { phase: 'idle', error: (e as Error).message })
  }
}

export const startEmpty = (id: string) => set(id, { messages: [], phase: 'idle' })
export const stop = (id: string) => aborts.get(id)?.abort()

export function forget(id: string) {
  stop(id)
  sessions.delete(id)
}

const message = (role: Message['role'], content: string): Message => ({
  id: crypto.randomUUID(), role, content, status: 'complete',
  provider_name: null, model: null, input_tokens: null, output_tokens: null, tools: [],
})

/**
 * Runs one turn: a new message, an edit (content and from), a regeneration (from), or a retry (neither).
 * Resolves to false if the turn was refused before anything was saved.
 */
export async function send(id: string, model: ModelChoice, turn: { content?: string; from?: string }): Promise<boolean> {
  const before = sessions.get(id)?.messages ?? []
  const at = turn.from ? before.findIndex((m) => m.id === turn.from) : -1
  let messages = at >= 0 ? before.slice(0, at) : before
  if (turn.content) messages = [...messages, message('user', turn.content)]
  // What is really saved if the model never answers. A regeneration only replaces the old reply once it has a new one.
  let fallback = turn.content ? messages : before
  let reply: Message | null = null
  let started = false

  const abort = new AbortController()
  aborts.set(id, abort)
  set(id, { messages, phase: 'thinking', error: null })
  const has = () => !!(reply?.content || reply?.tools.length)
  const show = () => set(id, { messages: has() ? [...messages, reply!] : messages, phase: reply?.content ? 'speaking' : 'thinking' })
  const finish = (error: string | null) =>
    set(id, { messages: has() ? [...messages, reply!] : started ? fallback : before, phase: 'idle', error })

  try {
    let finished = false
    for await (const batch of await chat(
      id, { provider_id: model.provider_id, model: model.id, content: turn.content, from_id: turn.from }, abort.signal,
    )) {
      for (const event of batch) {
        if (event.type === 'start') {
          started = true
          if (event.user_id) {
            messages = [...messages.slice(0, -1), { ...messages.at(-1)!, id: event.user_id }]
            fallback = messages
          }
          reply = { ...message('assistant', ''), id: event.id, provider_name: event.provider_name, model: event.model }
        } else if (event.type === 'delta') {
          reply = { ...reply!, content: reply!.content + event.text }
        } else if (event.type === 'tool') {
          const run = event.run
          const tools: ToolRun[] = reply!.tools.some((t) => t.id === run.id) ? reply!.tools.map((t) => (t.id === run.id ? run : t)) : [...reply!.tools, run]
          reply = { ...reply!, tools }
        } else if (event.type === 'done') {
          reply = { ...reply!, input_tokens: event.input_tokens, output_tokens: event.output_tokens }
          finished = true
          finish(null)
        } else {
          reply = { ...reply!, status: 'error' }
          finished = true
          finish(event.message)
        }
      }
      if (!finished) show()
    }
    if (!finished) throw new Error('The reply was cut off')
  } catch (e) {
    if (reply) reply = { ...reply, status: 'stopped' }
    if (abort.signal.aborted) started = true // the message was already on its way
    if (sessions.has(id)) finish(abort.signal.aborted ? null : (e as Error).message)
  } finally {
    if (aborts.get(id) === abort) aborts.delete(id)
  }
  return started
}
