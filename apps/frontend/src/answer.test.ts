import { isValidElement, type ReactElement, type ReactNode } from 'react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import type { ToolRun } from './api'

const states: unknown[] = [] // of the one card that is up, kept between its renders
let next = 0
vi.mock('react', async (real) => ({
  ...await real<typeof import('react')>(),
  useId: () => 'id',
  useState: (first: unknown) => {
    const i = next++
    if (!(i in states)) states[i] = typeof first === 'function' ? first() : first
    return [states[i], (v: unknown) => { states[i] = v }]
  },
}))
const { Question } = await import('./Tools')

const all = (node: ReactNode): ReactElement<{ children?: ReactNode; disabled?: boolean; onClick?: () => Promise<void> }>[] =>
  Array.isArray(node) ? node.flatMap(all) : isValidElement<{ children?: ReactNode }>(node) ? [node, ...all(node.props.children)] : []
const card = (run: ToolRun) => { next = 0; return all(Question({ run, agent: 'Ada' })) }
const button = (run: ToolRun, name: string) => card(run).find((e) => e.type === 'button' && e.props.children === name)!
const said = (run: ToolRun) => card(run).flatMap((e) => e.type === 'p' && (e.props as { role?: string }).role ? [(e.props as { role?: string }).role, e.props.children] : [])

const step = (more: Partial<ToolRun>) => ({ id: 'r0', app: 'Index', tool: 'x', name: 'x', args: {}, at: 0, status: 'waiting', result: '', can_always_allow: false, ...more }) as ToolRun
const mail = step({ tool: 'send_draft', mail: { from: 'me@example.com', to: [{ address: 'a@example.com' }], cc: [], bcc: [], subject: 'S', text: 'T', addresses: 1 } })
const batch = step({ app: 'Gmail', batch: { do: 'move', folder: 'In', items: [{ id: 'r0', file: 'A' }, { id: 'r1', file: 'B' }] } })
const routine = step({ tool: 'create_routine', routine: { agent: 'Ada', before: null, after: null, outside: false, review: false, commands: false, awake: false } })

const sent: unknown[] = []
let answer = () => new Response('null')
beforeEach(() => {
  states.length = sent.length = 0
  const store = { getItem: () => 't', setItem: () => {} }
  vi.stubGlobal('sessionStorage', store)
  vi.stubGlobal('localStorage', store)
  vi.stubGlobal('fetch', async (_: string, o: RequestInit) => { sent.push(JSON.parse(o.body as string)); return answer() })
})
afterEach(() => { vi.unstubAllGlobals(); vi.restoreAllMocks() })
const press = async (run: ToolRun, name: string) => {
  const b = button(run, name)
  const now = performance.now()
  vi.spyOn(performance, 'now').mockReturnValue(now + 1000) // the card has been there for a while
  await b.props.onClick!()
}

test('a yes says what the card showed in full, and nothing else does', async () => {
  answer = () => new Response('null')
  const cases: [ToolRun, string, unknown][] = [
    [mail, 'Send', { decision: 'allow', shown: 'mail' }], [mail, "Don't send", { decision: 'deny' }],
    [batch, 'Yes', { decision: 'allow', shown: 'batch' }], [batch, 'No', { decision: 'deny' }],
    [routine, 'Yes', { decision: 'allow', shown: 'routine' }], [routine, 'No', { decision: 'deny' }],
    [step({ app: 'Lamps' }), 'Yes', { decision: 'allow' }], [step({ tool: 'run_command', args: { command: 'ls' } }), 'Yes', { decision: 'allow' }],
  ]
  for (const [run, name, body] of cases) {
    states.length = 0
    await press(run, name)
    expect(sent.at(-1)).toEqual(body)
  }
  for (const run of [step({ ...mail, mail: { ...mail.mail, more: 1 } as never }), step({ ...batch, batch: { ...batch.batch, more: 1 } as never })]) {
    states.length = 0
    expect(card(run).filter((e) => e.type === 'button').map((e) => e.props.children)).not.toContain(run.mail ? 'Send' : 'Yes')
  }
})

test('if Index takes no yes from this page, the card says why and can still be answered', async () => {
  const old = 'This page is older than your Index. Reload it to see the whole question.'
  answer = () => Response.json({ detail: old }, { status: 409 })
  await press(mail, 'Send')
  expect(said(mail)).toEqual(['alert', old])
  expect([button(mail, 'Send').props.disabled, button(mail, "Don't send").props.disabled]).toEqual([false, false])
  answer = () => Response.json({ detail: 'This request is no longer waiting' }, { status: 404 }) // answered elsewhere: then it's over
  await press(mail, 'Send')
  expect(said(mail)).toEqual(['status', 'This request is no longer waiting'])
  expect(button(mail, 'Send').props.disabled).toBe(true)
})
