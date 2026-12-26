import type { BodyName, FeelingName, HeadName } from 'visi-react'

export interface Provider { id: string; kind: 'openai' | 'anthropic'; name: string; base_url: string; local: boolean }
export type Preset = Pick<Provider, 'kind' | 'name' | 'base_url'> & { description?: string }
export interface Model { id: string; name: string }
export interface ModelChoice extends Model { provider_id: string }
export interface AgentDraft {
  name: string; instructions: string; head: HeadName; body: BodyName; hue: number; mood: FeelingName; pinned: boolean; group_name: string
  apps: string[] // ids of the apps it may use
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
}
/** One tool call made while writing a reply. `at` is where in the reply's text it happened. */
export interface ToolRun {
  id: string; app: string; tool: string; args: Record<string, unknown>; at: number
  name: string // what the model calls it; 'connect' when its app couldn't be reached
  status: 'waiting' | 'running' | 'done' | 'error' | 'denied' | 'stopped'; result: string
  reason?: string // why it needs approval, from Auto review
}
export interface Memory { id: string; agent_id: string | null; content: string; created_at: string } // no agent: shared by all
export interface SkillDraft { name: string; description: string; instructions: string }
export interface Skill extends SkillDraft { id: string; updated_at: string }
export type Schedule = { every_minutes: number } | { time: string; days: number[] } // days: 0 is Monday
export interface RoutineDraft { agent_id: string; name: string; task: string; schedule: Schedule; timezone: string }
export interface RoutineRun { id: string; status: 'running' | 'succeeded' | 'failed'; error: string | null; started_at: string; finished_at: string | null }
export interface Routine extends RoutineDraft { id: string; paused: boolean; next_run_at: string; runs: RoutineRun[] } // runs: newest first
export interface Rule { id: string; effect: 'allow' | 'ask'; content: string }
/** An MCP server. */
export interface App {
  id: string; name: string; transport: 'stdio' | 'http'; command: string; args: string[]; url: string
  auth: 'none' | 'token' | 'oauth'; always_allow: string[]
  state: 'connected' | 'idle' | 'error'; error?: string | null; tools: { name: string; description: string }[]
}
export interface SearchHit { id: string; title: string; snippet: string }
export interface Settings {
  name: string; theme?: 'dark' | 'light'; last_model?: ModelChoice
  auto_review?: boolean // off unless turned on
  execution?: 'ask' | 'always' | 'never' // commands on this computer; 'ask' unless changed
  timezone?: string; notifications?: boolean; primary_agent_id?: string | null
}

export type ChatEvent =
  | { type: 'snapshot'; messages: Message[] } // first event of /watch: everything so far, with the reply being written last
  | { type: 'start'; id: string; user_id: string | null; provider_name: string; model: string; agent_id: string | null; agent_name: string | null }
  | { type: 'delta'; text: string }
  | { type: 'tool'; run: ToolRun }
  | { type: 'done'; input_tokens: number | null; output_tokens: number | null; more: boolean } // more: another agent replies next
  | { type: 'error'; message: string }

// The launcher passes the access token in the URL fragment, which browsers never send to a server.
if (typeof location !== 'undefined' && location.hash.length > 1) {
  sessionStorage.setItem('token', location.hash.slice(1))
  history.replaceState(null, '', location.pathname + location.search)
}

const GONE = 'Index has stopped running. Close this window and open it again.'

async function call(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<Response> {
  let res: Response
  try {
    res = await fetch(`/api${path}`, {
      method,
      signal,
      headers: { 'X-Index-Token': sessionStorage.getItem('token') ?? '', 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch (e) {
    if (signal?.aborted) throw e
    throw new Error(GONE)
  }
  if (res.ok) return res
  const detail = await res.json().then((d) => d.detail, () => null)
  throw new Error(
    typeof detail === 'string' ? detail
    : Array.isArray(detail) ? `Check ${detail[0]?.loc?.at(-1)}: ${detail[0]?.msg}`
    : `Something went wrong (${res.status})`,
  )
}

export const api = {
  get: <T>(path: string): Promise<T> => call('GET', path).then((r) => r.json()),
  post: <T>(path: string, body: unknown): Promise<T> => call('POST', path, body).then((r) => r.json()),
  put: <T>(path: string, body: unknown): Promise<T> => call('PUT', path, body).then((r) => r.json()),
  patch: <T>(path: string, body: unknown): Promise<T> => call('PATCH', path, body).then((r) => r.json()),
  delete: (path: string) => call('DELETE', path).then(() => undefined),
}

/** Yields batches of complete JSON lines, however the network splits them. */
export async function* jsonLines<T>(stream: ReadableStream<Uint8Array>): AsyncGenerator<T[]> {
  const reader = stream.getReader()
  const decoder = new TextDecoder()
  let buffer = ''
  for (;;) {
    const { done, value } = await reader.read().catch(() => { throw new Error(GONE) }) // the browser only says "network error"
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
  body: { provider_id: string; model: string; content?: string; from_id?: string; seen: number },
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
