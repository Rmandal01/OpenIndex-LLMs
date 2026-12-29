import { afterEach, expect, test, vi } from 'vitest'
import { api, chat, jsonLines, watchTurn, type Agent, type ChatEvent, type Conversation, type Message } from './api'
import { excerpt, groupByDate, normalizeMath, oftenText, scheduleText, toMarkdown } from './format'
import { notify, takeTurns } from './notify'
import { answerIn, writer } from './Chat'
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

/** The messages of a chat and, after a bar, the ones no agent has read. */
const shown = (id: string) => [...session(id).messages.map((m) => m.content), '|', ...session(id).pending.map((m) => m.content)].join(' ')

test('a message written during a turn stands last until the agent reads it, then between two replies', async () => {
  startEmpty('mid')
  const { post } = server(() => session('mid').messages)
  let id = ''
  const seen: string[] = []
  stream([start('r1', null, 'u1'), delta('One')], () => {
    void send('mid', MODEL, { content: 'Wait' })
    seen.push(shown('mid'))
  }, () => { id = (post.mock.lastCall![1] as { id: string }).id }, [{ type: 'queued', message: { ...saved(id, 'user', 'Wait') } }], () => {}, [delta('!')], () => seen.push(shown('mid')))
  await send('mid', MODEL, { content: 'Go' })
  expect(post.mock.calls[0]).toEqual(['/conversations/mid/messages', { id: expect.any(String), content: 'Wait' }])
  expect(seen[0]).toBe('Go One | Wait')

  // Another window sees it come and go. A reply that is still empty goes on after it.
  seen.length = 0
  const look = () => seen.push(shown('other'))
  const note = saved('n', 'user', 'Wait')
  background([{ type: 'snapshot', messages: [saved('u1', 'user', 'Go')], pending: [note] }], look, [start('r1'), { type: 'user', message: note }], look,
    [delta('One'), { type: 'queued', message: saved('n2', 'user', 'More') }], look, [done(true), { type: 'user', message: saved('n2', 'user', 'More') }, start('r2'), delta('Two')], look, [done()])
  vi.mocked(api.get).mockRejectedValue(new Error('Offline'))
  await watch('other')
  expect(seen).toEqual(['Go | Wait', 'Go Wait |', 'Go Wait One | More', 'Go Wait One More Two |'])
  expect(session('other')).toMatchObject({ phase: 'idle', error: null, pending: [] })
})

test('a message that comes too late for the turn starts the next one', async () => {
  startEmpty('late')
  const { post } = server(() => session('late').messages)
  post.mockRejectedValue(Object.assign(new Error('Over'), { status: 409 }))
  await load('late') // it is the open chat
  let second: Promise<boolean> | undefined
  stream([start('r1', null, 'u1'), delta('One')], () => { second = send('late', MODEL, { content: 'More' }) }, [done()])
  stream([start('r2', null, 'u2'), delta('Two'), done()])
  await send('late', MODEL, { content: 'Go' })
  expect(await second).toBe(true)
  expect(shown('late')).toBe('Go One More Two |')
})

test('a message whose answer arrives after the turn has ended is shown once', async () => {
  for (const kept of [true, false]) { // false: Index was ended before it was read
    const id = `slow-${kept}`
    startEmpty(id)
    let sent = ''
    const { post, get } = server(() => [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'One'), ...(kept ? [saved(sent, 'user', 'Wait')] : [])])
    let answer = (_: unknown) => {}
    post.mockReturnValue(new Promise((resolve) => { answer = resolve }))
    let second: Promise<boolean> | undefined
    stream([start('r1', null, 'u1'), delta('One')], () => { second = send(id, MODEL, { content: 'Wait' }) }, () => {}, [done()])
    await send(id, MODEL, { content: 'Go' })
    sent = (post.mock.lastCall![1] as { id: string }).id
    if (kept) await load(id) // as the list of chats asks for, once the turn has ended
    expect(session(id).messages.length + session(id).pending.length).toBe(3)
    answer({})
    expect(await second).toBe(true)
    expect(get).toHaveBeenCalled()
    expect(session(id)).toMatchObject({ pending: [], refused: kept ? [] : ['Wait'], doubt: kept ? null : 'unread' })
    expect(session(id).messages.map((m) => m.content)).toEqual(['Go', 'One', ...(kept ? ['Wait'] : [])])
  }
})

test('a message written during a turn that is refused goes back to the message box', async () => {
  startEmpty('no')
  const { post } = server(() => session('no').messages)
  post.mockRejectedValue(Object.assign(new Error('Too long'), { status: 422 }))
  let second: Promise<unknown> | undefined
  stream([start('r1', null, 'u1'), delta('One')], () => { second = send('no', MODEL, { content: 'More' }).catch((e: Error) => e.message) }, () => {}, [done()])
  await send('no', MODEL, { content: 'Go' })
  expect(await second).toBe('Too long')
  expect(session('no')).toMatchObject({ refused: ['More'], doubt: null, pending: [] })
  expect(post).toHaveBeenCalledTimes(1)
})

