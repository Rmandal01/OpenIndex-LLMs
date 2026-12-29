import type { BodyName, FeelingName, HeadName } from 'visi-react'

export interface Provider { id: string; kind: 'openai' | 'anthropic'; name: string; base_url: string; local: boolean
  managed?: boolean // comes with this Index, so its user can't change it
  usage?: { used: number; limit: number; resets_at: string; reached: boolean } // today's requests. reached: also when another limit is
}
export type Preset = Pick<Provider, 'kind' | 'name' | 'base_url'> & { description?: string }
export interface Model { id: string; name: string }
export interface ModelChoice extends Model { provider_id: string }
export interface AgentDraft {
  name: string; instructions: string; head: HeadName; body: BodyName; hue: number; mood: FeelingName; pinned: boolean; group_name: string
  apps: string[] // ids of the apps it may use
  apps_off: string[] // ids of Google's apps that the user turned off for it. Those in neither list are for when it needs them
  provider_id: string | null; model: string // its model in group chats and background work; null means the chat's model
  label: string // a short line under its name
}
export interface Agent extends AgentDraft {
  id: string
  conversation_id: string | null // its latest conversation
  preview: string | null
  unread: boolean
  hidden: boolean
}
export interface Conversation {
  id: string; title: string; agent_id: string | null; pinned: 0 | 1; updated_at: string; unread: 0 | 1; hidden: 0 | 1
  agent_ids: string[] // the agents in a group chat, lead first; empty for other chats
  activity: 'working' | 'waiting' | null // waiting: a tool needs approval
  needs_you?: { run: string; name: string } | null // the latest run of a routine here whose question nobody answered
}
export interface Message {
  id: string
  role: 'user' | 'assistant'
  content: string
  status: 'complete' | 'stopped' | 'error'
  provider_name: string | null
  model: string | null
  input_tokens: number | null
  output_tokens: number | null
  tools: ToolRun[]
  agent_id: string | null // who wrote it, in a group chat
  agent_name: string | null
  source: 'user' | 'routine' | 'agent' // who a 'user' message came from
  source_name: string | null
  seq?: number // once it is saved
  reply_to_id?: string | null // the earlier message it answers
  chosen_model?: string | null; switch_reason?: 'limit' | 'busy' | null // only if another model than the chosen one wrote at least its end
}
/** Someone an email goes to. name: from the draft, so it proves nothing. ascii: the address with its domain as xn--, if it has other letters. misleading: the name is another address */
export interface Person { address: string; name?: string; ascii?: string; misleading?: boolean }
/** An email exactly as it would go out. text: gone once the question is answered. addresses: how many different ones. outside: the chat has read something that others may have written */
export interface Mail { from: string; from_name?: string; from_ascii?: string; from_misleading?: boolean; to: Person[]; cc: Person[]; bcc: Person[]; subject: string; text?: string; addresses: number; formatting_lost?: boolean; reply?: boolean; outside?: boolean; maybe_sent?: string }
/** Several steps of one kind. outcome: how each ended; missing if the reply was stopped while it ran. count: the emails of a conversation, whose newest is shown */
export interface Batch { do: 'archive' | 'mark_read' | 'rename' | 'move'; items: BatchItem[]; folder?: string }
export interface BatchItem { id: string; subject?: string; from?: string; date?: string; count?: number; file?: string; title?: string; outcome?: 'done' | 'failed' | 'not_done' }
/** One tool call made while writing a reply. `at` is where in the reply's text it happened. */
export interface ToolRun {
  id: string; app: string; tool: string; args: Record<string, unknown>; at: number
  name: string // what the model calls it; 'connect' when its app couldn't be reached
  status: 'waiting' | 'running' | 'done' | 'error' | 'denied' | 'stopped'; result: string
  skipped?: boolean // stopped before it ran, as the user wrote something new
  reason?: string // why it needs approval, from Auto review
  why?: string // why it needs approval, from Index itself
  for_reply?: boolean // allowing it also covers further changes to this document until the reply ends
  document?: { title: string; others: boolean } // that document; no title: unknown. others: other people may see it
  other_way?: boolean // not run, because Index told the agent a better way. Its status is 'error', but nothing went wrong
  alone?: boolean // it ran without a card, because the user lets agents work on their own
  also?: string[] // more apps that were turned on with the one that connect_app was called for
  memory?: { id: string; shared: boolean } // what `remember` saved, for every agent or only for itself. It may have been deleted since
  sign_in_needed?: boolean // it failed because the sign-in to `app_id` has ended. It stays so, even once the user has signed in again
  app_id?: string // with `alone`: the app was only loaded for this chat, not turned on for the agent
  made?: { id: string; kind: string } // what it created in a Google app: 'document', 'event' and so on
  routine?: RoutineAsked // the question about creating, changing or deleting one
  can_always_allow?: boolean // false: it asks every time. Missing in older chats
  google?: string // which of Google's own apps it is: 'drive', 'docs', 'sheets', 'slides', 'gmail' or 'calendar'
  ask?: string // the question that covers the whole call, with the names Index looked up for it, and effects one can't see
  names?: Record<string, unknown>; effects?: string[]
  warn?: string[] // what the general question warns about, by Index's own rules
  connect?: { name: string; agent: string; connected: boolean; always_allow?: string[]; google?: string[] } // asks to connect an app; always_allow: tools that already run without asking; google: the apps its sign-in at Google covers, if it needs one
  sign_in?: { id: string; url: string } // while a hosted Index waits for the user to sign in to that app
  detail?: string // why connecting it failed, for the user
  mail?: Mail // what send_draft asks to send
  batch?: Batch // the steps that one answer to this one counts for, itself first
  not_done?: string // why Index left this step out after the yes, as a key
  sent?: 'yes' | 'no' | 'maybe'; not_sent?: string; help?: string // how that ended, once the step is over; why not, as a key; and what the user can open then: 'drafts', 'sent' or 'enable_api'
}
export interface Memory { id: string; agent_id: string | null; content: string; created_at: string } // no agent: shared by all
export interface SkillDraft { name: string; description: string; instructions: string }
export interface Skill extends SkillDraft { id: string; updated_at: string }
export type Schedule = { every_minutes: number } | { time: string; days: number[] } // days: 0 is Monday
  | { date: string; time: string } | { time: string; month_day: number } // once; and each month, where -1 is the last day
