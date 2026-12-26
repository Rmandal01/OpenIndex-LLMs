import { afterEach, expect, test, vi } from 'vitest'
import { api, chat, jsonLines, watchTurn, type Agent, type ChatEvent, type Conversation, type Message } from './api'
import { groupByDate, normalizeMath, scheduleText, toMarkdown } from './format'
import { notify } from './notify'
import { forget, leave, load, send, startEmpty, stop, tookBack, useSession, watch } from './sessions'

vi.mock('./api', async (original) => ({ ...(await original<typeof import('./api')>()), chat: vi.fn(), watchTurn: vi.fn() }))
// Lets useSession be read outside a component.
vi.mock('react', async (original) => ({ ...(await original<typeof import('react')>()), useSyncExternalStore: (_: unknown, get: () => unknown) => get() }))

test('JSON lines survive any network split, including inside a character', async () => {
  const bytes = new TextEncoder().encode('{"t":"né"}\n{"t":"b"}\n')
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      for (const b of bytes) c.enqueue(new Uint8Array([b]))
      c.close()
    },
  })
  const out: unknown[] = []
  for await (const batch of jsonLines(stream)) out.push(...batch)
  expect(out).toEqual([{ t: 'né' }, { t: 'b' }])
})

test('a connection lost midway says that Index has stopped', async () => {
  const stream = new ReadableStream<Uint8Array>({ pull: (c) => c.error(new TypeError('network error')) })
  await expect(jsonLines(stream).next()).rejects.toThrow('Index has stopped running')
})

test('math is normalized but prices and code are not', () => {
  expect(normalizeMath('so \\(x^2\\) and $y$')).toBe('so $$x^2$$ and $$y$$')
  expect(normalizeMath('\\[a\\]')).toBe('\n$$\na\n$$\n')
  for (const same of ['costs $5 or $10', '`$x$` stays', '```\n\\(x\\)\n```', '$$z$$']) expect(normalizeMath(same)).toBe(same)
})

test('conversations are grouped by day, pinned first', () => {
  const c = (id: string, updated_at: string, pinned: 0 | 1 = 0): Conversation => ({ id, title: id, agent_id: null, pinned, updated_at, unread: 0, hidden: 0, agent_ids: [], activity: null })
  const now = new Date(2026, 5, 10, 12)
  const iso = (d: number) => new Date(2026, 5, d, 9).toISOString()
  const groups = groupByDate([c('p', iso(1), 1), c('a', iso(10)), c('b', iso(9)), c('w', iso(5))], now)
  expect(groups.map(([label, items]) => [label, items[0].id])).toEqual([
    ['Pinned', 'p'], ['Today', 'a'], ['Yesterday', 'b'], ['Last 7 days', 'w'],
  ])
})

import { splitCommand } from './AppsTab'

test('command lines split on spaces, keeping quoted parts and Windows paths whole', () => {
  expect(splitCommand('npx -y server "C:\\My folder" D:\\data')).toEqual(['npx', '-y', 'server', 'C:\\My folder', 'D:\\data'])
})

const MODEL = { provider_id: 'p', id: 'm', name: 'M' }
const start = (id: string, agent: string | null = null, user_id: string | null = null): ChatEvent =>
  ({ type: 'start', id, user_id, provider_name: 'P', model: 'm', agent_id: agent, agent_name: agent && agent.toUpperCase() })
const delta = (text: string): ChatEvent => ({ type: 'delta', text })
const done = (more = false): ChatEvent => ({ type: 'done', input_tokens: 1, output_tokens: 2, more })
const session = (id: string) => useSession(id)!
afterEach(() => void vi.restoreAllMocks())
/** What the server answers besides the stream: a stop, and the messages it saved. */
const server = (messages: () => Message[]) => {
  const post = vi.spyOn(api, 'post').mockResolvedValue(null)
  const get = vi.spyOn(api, 'get').mockImplementation(async () => messages() as never)
  return { post, get }
}
const replies = (id: string) => session(id).messages.map((m) => [m.id, m.content, m.status])