test('a message whose answer got lost is not sent twice', async () => {
  vi.useFakeTimers()
  const lose = (n: number, error: Error) => { // the first n answers
    const { post } = server(() => session(id).messages)
    post.mockReset()
    for (let i = 0; i < n; i++) post.mockRejectedValueOnce(error)
    return post.mockResolvedValue(null)
  }
  const run = async (events: (sent: Message) => ChatEvent[], post: ReturnType<typeof lose>) => {
    startEmpty(id)
    let go = () => {}
    const held = new Promise<void>((resolve) => { go = resolve })
    vi.mocked(chat).mockImplementationOnce(async (_id, _body, signal) => (async function* () {
      yield* play([[start('r1', null, 'u1'), delta('One')], () => { second = send(id, MODEL, { content: 'Order it' }).catch((e: Error) => e.message) }], signal)
      await new Promise((resolve) => setTimeout(resolve, 100))
      yield* play([events(session(id).pending[0])], signal)
      await held
      yield* play([[done()]], signal)
    })())
    const first = send(id, MODEL, { content: 'Go' })
    await vi.advanceTimersByTimeAsync(5000)
    const result = await second
    const ids = new Set(post.mock.calls.map(([, body]) => (body as { id: string }).id))
    expect(ids.size).toBe(1)
    go()
    await first
    return result
  }
  let second: Promise<unknown> | undefined
  const queued = (m: Message): ChatEvent => ({ type: 'queued', message: m })
  const read = (m: Message): ChatEvent[] => [queued(m), done(true), { type: 'user', message: m }, start('r2'), delta('Ordered')]

  let id = 'heard' // the turn has told of it, so it isn't given back however often the answer is lost
  let post = lose(9, new Error('Cannot reach'))
  expect(await run(read, post)).toBe(true)
  expect(post).toHaveBeenCalledTimes(1)
  expect(shown(id)).toBe('Go One Order it Ordered |')
  expect(session(id)).toMatchObject({ refused: [], doubt: null })

  id = 'again' // only the second try gets through
  post = lose(1, Object.assign(new Error('Bad gateway'), { status: 502 }))
  expect(await run(() => [], post)).toBe(true)
  expect(post).toHaveBeenCalledTimes(2)
  expect(session(id)).toMatchObject({ refused: [], doubt: null })
  expect(shown(id)).toBe('Go One Order it |')

  id = 'unclear' // none does
  post = lose(9, new Error('Cannot reach'))
  expect(await run(() => [], post)).toBe('Cannot reach')
  expect(post).toHaveBeenCalledTimes(3)
  expect(session(id)).toMatchObject({ refused: ['Order it'], doubt: 'unclear', pending: [] })
  vi.useRealTimers()
})

test('messages written quickly are handed over one after another, in order', async () => {
  startEmpty('quick')
  const { post } = server(() => session('quick').messages)
  const answers: (() => void)[] = []
  post.mockReset().mockImplementation(() => new Promise((resolve) => { answers.push(() => resolve(null)) }))
  const got = () => post.mock.calls.map(([, body]) => (body as { content: string }).content)
  let end = () => {}
  const held = new Promise<void>((resolve) => { end = resolve })
  vi.mocked(chat).mockImplementationOnce(async (_id, _body, signal) => (async function* () {
    yield* play([[start('r1', null, 'u1'), delta('One')]], signal)
    await held
    yield* play([[done()]], signal)
  })())
  const first = send('quick', MODEL, { content: 'Go' })
  const rest = ['A', 'B', 'C'].map((content) => send('quick', MODEL, { content }))
  for (const [i, all] of ['A', 'AB', 'ABC'].entries()) {
    await vi.waitFor(() => expect(got().join('')).toBe(all))
    await new Promise((resolve) => setTimeout(resolve))
    expect(got().join('')).toBe(all) // the next one waits for the answer
    answers[i]()
  }
  expect(await Promise.all(rest)).toEqual([true, true, true])
  end()
  await first
  expect(shown('quick')).toBe('Go One A B C |')
})