export interface RoutineDraft { agent_id: string; name: string; task: string; schedule: Schedule; timezone: string
  apps: string[] | null // ids of the apps its runs may use. null, as in older ones: those that are on for the agent
}
export interface RoutineRun { id: string; status: 'running' | 'succeeded' | 'failed'; error: string | null; started_at: string; finished_at: string | null
  needs_you: boolean // it asked for the user's OK, and nobody has answered since
}
export interface Routine extends RoutineDraft { id: string; paused: boolean; next_run_at: string | null; runs: RoutineRun[] } // next_run_at: null once it is done; runs: newest first
/** A routine in a question about it. `kind` is which of Google's apps it is; `free`: what the page says of that app needs no yes; `always`: tools on "Always allow". */
export interface ShownRoutine extends Omit<RoutineDraft, 'agent_id' | 'apps'> {
  paused: boolean; next_run_at: string | null; apps: { name: string; kind: string | null; free: boolean; always: string[] }[] | null
}
export interface RoutineAsked { agent: string; before: ShownRoutine | null; after: ShownRoutine | null; outside: boolean; review: boolean; commands: boolean; awake: boolean }
export interface Rule { id: string; effect: 'allow' | 'ask'; content: string }
/** An MCP server. */
export interface App {
  id: string; name: string; transport: 'stdio' | 'http'; command: string; args: string[]; url: string
  auth: 'none' | 'token' | 'oauth'; always_allow: string[]
  state: 'connected' | 'idle' | 'error'; error?: string | null; sign_in_needed?: boolean; tools: { name: string; description: string }[]
}
export interface SearchHit { id: string; title: string; snippet: string }
export interface Settings {
  name: string; theme?: 'dark' | 'light'; last_model?: ModelChoice
  auto_review?: boolean // off unless turned on
  act_alone?: boolean // agents do harmless things in Google apps without asking; always sent, on unless changed, and off for friends and guests
  act_alone_locked?: boolean // friends and guests can't change it
  execution?: 'ask' | 'always' | 'never' // commands on this computer; 'ask' unless changed
  execution_locked?: boolean; providers_locked?: boolean // what the owner of this Index has decided for its user
  guest?: boolean // came by an open link, and can only chat: no apps, routines, commands or own providers
  timezone?: string; notifications?: boolean; primary_agent_id?: string | null
}

export type ChatEvent =
  | { type: 'snapshot'; messages: Message[]; pending?: Message[] } // first event of /watch: everything so far, with the reply being written last; pending: see 'queued'
  | { type: 'start'; id: string; user_id: string | null; provider_name: string; model: string; agent_id: string | null; agent_name: string | null }
  | { type: 'model'; model: string; chosen_model: string; switch_reason: 'limit' | 'busy' } // another model writes on; may come more than once
  | { type: 'delta'; text: string }
  | { type: 'tool'; run: ToolRun }
  | { type: 'done'; input_tokens: number | null; output_tokens: number | null; more: boolean } // more: another agent replies next
  | { type: 'queued'; message: Message } // written during the turn; the agent reads it after the step in progress
  | { type: 'user'; message: Message } // and now it has
  | { type: 'error'; message: string }

/** Whether this page comes from the hosted version's gateway. That signs the user in with a cookie, so there is no token here. */
export const hosted = typeof document !== 'undefined' && !!document.querySelector('meta[name="index-hosted"]')

// The launcher passes the access token in the URL fragment, which browsers never send to a server.
if (!hosted && typeof location !== 'undefined' && location.hash.length > 1) {
  sessionStorage.setItem('token', location.hash.slice(1))
  history.replaceState(null, '', location.pathname + location.search)
}