/** Makes the next turn stream these batches. A function runs between batches, once the ones before it have been handled. */
function stream(...steps: (ChatEvent[] | (() => void))[]) {
  vi.mocked(chat).mockImplementationOnce(async (_id, _body, signal) => play(steps, signal))
}

async function* play(steps: (ChatEvent[] | (() => void))[], signal: AbortSignal) {
  for (const step of steps) {
    if (typeof step === 'function') step()
    else yield step
    signal.throwIfAborted()
  }
}

test('a single reply streams, finishes and keeps the saved ids', async () => {
  startEmpty('one')
  const seen: unknown[] = []
  const look = () => seen.push([session('one').phase, session('one').speaker])
  stream([start('r1', null, 'u1')], look, [delta('Hel')], look, [delta('lo'), done()])
  expect(await send('one', MODEL, { content: 'Hi' })).toBe(true)
  expect(seen).toEqual([['thinking', null], ['speaking', null]])
  expect(replies('one')).toEqual([['u1', 'Hi', 'complete'], ['r1', 'Hello', 'complete']])
  expect(session('one')).toMatchObject({ phase: 'idle', error: null, speaker: null })
  expect(session('one').messages[1]).toMatchObject({ model: 'm', input_tokens: 1, output_tokens: 2, agent_id: null })

  // A regeneration that fails before writing anything keeps the old reply.
  stream([start('r2'), { type: 'error', message: 'No' }])
  await send('one', MODEL, { from: 'r1' })
  expect(replies('one')).toEqual([['u1', 'Hi', 'complete'], ['r1', 'Hello', 'complete']])
  expect(session('one').error).toBe('No')

  // A refused turn leaves everything as it was.
  vi.mocked(chat).mockRejectedValueOnce(new Error('Refused'))
  expect(await send('one', MODEL, { content: 'More' })).toBe(false)
  expect(session('one').messages).toHaveLength(2)
})

test('two agents reply in one stream', async () => {
  startEmpty('two')
  const seen: unknown[] = []
  const look = () => seen.push([session('two').phase, session('two').speaker, session('two').messages.length])
  stream([start('r1', 'ada', 'u1'), delta('First')], look, [done(true)], look, [start('r2', 'bo')], look, [delta('Second')], look, [done()])
  await send('two', MODEL, { content: 'Hi' })
  expect(seen).toEqual([['speaking', 'ada', 2], ['thinking', 'ada', 2], ['thinking', 'bo', 2], ['speaking', 'bo', 3]])
  expect(replies('two')).toEqual([['u1', 'Hi', 'complete'], ['r1', 'First', 'complete'], ['r2', 'Second', 'complete']])
  expect(session('two').messages.map((m) => m.agent_name)).toEqual([null, 'ADA', 'BO'])
  expect(session('two')).toMatchObject({ phase: 'idle', error: null, speaker: null })
})

test('an error after a finished reply does not mark that reply as failed', async () => {
  startEmpty('cap')
  stream([start('r1', 'ada', 'u1'), delta('First'), done(true)], [{ type: 'error', message: 'Stopped after 8' }])
  await send('cap', MODEL, { content: 'Hi' })
  expect(replies('cap')).toEqual([['u1', 'Hi', 'complete'], ['r1', 'First', 'complete']])
  expect(session('cap')).toMatchObject({ phase: 'idle', error: 'Stopped after 8', speaker: null })
})

test('stopping marks only the reply in progress', async () => {
  startEmpty('stop')
  server(() => session('stop').messages) // what the window worked out is what gets checked
  stream([start('r1', 'ada', 'u1'), delta('First'), done(true), start('r2', 'bo'), delta('Sec')], () => stop('stop'))
  await send('stop', MODEL, { content: 'Hi' })
  expect(replies('stop')).toEqual([['u1', 'Hi', 'complete'], ['r1', 'First', 'complete'], ['r2', 'Sec', 'stopped']])
  expect(session('stop')).toMatchObject({ phase: 'idle', error: null, speaker: null })

  // Regenerating, then stopping before the second agent writes: the new first reply has replaced the old one.
  stream([start('r3', 'bo'), delta('Again'), done(true), start('r4', 'ada')], () => stop('stop'))
  await send('stop', MODEL, { from: 'r2' })
  expect(replies('stop')).toEqual([['u1', 'Hi', 'complete'], ['r1', 'First', 'complete'], ['r3', 'Again', 'complete']])
})