test('messages keep their order when the turn ends while the first one is on its way', async () => {
  startEmpty('ends')
  void load('ends') // it's the chat that is open
  const { post } = server(() => session('ends').messages)
  const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
  const log: string[] = []
  let open = true // whether the server has a turn
  post.mockReset().mockImplementation(async (path, body) => {
    if (!path.endsWith('/messages')) return null as never
    const { content } = body as { content: string }
    if (content === 'A') { open = false; await wait(40) }
    const taken = open
    await wait(3)
    log.push(content + (taken ? '' : ' 409'))
    if (!taken) throw Object.assign(new Error('No reply is running'), { status: 409 })
    return null as never
  })
  const turn = (id: string, held: Promise<unknown>, before = 0) => vi.mocked(chat).mockImplementationOnce(async (_id, body, signal) => {
    log.push(`turn ${body.content}`)
    await wait(before)
    open = true
    return (async function* () {
      yield* play([[start(id, null, `u${id}`), delta(id)]], signal)
      await held
      yield* play([[done()]], signal)
    })()
  })
  let end = () => {}
  turn('r1', wait(20))
  turn('r2', new Promise<void>((resolve) => { end = resolve }), 10)
  const first = send('ends', MODEL, { content: 'Go' })
  const rest = ['A', 'B', 'C'].map((content) => send('ends', MODEL, { content }))
  await vi.waitFor(() => expect(session('ends').phase).toBe('idle'), { interval: 2 })
  rest.push(send('ends', MODEL, { content: 'D' })) // no turn runs here just now, but the others were first
  await vi.waitFor(() => expect(log).toEqual(['turn Go', 'A 409', 'turn A', 'B', 'C', 'D']))
  end()
  await first
  expect(await Promise.all(rest)).toEqual([true, true, true, true])
})

test('messages that wait their turn are sent, in order, though the user opened another chat or came back', async () => {
  for (const mode of ['left', 'left, and the turn ends', 'back again']) {
    startEmpty(mode)
    void load(mode)
    const wait = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))
    const log: string[] = []
    let open = true // whether the server has a turn
    const { post } = server(() => [])
    post.mockReset().mockImplementation(async (path, body) => {
      if (!path.endsWith('/messages')) return null as never
      const { content } = body as { content: string }
      if (content === 'A' && mode.includes('ends')) open = false
      const taken = open
      await wait(10)
      log.push(content + (taken ? '' : ' 409'))
      if (!taken) throw Object.assign(new Error('No reply is running'), { status: 409 })
      return null as never
    })
    let end = () => {}
    const held = new Promise<void>((resolve) => { end = resolve })
    vi.mocked(watchTurn).mockImplementation(async () => { throw Object.assign(new Error('Not yet'), { status: 404 }) })
    vi.mocked(chat).mockImplementation(async (_id, { content }, signal) => {
      log.push(`turn ${content}`)
      if (open && content !== 'Go') throw Object.assign(new Error('This chat is still busy'), { status: 400 })
      open = true
      return (async function* () {
        yield* play([[start(`r${content}`, null, `u${content}`), delta(content!)]], signal)
        await held
        yield* play([[done()]], signal)
      })()
    })
    const first = send(mode, MODEL, { content: 'Go' })
    await wait(5)
    const rest = ['A', 'B', 'C'].map((content) => send(mode, MODEL, { content }).catch(() => 'refused'))
    await wait(2)
    leave(mode)
    startEmpty('elsewhere')
    void load('elsewhere')
    if (mode === 'back again') {
      await wait(12)
      void load(mode)
    }
    await vi.waitFor(() => expect(log).toEqual(mode.includes('ends') ? ['turn Go', 'A 409', 'turn A', 'B', 'C'] : ['turn Go', 'A', 'B', 'C']))
    expect(await Promise.all(rest.slice(1))).toEqual([true, true])
    end()
    await first
    vi.mocked(chat).mockReset()
    vi.mocked(watchTurn).mockReset()
  }
})

test('every message that is refused while nobody looks is kept, in order', async () => {
  startEmpty('two')
  const { post } = server(() => session('two').messages)
  const statuses = [500, 500, 500, 422]
  post.mockReset().mockImplementation(async () => { throw Object.assign(new Error('No'), { status: statuses.shift() }) })
  vi.useFakeTimers()
  let end = () => {}
  const held = new Promise<void>((resolve) => { end = resolve })
  vi.mocked(chat).mockImplementationOnce(async (_id, _body, signal) => (async function* () {
    yield* play([[start('r1', null, 'u1'), delta('One')]], signal)
    await held
    yield* play([[done()]], signal)
  })())
  const first = send('two', MODEL, { content: 'Go' })
  const rest = ['A', 'B'].map((content) => send('two', MODEL, { content }).catch(() => 'no'))
  await vi.advanceTimersByTimeAsync(5000)
  expect(await Promise.all(rest)).toEqual(['no', 'no'])
  expect(session('two')).toMatchObject({ refused: ['A', 'B'], doubt: 'unclear', pending: [] })
  end()
  await first
  expect(session('two').refused).toEqual(['A', 'B'])
  vi.useRealTimers()
})

