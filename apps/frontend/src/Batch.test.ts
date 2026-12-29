import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { BatchItem, ToolRun } from './api'
import { leftOpen, Question, ReplyBody } from './Tools'

const mails = (n: number, more: Partial<BatchItem> = {}): BatchItem[] => Array.from({ length: n }, (_, i) => ({ id: `r${i}`, subject: `Subject ${i}`, from: `a${i}@example.com`, date: '2026-12-27T12:00:00+00:00', ...more }))
const step = (batch: unknown, more: Partial<ToolRun> = {}) => ({ id: 'r0', app: 'Gmail', google: 'gmail', tool: 'unlabel_thread', name: 'x', args: {}, at: 0, status: 'waiting', result: '', can_always_allow: false, batch, ...more }) as ToolRun
const ask = (batch: unknown, more: Partial<ToolRun> = {}) => renderToStaticMarkup(createElement(Question, { run: step(batch, more), agent: 'Ada' }))
const buttons = (html: string) => [...html.matchAll(/<button[^>]*>(.*?)<\/button>/gs)].map((b) => b[1])
const plain = (html: string) => html.replace(/<[^>]*>/g, '').replace(/&#x27;/g, "'")

test('one question lists every step, with nothing to open or scroll, and offers no more than this once', () => {
  const html = ask({ do: 'archive', items: mails(20) }, { can_always_allow: true })
  for (let i = 0; i < 20; i++) for (const part of [`Subject ${i}<`, `a${i}@example.com`]) expect(html).toContain(part)
  expect(plain(html)).toContain('Let Ada archive 20 emails?')
  expect(plain(html)).toContain('From a0@example.com, Sun, Dec 27, 2026')
  expect(plain(html)).toContain('They leave your inbox and stay in Gmail. Your yes counts once, for exactly these. A no counts for all of them.')
  expect(html).not.toMatch(/<details|overflow-auto|max-h-|truncate|…/)
  expect(buttons(html)).toEqual(['Yes', 'No'])
  expect(plain(ask({ do: 'mark_read', items: [...mails(1, { count: 5, subject: '' }), { ...mails(2)[1] }] }))).toMatch(/mark 2 conversations as read\?.*No subject5 emails, the newest from a0@example\.com/)
  expect(plain(ask({ do: 'rename', items: [{ id: 'r0', file: 'Old', title: 'New' }, { id: 'r1', file: 'B', title: 'C' }] }))).toMatch(/rename 2 files\?.*OldNew name: NewBNew name: C/)
  expect(plain(ask({ do: 'move', folder: 'In‮voices', items: [{ id: 'r0', file: 'A\nB' }, { id: 'r1', file: 'x'.repeat(300) }] }))).toMatch(/move 2 files into the folder In\\u\{202e\}voices\?.*A\\nBx{300}/)
})

test("what can't be shown in full can't be allowed", () => {
  const items = mails(3)
  const files = [{ id: 'r0', file: 'A' }, { id: 'r1', file: 'B' }]
  const bad: unknown[] = [null, 'x', [], {}, { do: 'delete', items }, { do: 'toString', items }, { do: 'archive', items: mails(1) }, { do: 'archive', items: {} }, { do: 'archive', items, folder: 'A' }, { do: 'archive', items, more: 1 },
    { do: 'archive', items: [...items, null] }, { do: 'archive', items: [...items, items[1]] }, { do: 'archive', items: items.slice(1) }, { do: 'archive', items: mails(3, { from: '' }) }, { do: 'archive', items: mails(3, { date: 'soon' }) },
    { do: 'archive', items: mails(3, { count: 1 }) }, { do: 'archive', items: [...items, { id: 'r9', from: 'a@b.test', date: items[0].date }] }, { do: 'archive', items: [...items, { ...items[0], id: 'r9', attachments: 2 }] },
    { do: 'archive', items: files }, { do: 'move', items: files }, { do: 'move', folder: '', items: files }, { do: 'rename', items: files }]
  for (const batch of bad) {
    const html = ask(batch, { can_always_allow: true })
    expect(buttons(html), JSON.stringify(batch)).toEqual(['No'])
    expect(plain(html)).toContain("can't allow it here")
  }
  expect(buttons(ask(undefined))).toContain('Yes') // a step of its own keeps its question
})

test('afterwards it says which ones worked', () => {
  const end = (outcomes: (BatchItem['outcome'])[], finished = true, status: ToolRun['status'] = 'done') =>
    plain(renderToStaticMarkup(createElement(ReplyBody, { text: '', finished, tools: [step({ do: 'archive', items: mails(outcomes.length).map((m, i) => ({ ...m, ...(outcomes[i] && { outcome: outcomes[i] }) })) }, { status })] })))
  expect(end(['done', 'done'])).toBe('2 emails archived')
  expect(end(['done', 'failed', 'done'])).toBe("2 of 3 emails archivedDidn't work:Subject 1")
  expect(end(['done', undefined, 'not_done'], true, 'done')).toBe('1 of 3 emails archivedNot done:Subject 2May have been archived:Subject 1')
  expect(end(['done', undefined], false)).toBe('') // still at it
  expect(end(['not_done', 'not_done'], true, 'denied')).toBe('') // said at the end of the reply
})

test('what Index left alone after the yes says why, in words for the user', () => {
  const items = mails(4).map((m, i) => ({ ...m, outcome: i ? 'failed' : 'done' }) as BatchItem)
  const other = (id: string, not_done?: string) => step(undefined, { id, status: 'error', result: 'Make the same call again', not_done })
  const html = plain(renderToStaticMarkup(createElement(ReplyBody, { text: '', finished: true, tools: [step({ do: 'archive', items }, { status: 'done' }), other('r1', 'new_mail'), other('r2'), other('r3', 'toString')] })))
  expect(html).toBe("1 of 4 emails archivedDidn't work:Subject 1: left alone, because a new email came in after you were askedSubject 2Subject 3")
})

test('one step that Index left alone after the yes says so in the reply, with its name and why', () => {
  const alone = (more: Partial<ToolRun>) => step(undefined, { status: 'error', result: 'Make the same call again', not_done: 'new_mail', names: { subject: 'Lunch', from: 'a@example.com', count: 4 }, ...more })
  const said = (...tools: ToolRun[]) => [plain(renderToStaticMarkup(createElement(ReplyBody, { text: '', finished: true, tools }))), leftOpen(tools)]
  expect(said(alone({}))).toEqual(['Nothing was done with Lunch, because a new email came in after you were asked.', null])
  expect(said(alone({ not_done: 'not_checked', names: { subject: ' ' } }))).toEqual(["Nothing was done with this conversation, because Index couldn't check whether a new email had come in.", null])
  expect(said(alone({ google: 'drive', not_done: 'moved_on', names: { file: 'Plan', folder: 'Old' } }))).toEqual(['Nothing was done with Plan, because who can open it or the folder may have changed after you were asked.', null])
  expect(said(alone({ google: 'calendar', not_done: 'event_changed', names: { title: 'Lunch', guests: [] } }))).toEqual(['Nothing was done with Lunch, because it was changed after you were asked.', null])
  expect(said(alone({ google: 'calendar', not_done: 'event_not_checked', names: { title: '' } }))).toEqual(["Nothing was done with this event, because Index couldn't check whether it had been changed.", null])
  expect(said(alone({}), alone({ id: 'r1', status: 'done', not_done: undefined }))).toEqual(['', null]) // the user was asked again
  expect(said(alone({}), alone({ id: 'r1', status: 'done', not_done: undefined, args: { threadId: 'other' } }))[0]).toContain('Nothing was done with Lunch')
  expect(said(alone({ not_done: 'from_a_newer_index' }))).toEqual(['', "1 step in Gmail didn't work"])
})

test('never tried and left alone are two things, and an unknown reason is still a failure', () => {
  const outcomes = ['done', 'failed', 'failed', 'not_done'] as const
  const items = mails(4).map((m, i) => ({ ...m, outcome: outcomes[i] }))
  const other = (id: string, status: ToolRun['status'], not_done?: string) => step(undefined, { id, status, not_done })
  const tools = [step({ do: 'archive', items }, { status: 'done' }), other('r1', 'error', 'not_checked'), other('r2', 'error', 'from_a_newer_index'), other('r3', 'denied')]
  expect(plain(renderToStaticMarkup(createElement(ReplyBody, { text: '', finished: true, tools }))))
    .toBe("1 of 4 emails archivedDidn't work:Subject 1: left alone, because Index couldn't check whether a new email had come inSubject 2Not done:Subject 3")
  expect(leftOpen([step(undefined, { status: 'error', not_done: 'from_a_newer_index' })])).toBe("1 step in Gmail didn't work")
})

test('a failure is said once: in the list, or at the end if there is no list', () => {
  const reply = (outcomes: BatchItem['outcome'][], more: object = {}, ...others: ToolRun[]) => leftOpen([
    ...outcomes.map((o, i) => step(i ? undefined : { do: 'archive', items: mails(outcomes.length).map((m, n) => ({ ...m, outcome: outcomes[n] })), ...more }, { id: `r${i}`, status: o === 'done' ? 'done' : o === 'failed' ? 'error' : o ? 'denied' : 'stopped' })), ...others])
  expect(reply(['done', 'failed', 'failed'])).toBeNull()
  expect(reply(['done', undefined, 'not_done'])).toBeNull()
  expect(reply(['done', 'failed'], {}, step(undefined, { id: 'x', status: 'error' }))).toBe("1 step in Gmail didn't work") // one of its own
  expect(reply(['not_done', 'not_done'])).toBe("2 steps weren't done") // no list then
  expect(reply(['done', 'failed', 'failed'], { from_a_newer_index: 1 })).toBe("2 steps in Gmail didn't work") // the page can't read it
})