export const GONE = hosted ? "Can't reach Index. Check your internet connection." : 'Index has stopped running. Open it again from your computer.'
export const RESTARTED = 'Index was restarted. Open it again from your computer.'

/**
 * `restarted`: this page's token is no longer valid, and no newer one is stored. `back`: Index answers again after it didn't.
 * `waiting`: a hosted Index is waking up, or null once nothing waits for it.
 */
export const connection = { restarted: () => {}, back: () => {}, waiting: (_message: string | null) => {} }
let gone = false

// A hosted Index sleeps when unused. Only what the user does wakes it, not the polling of a forgotten tab.
const ACTIVE = 10_000 // longer than the time between two polls, so the next one wakes it
const PATIENCE = 180_000
let active = Date.now()
let waiting = 0
if (hosted) {
  const act = () => { if (!document.hidden) active = Date.now() }
  for (const event of ['pointerdown', 'keydown', 'focus']) window.addEventListener(event, act, true)
  document.addEventListener('visibilitychange', act)
}

async function call(
  method: string, path: string, body?: unknown, signal?: AbortSignal,
  wake = method !== 'GET' || Date.now() - active < ACTIVE, giveUp = Date.now() + PATIENCE,
): Promise<Response> {
  let res: Response
  // Each tab has its own token. The shared one is for tabs opened without any, such as from a bookmark.
  const token = hosted ? '' : sessionStorage.getItem('token') ?? localStorage.getItem('token') ?? ''
  try {
    res = await fetch(`/api${path}`, {
      method,
      signal,
      cache: 'no-store', // without it, Firefox can lose the answer to a /watch sent right after the page loads
      headers: { ...(hosted ? wake && { 'X-Index-Wake': '1' } : { 'X-Index-Token': token }), 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (e) {
    if (signal?.aborted) throw e
    gone = true
    throw new Error(GONE)
  }
  if (gone) {
    gone = false
    setTimeout(() => connection.back()) // after this answer is handled
  }
  if (res.ok && hosted) return res
  if (res.ok) {
    // Shared only once it has worked, so a link with a wrong token can't lock out other tabs.
    if (sessionStorage.getItem('token') !== token) sessionStorage.setItem('token', token)
    if (localStorage.getItem('token') !== token) localStorage.setItem('token', token)
    return res
  }
  const detail = await res.json().then((d) => d.detail, () => null)
  const pause = Number(res.headers.get('Retry-After'))
  if (hosted && res.status === 503 && pause && wake && Date.now() < giveUp) { // it was not carried out, so repeating is safe
    waiting++
    connection.waiting(detail)
    try {
      await new Promise((r) => setTimeout(r, pause * 1000))
      return await call(method, path, body, signal, wake, giveUp)
    } finally {
      if (!--waiting) connection.waiting(null)
    }
  }
  if (res.status === 401 && detail === 'Not authorized') { // a model provider's 401 says something else
    if (hosted) {
      location.assign('/login')
      return new Promise(() => {}) // the page is on its way out
    }
    const newer = localStorage.getItem('token')
    if (newer && newer !== token) {
      sessionStorage.setItem('token', newer)
      return call(method, path, body, signal)
    }
    connection.restarted()
    throw new Error(RESTARTED)
  }
  throw Object.assign(new Error(
    typeof detail === 'string' ? detail
    : Array.isArray(detail) ? `Check ${detail[0]?.loc?.at(-1)}: ${detail[0]?.msg}`
    : `Something went wrong (${res.status})`,
  ), { status: res.status })
}

export const api = {
  get: <T>(path: string): Promise<T> => call('GET', path).then((r) => r.json()),
  post: <T>(path: string, body: unknown): Promise<T> => call('POST', path, body).then((r) => r.json()),
  put: <T>(path: string, body: unknown): Promise<T> => call('PUT', path, body).then((r) => r.json()),
  patch: <T>(path: string, body: unknown): Promise<T> => call('PATCH', path, body).then((r) => r.json()),
  delete: <T = unknown>(path: string): Promise<T> => call('DELETE', path).then((r) => r.json().catch(() => null)),
}

/** Yields batches of complete JSON lines, however the network splits them. */
export async function* jsonLines<T>(stream: ReadableStream<Uint8Array>): AsyncGenerator<T[]> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read().catch(() => { gone = true; throw new Error(GONE) }) // the browser only says "network error"
    if (done) return
    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop()!
    const batch = lines.filter(Boolean).map((l) => JSON.parse(l) as T)
    if (batch.length) yield batch
  }
}

export async function chat(
  conversationId: string,
  body: { provider_id: string; model: string; content?: string; from_id?: string; seen: number; reply_to_id?: string },
  signal: AbortSignal,
) {
  const res = await call('POST', `/conversations/${conversationId}/chat`, body, signal)
  return jsonLines<ChatEvent>(res.body!)
}

/** Follows the turn running in a conversation, whoever started it. Fails when none is running. */
export async function watchTurn(conversationId: string, signal: AbortSignal) {
  const res = await call('GET', `/conversations/${conversationId}/watch`, undefined, signal)
  return jsonLines<ChatEvent>(res.body!)
}