test('a message that fails or is never answered lets the next one go', async () => {
  vi.useFakeTimers()
  startEmpty('stuck')
  const { post } = server(() => session('stuck').messages)
  const got: string[] = []
  post.mockReset().mockImplementation(async (_path, body) => {
    const { content } = body as { content: string }
    got.push(content)
    if (content === 'Refused') throw Object.assign(new Error('Too long'), { status: 422 })
    if (content === 'Silent') await new Promise(() => {})
    return null as never
  })
  let end = () => {}
  const held = new Promise<void>((resolve) => { end = resolve })
  vi.mocked(chat).mockImplementationOnce(async (_id, _body, signal) => (async function* () {
    yield* play([[start('r1', null, 'u1'), delta('One')]], signal)
    await held
    yield* play([[done()]], signal)
  })())
  const first = send('stuck', MODEL, { content: 'Go' })
  const rest = ['Refused', 'Silent', 'Fine'].map((content) => send('stuck', MODEL, { content }).catch((e: Error) => e.message))
  await vi.advanceTimersByTimeAsync(60000)
  expect(got).toEqual(['Refused', 'Silent', 'Silent', 'Silent', 'Fine'])
  expect(await Promise.all(rest)).toEqual(['Too long', expect.stringContaining('Index'), true])
  expect(session('stuck')).toMatchObject({ refused: ['Refused', 'Silent'], doubt: 'unclear', pending: [{ content: 'Fine' }] })
  end()
  await first
  vi.useRealTimers()
})

test('an unread message is not taken for lost while the turn may still run', async () => {
  for (const activity of ['working', null] as const) {
    const id = `flicker-${activity}`
    startEmpty(id)
    vi.spyOn(api, 'post').mockResolvedValue(null)
    vi.spyOn(api, 'get').mockImplementation(async (path) => (path === '/conversations' ? [{ id, activity }] : [saved('u1', 'user', 'Go')]) as never)
    vi.mocked(watchTurn).mockRejectedValueOnce(new Error('Cannot reach'))
    stream([start('r1', null, 'u1'), delta('One')], () => void send(id, MODEL, { content: 'Wait' }), [delta('!')], [delta('!')]) // and then the connection drops
    await send(id, MODEL, { content: 'Go' })
    expect(session(id)).toMatchObject(activity ? { refused: [], pending: [{ content: 'Wait' }] } : { refused: ['Wait'], doubt: 'unread', pending: [] })
  }
})

test('a message that was accepted but is gone with its Index goes back to the message box', async () => {
  startEmpty('gone')
  server(() => session('gone').messages.filter((m) => m.content !== 'Lost'))
  stream([start('r1', null, 'u1'), delta('One')], () => void send('gone', MODEL, { content: 'Lost' }), [delta('!')], [delta('!')], () => stop('gone'))
  await send('gone', MODEL, { content: 'Go' })
  expect(session('gone')).toMatchObject({ refused: ['Lost'], doubt: 'unread' })
  tookBack('gone')
  expect(session('gone')).toMatchObject({ refused: [], doubt: null })
  expect(shown('gone')).toBe('Go One!! |')
})

test('a message nobody has read stays in the chat when the turn fails', async () => {
  startEmpty('unread')
  server(() => session('unread').messages)
  stream([start('r1', null, 'u1'), delta('One'), { type: 'queued', message: saved('n', 'user', 'More') }], [{ type: 'error', message: 'Down' }])
  await send('unread', MODEL, { content: 'Go' })
  expect(shown('unread')).toBe('Go One More |')
  expect(session('unread').error).toBe('Down')
})