test('stopping a reply closes its approval card', async () => {
  startEmpty('card')
  server(() => session('card').messages)
  const run = (id: string, status: 'waiting' | 'done'): ChatEvent => ({ type: 'tool', run: { id, app: 'Index', tool: 'run_command', name: 'run_command', args: {}, at: 0, status, result: '' } })
  stream([start('r1', null, 'u1'), run('t1', 'done'), run('t2', 'waiting')], () => stop('card'))
  await send('card', MODEL, { content: 'Hi' })
  expect(session('card').messages[1].tools.map((t) => t.status)).toEqual(['done', 'stopped'])
})

test('exported replies are headed by the agent that wrote them', () => {
  const m = (agent_name: string | null) => ({ role: 'assistant', content: 'x', model: 'm', agent_name }) as Message
  expect(toMarkdown('T', [m('Ada'), m(null)])).toBe('# T\n\n**Ada**\n\nx\n\n**m**\n\nx\n')
})

const saved = (id: string, role: Message['role'], content: string, status: Message['status'] = 'complete'): Message => ({
  id, role, content, status, provider_name: null, model: null, input_tokens: null, output_tokens: null, tools: [],
  agent_id: role === 'user' ? null : 'ada', agent_name: null, source: 'user', source_name: null,
})
test('an edit says how many messages from routines and agents it knowingly replaces', async () => {
  vi.spyOn(api, 'get').mockResolvedValue([saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Ok'), { ...saved('n1', 'user', 'News'), source: 'routine' }])
  await load('edit')
  vi.mocked(chat).mockRejectedValue(new Error('Refused'))
  await send('edit', MODEL, { content: 'Gone', from: 'u1' })
  expect(vi.mocked(chat).mock.lastCall![1]).toMatchObject({ from_id: 'u1', seen: 1 })
  await send('edit', MODEL, { content: 'More' })
  expect(vi.mocked(chat).mock.lastCall![1]).toMatchObject({ seen: 0 })
  vi.mocked(chat).mockReset()
})

const background = (...steps: (ChatEvent[] | (() => void))[]) =>
  vi.mocked(watchTurn).mockImplementationOnce(async (_id, signal) => play(steps, signal))

test('watching continues a background turn from its snapshot', async () => {
  const seen: unknown[] = []
  const get = vi.spyOn(api, 'get').mockResolvedValue([saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hello')])
  vi.mocked(watchTurn).mockClear()
  background(
    [{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hel')] }],
    () => {
      seen.push([session('bg').phase, session('bg').speaker, session('bg').messages.length])
      void watch('bg') // polled again
      void send('bg', MODEL, { content: 'Hi' }).then((ok) => seen.push(ok))
      void load('bg')
    },
    [delta('lo'), done()],
  )
  await watch('bg')
  expect(seen).toEqual([['speaking', 'ada', 2], false])
  expect(watchTurn).toHaveBeenCalledTimes(1)
  expect(get).not.toHaveBeenCalled()
  expect(replies('bg')).toEqual([['u1', 'Go', 'complete'], ['r1', 'Hello', 'complete']])
  expect(session('bg')).toMatchObject({ phase: 'idle', error: null, speaker: null })
  get.mockRestore()
})

test('a snapshot between two replies keeps the finished one', async () => {
  const get = vi.spyOn(api, 'get').mockRejectedValue(new Error('Offline'))
  background([{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), { ...saved('r1', 'assistant', 'First'), seq: 2 }] }], [start('r2', 'bo'), delta('Second'), done()])
  await watch('gap')
  expect(replies('gap')).toEqual([['u1', 'Go', 'complete'], ['r1', 'First', 'complete'], ['r2', 'Second', 'complete']])
  get.mockRestore()
})

test('stopping a background turn asks the server, then shows what it saved', async () => {
  const get = vi.spyOn(api, 'get').mockResolvedValue([saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hel', 'stopped')])
  const post = vi.spyOn(api, 'post').mockResolvedValue(null)
  background([{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hel')] }], () => stop('halt'))
  await watch('halt')
  expect(post).toHaveBeenCalledExactlyOnceWith('/conversations/halt/stop', {})
  expect(replies('halt').at(-1)).toEqual(['r1', 'Hel', 'stopped'])
  expect(session('halt')).toMatchObject({ phase: 'idle', error: null })
  get.mockRestore()
  post.mockRestore()
})

test('watching is quiet when nothing runs, and never joins a turn sent from here', async () => {
  startEmpty('quiet')
  const before = session('quiet')
  vi.mocked(watchTurn).mockRejectedValueOnce(new Error('Nothing is running'))
  await watch('quiet')
  expect(session('quiet')).toBe(before)

  vi.mocked(watchTurn).mockClear()
  stream([start('r1', null, 'u1'), delta('Hi')], () => void watch('quiet'), [done()])
  await send('quiet', MODEL, { content: 'Hi' })
  expect(watchTurn).not.toHaveBeenCalled()

  // A message sent before the watch has found anything replaces it.
  let open!: () => void
  vi.mocked(watchTurn).mockImplementationOnce(async (_id, signal) => {
    await new Promise<void>((r) => { open = r })
    signal.throwIfAborted()
    return play([], signal)
  })
  const watching = watch('quiet')
  stream([start('r2', null, 'u2'), delta('Yes')], () => open(), [done()])
  await send('quiet', MODEL, { content: 'Again' })
  await watching
  expect(replies('quiet').map(([id]) => id)).toEqual(['u1', 'r1', 'u2', 'r2'])
  expect(session('quiet').error).toBe(null)
})

test('loading refreshes a cached chat, unless a turn starts or it is deleted meanwhile', async () => {
  const get = vi.spyOn(api, 'get').mockRejectedValueOnce(new Error('Offline')).mockResolvedValue([saved('u1', 'user', 'Go')])
  await load('cache')
  expect(session('cache')).toMatchObject({ phase: 'loading', error: 'Offline' })
  await load('cache')
  expect(session('cache')).toMatchObject({ phase: 'idle', error: null })
  expect(replies('cache')).toEqual([['u1', 'Go', 'complete']])

  get.mockResolvedValue([])
  const late = load('cache')
  stream([start('r1', null, 'u2'), delta('Hi'), done()])
  await Promise.all([send('cache', MODEL, { content: 'Hi' }), late])
  expect(replies('cache').map(([id]) => id)).toEqual(['u1', 'u2', 'r1'])

  const gone = load('cache')
  forget('cache')
  await gone
  expect(session('cache').phase).toBe('loading')
  get.mockRestore()
})

test('schedules read as plain words', () => {
  const at = (...days: number[]) => scheduleText({ time: '08:00', days })
  expect([5, 60, 90, 120].map((every_minutes) => scheduleText({ every_minutes }))).toEqual(['Every 5 minutes', 'Every hour', 'Every 90 minutes', 'Every 2 hours'])
  expect([at(0, 1, 2, 3, 4, 5, 6), at(4, 3, 2, 1, 0), at(5, 6), at(2), at(4, 0, 2)]).toEqual(
    ['Every day at 08:00', 'Weekdays at 08:00', 'Weekends at 08:00', 'Wed at 08:00', 'Mon, Wed and Fri at 08:00'])
})

test('notifications cover finished and waiting agents, only while the window is away', () => {
  const shown: unknown[] = []
  let focused = false
  class Fake {
    static permission = 'granted'
    constructor(title: string, options: NotificationOptions) { shown.push([title, options.body]) }
  }
  vi.stubGlobal('Notification', Fake)
  vi.stubGlobal('document', { hasFocus: () => focused })
  const agents = [{ id: 'ada', name: 'Ada' }] as Agent[]
  const c = (change: Partial<Conversation>): Conversation[] =>
    [{ id: 'c', title: 'T', agent_id: 'ada', pinned: 0, updated_at: '', unread: 0, hidden: 0, agent_ids: [], activity: null, ...change }]
  const check = (before: Conversation[], after: Conversation[]) => {
    shown.length = 0
    notify(before, after, agents)
    return [...shown]
  }
  const working = c({ activity: 'working' })
  const waiting = c({ activity: 'waiting' })
  expect(check(working, c({}))).toEqual([['Ada', 'Finished']])
  expect(check(working, waiting)).toEqual([['Ada', 'Needs your approval']])
  expect(check(c({}), c({ unread: 1 }))).toEqual([['Ada', 'Finished']])
  expect(check([], c({ unread: 1 }))).toEqual([['Ada', 'Finished']])
  expect(check(c({ unread: 1 }), c({ unread: 1, updated_at: 'later' }))).toEqual([['Ada', 'Finished']]) // an earlier reply is still unread
  expect(check(c({ agent_id: null, agent_ids: ['ada', 'bo'], activity: 'working' }), c({ agent_id: null, agent_ids: ['ada', 'bo'] }))).toEqual([['T', 'Finished']])
  for (const [a, b] of [[waiting, waiting], [c({}), working], [waiting, working], [c({ unread: 1 }), c({ unread: 1 })], [c({ agent_id: null, activity: 'working' }), c({ agent_id: null })]]) {
    expect(check(a, b)).toEqual([])
  }
  focused = true
  expect(check(working, c({}))).toEqual([])
  vi.unstubAllGlobals()
})

test('a turn goes on without its stream after leaving the chat, and is followed again on return', async () => {
  startEmpty('away')
  server(() => [saved('u1', 'user', 'Go')])
  let sent!: Promise<boolean>
  await new Promise<void>((left) => {
    stream([start('r1', 'ada', 'u1'), delta('Hel')], () => { leave('away'); left() }, [delta('lost')])
    sent = send('away', MODEL, { content: 'Go' })
  })
  expect(await sent).toBe(true)
  expect(vi.mocked(chat).mock.lastCall![2].aborted).toBe(true) // the connection is free
  expect(api.post).not.toHaveBeenCalled() // and nothing was stopped
  expect(session('away').messages).toEqual([])

  // The question has no saved reply yet, so opening the chat asks for the turn in progress without waiting for a poll.
  background([{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hello')] }], [delta('!'), done()])
  await load('away')
  expect(replies('away')).toEqual([['u1', 'Go', 'complete'], ['r1', 'Hello!', 'complete']])
})

test('leaving or stopping before the server has answered waits for the answer', async () => {
  startEmpty('early')
  const s = server(() => [])
  vi.mocked(chat).mockImplementationOnce(async () => { leave('early'); throw new Error('Refused') })
  expect(await send('early', MODEL, { content: 'Hi' })).toBe(false)
  expect(session('early')).toMatchObject({ phase: 'idle', error: 'Refused' })

  vi.mocked(chat).mockImplementationOnce(async (_id, _body, signal) => {
    stop('early')
    expect(s.post).not.toHaveBeenCalled() // it would stop whatever runs before this turn
    return play([], signal)
  })
  await send('early', MODEL, { content: 'Hi' })
  expect(s.post).toHaveBeenCalledExactlyOnceWith('/conversations/early/stop', {})
})

test('a dropped connection is picked up again', async () => {
  startEmpty('drop')
  server(() => [saved('u1', 'user', 'Go')])
  stream([start('r1', 'ada', 'u1'), delta('Hel')], () => { throw new Error('network error') })
  background([{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hell')] }], [delta('o'), done()])
  expect(await send('drop', MODEL, { content: 'Go' })).toBe(true)
  expect(replies('drop')).toEqual([['u1', 'Go', 'complete'], ['r1', 'Hello', 'complete']])
  expect(session('drop').error).toBe(null)

  // With the server gone too, there is nothing to pick up.
  vi.mocked(api.get).mockRejectedValue(new Error('Index has stopped running'))
  stream([start('r2', 'ada', 'u2'), delta('Hel')], () => { throw new Error('network error') })
  vi.mocked(watchTurn).mockRejectedValueOnce(new Error('Index has stopped running'))
  await send('drop', MODEL, { content: 'Again' })
  expect(replies('drop').at(-1)).toEqual(['r2', 'Hel', 'stopped'])
  expect(session('drop')).toMatchObject({ phase: 'idle', error: 'Index has stopped running' })
})

test('a failure is shown on return, with why', async () => {
  server(() => [saved('u1', 'user', 'Go')])
  background([{ type: 'snapshot', messages: [saved('u1', 'user', 'Go')] }, { type: 'error', message: 'Model down' }])
  await load('failed')
  expect(session('failed')).toMatchObject({ phase: 'idle', error: 'Model down' })
  vi.mocked(watchTurn).mockClear()
  await load('failed') // refreshed by a poll: already known
  expect(watchTurn).not.toHaveBeenCalled()
  expect(session('failed').error).toBe('Model down')
})

test('a card about an app that could not be reached is not a reply', async () => {
  startEmpty('unreached')
  const seen: number[] = []
  const card: ChatEvent = { type: 'tool', run: { id: 't', app: 'Calc', tool: 'connect', name: 'connect', args: {}, at: 0, status: 'error', result: 'No' } }
  stream([start('r1', 'ada', 'u1'), card], () => seen.push(session('unreached').messages.length), [{ type: 'error', message: 'Model down' }])
  await send('unreached', MODEL, { content: 'Hi' })
  expect(seen).toEqual([2]) // shown while the reply runs
  expect(replies('unreached')).toEqual([['u1', 'Hi', 'complete']])

  stream([start('r2', 'ada'), card, delta('Hello'), done()])
  await send('unreached', MODEL, {})
  expect(replies('unreached').at(-1)).toEqual(['r2', 'Hello', 'complete'])
})

test('a regeneration that failed while away says so on return, and keeps the old reply whole', async () => {
  const messages = [{ ...saved('u1', 'user', 'Go'), seq: 1 }, { ...saved('r1', 'assistant', 'Old'), seq: 2 }]
  server(() => messages)
  background([{ type: 'snapshot', messages }], [{ type: 'error', message: 'Model down' }])
  await load('regen')
  expect(replies('regen')).toEqual([['u1', 'Go', 'complete'], ['r1', 'Old', 'complete']])
  expect(session('regen')).toMatchObject({ phase: 'idle', error: 'Model down' })
})

test('a refused message is kept for the message box', async () => {
  startEmpty('refused')
  const refuse = (meanwhile = () => {}) => vi.mocked(chat).mockImplementationOnce(async () => { meanwhile(); throw new Error('Busy') })
  server(() => [])
  refuse(() => { leave('refused'); void load('refused') }) // left, and back before the answer
  expect(await send('refused', MODEL, { content: 'Hi' })).toBe(false)
  expect(session('refused')).toMatchObject({ error: 'Busy', refused: 'Hi' })
  tookBack('refused')
  expect(session('refused')).toMatchObject({ error: 'Busy', refused: null })

  refuse() // an edit goes back to its own form
  await send('refused', MODEL, { content: 'Edited', from: 'u1' })
  expect(session('refused').refused).toBe(null)
  refuse(() => { leave('refused'); void load('refused') }) // which is gone here
  await send('refused', MODEL, { content: 'Edited', from: 'u1' })
  expect(session('refused').refused).toBe('Edited')
})