test('watching continues a background turn from its snapshot', async () => {
  const seen: unknown[] = []
  const get = vi.spyOn(api, 'get').mockResolvedValue([saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hello')])
  const post = vi.spyOn(api, 'post').mockResolvedValue(null)
  vi.mocked(watchTurn).mockClear()
  background(
    [{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hel')] }],
    () => {
      seen.push([session('bg').phase, session('bg').speaker, session('bg').messages.length])
      void watch('bg') // polled again
      void send('bg', MODEL, { content: 'Hi' }).then((ok) => seen.push(ok))
      void load('bg')
    },
    [delta('l')], () => {}, [delta('o')], () => {}, [done()],
  )
  await watch('bg')
  expect(seen).toEqual([['speaking', 'ada', 2], true])
  expect(post).toHaveBeenCalledWith('/conversations/bg/messages', { id: expect.any(String), content: 'Hi' })
  expect(watchTurn).toHaveBeenCalledTimes(1)
  expect(get).not.toHaveBeenCalled()
  expect(replies('bg')).toEqual([['u1', 'Go', 'complete'], ['r1', 'Hello', 'complete'], [expect.any(String), 'Hi', 'complete']])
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
  expect(scheduleText({ date: '2027-01-14', time: '09:00' })).toBe('Once, on Thu, Jan 14, 2027 at 09:00')
  expect([1, 2, 3, 11, 22, 31, -1].map((month_day) => scheduleText({ time: '09:00', month_day }))).toEqual([
    'On the 1st of each month at 09:00', 'On the 2nd of each month at 09:00', 'On the 3rd of each month at 09:00', 'On the 11th of each month at 09:00',
    'On the 22nd of each month at 09:00', 'On the 31st of each month, or its last day, at 09:00', 'On the last day of each month at 09:00'])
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
  // Another tab holds the lock at first, and then lets go.
  let grant!: () => unknown
  vi.stubGlobal('navigator', { locks: { request: (_: string, f: () => Promise<void>) => { grant = f; return new Promise(() => {}) } } })
  vi.stubGlobal('window', { addEventListener: () => {} })
  takeTurns()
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
  expect(check(working, c({}))).toEqual([]) // the other tab shows it
  grant()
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
  expect(session('refused')).toMatchObject({ error: 'Busy', refused: ['Hi'] })
  tookBack('refused')
  expect(session('refused')).toMatchObject({ error: 'Busy', refused: [] })

  refuse() // an edit goes back to its own form
  await send('refused', MODEL, { content: 'Edited', from: 'u1' })
  expect(session('refused').refused).toEqual([])
  refuse(() => { leave('refused'); void load('refused') }) // which is gone here
  await send('refused', MODEL, { content: 'Edited', from: 'u1' })
  expect(session('refused').refused).toEqual(['Edited'])
})

/** A tab with its own storage, on a server that accepts one token. Each answers like the browser does. */
async function tab(shared: Map<string, string>, server: { token: string; up?: boolean }, hash = '', own = new Map<string, string>()) {
  const storage = (m: Map<string, string>) => ({ getItem: (k: string) => m.get(k) ?? null, setItem: (k: string, v: string) => void m.set(k, v) })
  vi.stubGlobal('sessionStorage', storage(own))
  vi.stubGlobal('localStorage', storage(shared))
  vi.stubGlobal('location', { hash, pathname: '/', search: '' })
  vi.stubGlobal('history', { replaceState: vi.fn() })
  const fetch = vi.fn(async (_url: string, init: RequestInit) => {
    if (server.up === false) throw new TypeError('Failed to fetch')
    const ok = (init.headers as Record<string, string>)['X-Index-Token'] === server.token
    return new Response(JSON.stringify(ok ? { ok } : { detail: 'Not authorized' }), { status: ok ? 200 : 401 })
  })
  vi.stubGlobal('fetch', fetch)
  vi.resetModules()
  const { api, connection } = await vi.importActual<typeof import('./api')>('./api')
  connection.restarted = vi.fn()
  connection.back = vi.fn()
  return { own, fetch, connection, get: () => api.get('/health') }
}

test('a bookmark, a second tab and a reload use the token that worked', async () => {
  const shared = new Map<string, string>()
  const server = { token: 'one' }
  const first = await tab(shared, server, '#one')
  expect(history.replaceState).toHaveBeenCalledWith(null, '', '/')
  expect(shared.size).toBe(0) // not before it has worked
  await first.get()
  expect(shared.get('token')).toBe('one')
  const bookmark = await tab(shared, server)
  await bookmark.get()
  expect(bookmark.own.get('token')).toBe('one')
  await (await tab(shared, server, '', first.own)).get()
  const wrong = await tab(shared, server, '#wrong') // recovers, and locks out nobody
  await wrong.get()
  expect([wrong.own.get('token'), shared.get('token')]).toEqual(['one', 'one'])
  vi.unstubAllGlobals()
})

test('after a restart an old tab takes the newer token, or says so', async () => {
  const shared = new Map([['token', 'old']])
  const server = { token: 'new' }
  const stale = await tab(shared, server, '', new Map([['token', 'old']]))
  await expect(stale.get()).rejects.toThrow('Index was restarted')
  expect(stale.connection.restarted).toHaveBeenCalledOnce()
  expect(stale.fetch).toHaveBeenCalledOnce()
  shared.set('token', 'new')
  await stale.get()
  expect(stale.own.get('token')).toBe('new')
  vi.unstubAllGlobals()
})

test('says once when Index answers again', async () => {
  const server = { token: 'one', up: false }
  const t = await tab(new Map(), server, '#one')
  await expect(t.get()).rejects.toThrow('Index has stopped running')
  expect(t.connection.back).not.toHaveBeenCalled()
  server.up = true
  await t.get()
  await t.get()
  await new Promise((r) => setTimeout(r))
  expect(t.connection.back).toHaveBeenCalledOnce()
  vi.unstubAllGlobals()
})

test('a hidden tab drops its stream, and picks the reply up when shown', async () => {
  let change!: () => void
  const page = { hidden: false, querySelector: () => null, addEventListener: (_: string, f: () => void) => { change = f } }
  vi.stubGlobal('document', page)
  vi.resetModules()
  const s = await import('./sessions')
  const { api, chat, watchTurn } = await import('./api')
  const show = (hidden: boolean) => { page.hidden = hidden; change() }
  let messages: Message[] = []
  vi.spyOn(api, 'get').mockImplementation(async () => messages as never)
  await s.load('tab')
  let signal!: AbortSignal
  vi.mocked(watchTurn).mockClear()
  await new Promise<void>((resolve) => {
    vi.mocked(chat).mockImplementationOnce(async (_id, _body, sig) => {
      signal = sig
      return play([[start('r1', 'ada', 'u1'), delta('Hel')], () => { show(true); resolve() }, [delta('lost')]], sig)
    })
    void s.send('tab', MODEL, { content: 'Go' })
  })
  expect(signal.aborted).toBe(true)
  await s.watch('tab') // what each poll asks for
  expect(watchTurn).not.toHaveBeenCalled()
  expect(s.useSession('tab')!.messages.at(-1)!.content).toBe('Hel')

  vi.mocked(watchTurn).mockImplementationOnce(async (_id, sig) => play([[{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hello')] }], [delta('!'), done()]], sig))
  show(false)
  await vi.waitFor(() => expect(s.useSession('tab')).toMatchObject({ phase: 'idle', messages: [{ content: 'Go' }, { content: 'Hello!' }] }))

  // This time it ends while hidden.
  vi.mocked(chat).mockImplementationOnce(async (_id, _body, sig) => { show(true); return play([[delta('lost')]], sig) })
  await s.send('tab', MODEL, { content: 'More' })
  messages = [saved('u2', 'user', 'More'), saved('r2', 'assistant', 'Done')]
  vi.mocked(watchTurn).mockRejectedValueOnce(new Error('Not found'))
  show(false)
  await vi.waitFor(() => expect(s.useSession('tab')).toMatchObject({ phase: 'idle', error: null, messages: [{ content: 'More' }, { content: 'Done' }] }))

  // Index is ended abruptly while hidden, before a message was read.
  const post = vi.spyOn(api, 'post').mockResolvedValue(null)
  let signal2!: AbortSignal
  vi.mocked(chat).mockImplementationOnce(async (_id, _body, sig) => {
    signal2 = sig
    return play([[start('r3', 'ada', 'u3'), delta('One')], () => void s.send('tab', MODEL, { content: 'Lost' }), [delta('!')], [delta('!')], () => show(true), [delta('lost')]], sig)
  })
  await s.send('tab', MODEL, { content: 'Again' })
  expect(signal2.aborted).toBe(true)
  expect(post).toHaveBeenCalled()
  expect(s.useSession('tab')!.pending).toMatchObject([{ content: 'Lost' }])
  vi.mocked(watchTurn).mockRejectedValueOnce(new Error('Not found'))
  show(false)
  await vi.waitFor(() => expect(s.useSession('tab')).toMatchObject({ phase: 'idle', pending: [], refused: ['Lost'], doubt: 'unread' }))
  vi.unstubAllGlobals()
})

test('a watch that is never answered is dropped by leaving the chat or hiding the tab, a message being sent is not', async () => {
  let change!: () => void
  const page = { hidden: false, querySelector: () => null, addEventListener: (_: string, f: () => void) => { change = f } }
  vi.stubGlobal('document', page)
  vi.resetModules()
  const s = await import('./sessions')
  const { api, chat, watchTurn } = await import('./api')
  const show = (hidden: boolean) => { page.hidden = hidden; change() }
  vi.spyOn(api, 'get').mockImplementation(async () => [saved('u1', 'user', 'Go')] as never)
  const signals: AbortSignal[] = []
  const hang = async (_id: string, signal: AbortSignal) => { // like fetch, it only ends when it is aborted
    signals.push(signal)
    return new Promise<never>((_, no) => signal.addEventListener('abort', () => no(new DOMException('', 'AbortError'))))
  }
  const answer = async (_id: string, signal: AbortSignal) => play([[{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hello')] }], [done()]], signal)
  const answered = () => vi.waitFor(() => expect(s.useSession('hangs')).toMatchObject({ phase: 'idle', error: null, messages: [{ content: 'Go' }, { content: 'Hello' }] }))

  vi.mocked(watchTurn).mockImplementationOnce(hang).mockImplementationOnce(answer)
  void s.load('hangs')
  await vi.waitFor(() => expect(signals).toHaveLength(1))
  show(true)
  expect(signals[0].aborted).toBe(true)
  show(false)
  await answered()

  s.leave('hangs')
  vi.mocked(watchTurn).mockImplementationOnce(hang).mockImplementationOnce(answer)
  void s.load('hangs')
  await vi.waitFor(() => expect(signals).toHaveLength(2))
  s.leave('hangs')
  expect(signals[1].aborted).toBe(true)
  void s.load('hangs')
  await answered()

  vi.mocked(chat).mockImplementationOnce((id, _body, signal) => hang(id, signal))
  void s.send('hangs', MODEL, { content: 'More' })
  await vi.waitFor(() => expect(signals).toHaveLength(3))
  show(true)
  s.leave('hangs')
  expect(signals[2].aborted).toBe(false)
  vi.unstubAllGlobals()
})

test('hosted: no token, a wait while it wakes up, and only the user wakes it', async () => {
  vi.useFakeTimers()
  const act: Record<string, () => void> = {}
  const listen = (event: string, f: () => void) => { act[event] = f }
  const page = { hidden: false, querySelector: () => ({}), addEventListener: listen }
  vi.stubGlobal('document', page)
  vi.stubGlobal('window', { addEventListener: listen })
  const assign = vi.fn()
  vi.stubGlobal('location', { hash: '#x', pathname: '/', search: '', assign })
  const answers: [number, unknown, string?][] = []
  const fetch = vi.fn(async (_url: string, _init: RequestInit) => {
    const [status, body, retry] = answers.shift()!
    return new Response(JSON.stringify(body), { status, headers: retry ? { 'Retry-After': retry } : {} })
  })
  vi.stubGlobal('fetch', fetch)
  vi.resetModules()
  const { api, connection } = await vi.importActual<typeof import('./api')>('./api')
  const notes: unknown[] = []
  connection.waiting = (m) => notes.push(m)
  const wakes = () => (fetch.mock.lastCall![1].headers as Record<string, string>)['X-Index-Wake'] === '1'
  const asleep: [number, unknown, string] = [503, { detail: 'Index is asleep' }, '2']
  const waking: [number, unknown, string] = [503, { detail: 'Index is waking up' }, '2']

  answers.push(waking, waking, [200, { ok: 1 }]) // the page loads
  const loaded = api.get('/a')
  await vi.advanceTimersByTimeAsync(4000)
  expect(await loaded).toEqual({ ok: 1 })
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(notes).toEqual(['Index is waking up', 'Index is waking up', null])
  expect(fetch.mock.lastCall![1].headers).not.toHaveProperty('X-Index-Token')
  expect(wakes()).toBe(true)

  await vi.advanceTimersByTimeAsync(20_000)
  answers.push(asleep)
  await expect(api.get('/poll')).rejects.toThrow('asleep')
  expect([wakes(), notes.length]).toEqual([false, 3])
  act.pointerdown()
  answers.push([200, {}])
  await api.get('/poll')
  expect(wakes()).toBe(true)

  await vi.advanceTimersByTimeAsync(20_000)
  answers.push(waking, [200, {}])
  const sent = api.post('/b', {}) // wasn't carried out the first time
  await vi.advanceTimersByTimeAsync(2000)
  await sent
  fetch.mockClear()
  answers.push([502, { detail: 'Index stopped before it answered' }])
  await expect(api.post('/b', {})).rejects.toThrow('stopped before')
  expect(fetch).toHaveBeenCalledOnce() // it may have been carried out

  answers.push([401, { detail: 'Not authorized' }])
  void api.get('/c')
  await vi.advanceTimersByTimeAsync(0)
  expect(assign).toHaveBeenCalledWith('/login')
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

test('a stream that ends early goes on without a trace, but not after Stop', async () => {
  startEmpty('cut')
  const { get } = server(() => [])
  const phases = new Set<string>()
  const look = () => void phases.add(`${session('cut').phase} ${session('cut').messages.at(-1)?.status}`)
  stream([start('r1', 'ada', 'u1'), delta('Hel')], look)
  vi.mocked(watchTurn).mockImplementationOnce(async (_id, signal) => {
    look()
    return play([look, [{ type: 'snapshot', messages: [saved('u1', 'user', 'Go'), saved('r1', 'assistant', 'Hello')] }], look, [delta('!'), done()]], signal)
  })
  await send('cut', MODEL, { content: 'Go' })
  expect([...phases]).toEqual(['speaking complete'])
  expect(replies('cut').at(-1)).toEqual(['r1', 'Hello!', 'complete'])
  expect(get).not.toHaveBeenCalled()

  vi.mocked(watchTurn).mockClear()
  stream([start('r2', 'ada', 'u2'), delta('Hel')], () => stop('cut'))
  await send('cut', MODEL, { content: 'More' })
  expect(watchTurn).not.toHaveBeenCalled()
  expect(session('cut').phase).toBe('idle')
})

test('only a plain yes or no counts as an answer to a question', () => {
  for (const text of ['yes', ' Yes. ', 'OK!', 'okay', 'Sure', 'yes, please', 'Go ahead.']) expect(answerIn(text)).toBe('yes')
  for (const text of ['no', 'No.', 'nope!', "Don't", 'Don’t', 'no, thanks']) expect(answerIn(text)).toBe('no')
  for (const text of ['', '?', 'yes, but only the first one', 'no idea', 'stop', 'yesterday', 'not yet', 'yes no']) expect(answerIn(text)).toBe(null)
})

test('a reply to a message names it, also when written during a turn, and an edit goes on naming it', async () => {
  startEmpty('re')
  const { post } = server(() => session('re').messages)
  stream([start('r1', null, 'u1'), delta('One')], () => void send('re', MODEL, { content: 'Why?', replyTo: 'x1' }), [delta('!')], () => {}, [delta('!')], () => {}, [done()])
  await send('re', MODEL, { content: 'Go', replyTo: 'x0' })
  expect(vi.mocked(chat).mock.lastCall![1]).toMatchObject({ content: 'Go', reply_to_id: 'x0' })
  expect(post.mock.calls[0][1]).toMatchObject({ content: 'Why?', reply_to_id: 'x1' })
  expect(session('re').messages.map((m) => m.reply_to_id)).toEqual(['x0', null, 'x1'])
  stream([start('r2', null, 'u2'), delta('Two'), done()])
  await send('re', MODEL, { content: 'Went', from: 'u1' })
  expect(session('re').messages.map((m) => m.reply_to_id)).toEqual(['x0', null])
})

test('an excerpt is one line without marks, and shows hidden characters', () => {
  expect(excerpt('## Plan\n\n- **Lamps** cost `4 * 10`\u202e\n> no')).toBe('Plan Lamps cost 4 * 10\\u{202e} no')
})

test('the name above a quoted message hides nothing', () => {
  const m = { role: 'assistant', source: 'user', agent_name: 'Ada\u202e' } as Message
  expect(writer(m)).toBe('Ada\\u{202e}')
  expect(writer({ ...m, role: 'user', source: 'routine', source_name: 'News\u202e' })).toBe('News\\u{202e}')
  expect(writer({ ...m, agent_name: null }, 'Bo\u202e')).toBe('Bo\\u{202e}')
  expect(writer({ ...m, role: 'user' })).toBe(null)
})

test('a preview shows only the words of a reply', () => {
  for (const [text, words] of [
    ["I've created your [Index test 17](https://docs.google.com/document/d/x/edit).", "I've created your Index test 17."],
    ["I've created your [Index test 17](https://docs.goo", "I've created your Index test 17"],
    ["I've created your [Index te", "I've created your Index te"],
    ['test 17](https://docs.google.com/x) is ready…', 'test 17 is ready…'],
    ['## Mail\n\n- [**Lunch**](https://a.test) and `x`', 'Mail Lunch and x'],
    ['As in [1] and (see below)', 'As in [1] and (see below)'],
  ]) expect(excerpt(text)).toBe(words)
})

test('a change of model is no error, and the last one counts', async () => {
  const to = (model: string, switch_reason: 'limit' | 'busy'): ChatEvent => ({ type: 'model', model, chosen_model: 'm', switch_reason })
  startEmpty('switch')
  stream([start('r1'), delta('One '), to('b', 'busy'), delta('two '), to('c', 'limit'), delta('three.'), done()])
  await send('switch', MODEL, { content: 'Go' })
  expect(session('switch')).toMatchObject({ phase: 'idle', error: null })
  expect(session('switch').messages.at(-1)).toMatchObject({ content: 'One two three.', status: 'complete', model: 'c', chosen_model: 'm', switch_reason: 'limit' })
})

test('a second message written before the first is answered arrives, also if the chat is left meanwhile', async () => {
  let open = () => {}
  vi.mocked(chat).mockReset().mockImplementationOnce(() => new Promise((resolve) => { open = () => resolve((async function* () { yield [start('r')]; await new Promise(() => {}) })()) }))
    .mockRejectedValue(Object.assign(new Error('This chat is still busy.'), { status: 400 }))
  const post = vi.spyOn(api, 'post').mockResolvedValue(null)
  startEmpty('left')
  void send('left', MODEL, { content: 'One' })
  leave('left')
  const second = send('left', MODEL, { content: 'Two' })
  leave('left')
  open()
  expect(await second).toBe(true)
  expect(post).toHaveBeenCalledWith('/conversations/left/messages', expect.objectContaining({ content: 'Two' }))
  expect(chat).toHaveBeenCalledTimes(1)
})

test('the form says how often a frequent routine runs, only while the number is one it takes', () => {
  expect([5, 7, 59].map((every_minutes) => oftenText({ every_minutes })?.match(/up to \d+ times/)?.[0])).toEqual(['up to 288 times', 'up to 205 times', 'up to 24 times'])
  for (const s of [{ every_minutes: 0 }, { every_minutes: 4 }, { every_minutes: 60 }, { time: '09:00', days: [0] }]) expect(oftenText(s)).toBeNull()
})
