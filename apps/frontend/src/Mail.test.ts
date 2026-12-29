import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { Mail, ToolRun } from './api'
import { leftOpen, Question, ReplyBody, ToolCard } from './Tools'

const mail: Mail = { from: 'me@example.com', to: [{ address: 'anna@example.com', name: 'Anna Berg' }], cc: [{ address: 'team@example.org' }], bcc: [{ address: 'sam@example.net' }], subject: 'Re: Thursday', text: 'Hi Anna,\n\n10 works.\n\nLast words', addresses: 3 }
const step = (more: Partial<ToolRun> = {}): ToolRun => ({ id: 'r', app: 'Index', tool: 'send_draft', args: { draft_id: 'd1' }, at: 0, name: 'send_draft', status: 'waiting', result: '', can_always_allow: false, mail, ...more })
const ask = (m: Record<string, unknown> = {}, more: Partial<ToolRun> = {}) => renderToStaticMarkup(createElement(Question, { run: step({ mail: { ...mail, ...m } as Mail, ...more }), agent: 'Ada' }))
const buttons = (html: string) => [...html.matchAll(/<button[^>]*>(.*?)<\/button>/gs)].map((b) => b[1])
const plain = (html: string) => html.replace(/<[^>]*>/g, '').replace(/&#x27;/g, "'")

test('the question holds the whole email, and nothing that has to be opened or scrolled', () => {
  const long = `${'A line of text.\n'.repeat(1200)}The very end`
  const html = ask({ text: long, reply: true, outside: true, formatting_lost: true })
  for (const part of ['me@example.com', 'anna@example.com', 'team@example.org', 'sam@example.net', 'Re: Thursday', 'The very end']) expect(html).toContain(part)
  for (const part of ['Ada wants to send this draft', "It goes to 3 addresses, as a reply in a conversation, and can't be taken back.", 'This chat has read mail or files, which may have shaped this draft.', 'as plain text']) expect(plain(html)).toContain(part)
  expect(html).not.toMatch(/<details|overflow-auto|max-h-|truncate|…|<a /)
  expect(buttons(html)).toEqual(['Send', "Don&#x27;t send"])
  expect(plain(ask({ to: [{ address: 'a@b.test' }], cc: [], bcc: [], addresses: 1 }))).toContain("It goes to 1 address and can't")
  expect(plain(ask())).not.toMatch(/may have shaped|plain text|reply in/)
  expect(html.indexOf('The very end')).toBeLessThan(html.indexOf('<button'))
})

test("without all of it, it can't be sent", () => {
  const { text: _, ...cut } = mail
  const bad: unknown[] = [undefined, null, 'x', [], {}, cut, { ...mail, text: null }, { ...mail, from: '' }, { ...mail, subject: 1 }, { ...mail, to: 'a@b.test' }, { ...mail, to: [{ name: 'Anna' }] }, { ...mail, cc: [null] },
    { ...mail, bcc: undefined }, { ...mail, to: [], cc: [], bcc: [], addresses: 0 }, { ...mail, addresses: 4 }, { ...mail, addresses: '3' }, { ...mail, attachments: ['a.pdf'] }, { ...mail, to: [{ address: 'a@b.test', group: true }] }, { ...mail, outside: 'yes' }]
  for (const m of bad) {
    const html = renderToStaticMarkup(createElement(Question, { run: step({ mail: m as Mail, can_always_allow: true }), agent: 'Ada' }))
    expect(buttons(html), JSON.stringify(m)).toEqual(["Don&#x27;t send"])
    expect(plain(html)).toContain('show you all of this email')
  }
  // Only Index's own step gets this question: an app can name a tool the same
  expect(ask({}, { app: 'Gmail' })).not.toContain('wants to send this draft')
})

test('it warns first if the same email may have gone out before, and Send stays', () => {
  const at = (days: number) => { const d = new Date(); d.setDate(d.getDate() - days); d.setHours(14, 5, 0, 0); return d.toISOString() }
  const said = (html: string) => /may already have gone out (.*?)\. Look in Sent first\./.exec(plain(html))?.[1]
  const html = ask({ maybe_sent: at(0) })
  expect(said(html)).toBe('at 14:05')
  expect(plain(html).indexOf('An email with this subject to the same people')).toBeLessThan(plain(html).indexOf('It goes to'))
  expect(buttons(html).map(plain)).toEqual(['Send', "Don't send"])
  expect(said(ask({ maybe_sent: at(1) }))).toMatch(/^on [A-Z][a-z]{2} \d{1,2}(, \d{4})? at 14:05$/)
  expect(said(ask({ maybe_sent: at(800) }))).toMatch(/^on [A-Z][a-z]{2} \d{1,2}, \d{4} at 14:05$/)
  expect(ask()).not.toContain('Look in Sent first')
  for (const maybe_sent of ['', 'today', '14:05', '2026-13-45T99:05:00.000Z', '2026-12-29T14:05:00', 5, null, true, {}]) expect(buttons(ask({ maybe_sent })).map(plain)).toEqual(["Don't send"])
})

test('a name from the draft never stands for the address', () => {
  const html = plain(ask({ to: [{ address: 'sam@examp1e.com', name: 'sam@example.com', misleading: true }, { address: 'x@bücher.test', ascii: 'x@xn--bcher-kva.test', name: 'A\u202eB\nTo: z@z.test' }] }))
  expect(html).toContain('sam@examp1e.comThe draft gives another address as the name: “sam@example.com”')
  expect(html).toContain('x@bücher.test (written out: x@xn--bcher-kva.test) named “A\\u{202e}B\\nTo: z@z.test” in the draft')
  expect(ask({ text: '<b>x</b> https://evil.test \u200b', subject: 'a\nb' })).toMatch(/a\\nb[\s\S]*&lt;b&gt;x&lt;\/b&gt; https:\/\/evil\.test \\u\{200b\}/)
})

test('the name it goes out under is shown like the others', () => {
  const html = plain(ask({ from_name: 'Bank of X, security' }))
  expect(html).toContain('me@example.com named “Bank of X, security” in the draft')
  expect(plain(ask({ from_name: 'help@bank.test', from_misleading: true }))).toContain('me@example.comThe draft gives another address as the name: “help@bank.test”')
  expect(buttons(ask({ from_name: 7 }))).toHaveLength(1)
  expect(plain(ask({ from: 'me@bücher.test', from_ascii: 'me@xn--bcher-kva.test' }))).toContain('me@bücher.test (written out: me@xn--bcher-kva.test)')
  const all = '\u202e\u05d0'
  expect(ask({ from_name: all, subject: all, text: `a\n${all}`, to: [{ address: 'a@b.test', name: all }] }).split('<bdi>\\u{202e}\u05d0</bdi>')).toHaveLength(4)
  expect(ask({ text: `a\n${all}` })).toContain('<bdi>a\n\\u{202e}\u05d0</bdi>')
})

test('afterwards the chat says how it ended, by what Index recorded', () => {
  const { text: _, ...rest } = mail
  const reply = (more: Partial<ToolRun>) => renderToStaticMarkup(createElement(ReplyBody, { text: 'Done.', tools: [step({ status: 'done', mail: rest, ...more })], finished: true }))
  expect(plain(reply({ sent: 'yes' }))).toContain('Email sent to 3 addresses')
  expect(plain(reply({ sent: 'yes', mail: undefined }))).toMatch(/Email sent(?! to)/)
  const no = reply({ sent: 'no', status: 'error', result: 'The user can look', not_sent: 'attachment', help: 'drafts' })
  expect(plain(no)).toContain("something else that Index can't show you. You can send it in Gmail.Open Drafts in Gmail")
  expect(plain(no)).not.toContain('The user')
  expect(plain(reply({ sent: 'no', status: 'error', not_sent: 'already', help: 'sent' }))).not.toContain("wasn't sent")
  for (const not_sent of ['toString', 'new', undefined]) expect(plain(reply({ sent: 'no', status: 'error', not_sent }))).toContain("The email wasn't sent.")
  expect(plain(reply({ sent: 'maybe', status: 'running' }))).not.toContain('may have been') // it's still at it
  expect(plain(reply({ sent: 'maybe', status: 'stopped' }))).toContain('may have been sent')
  expect(no).toContain('href="https://mail.google.com/mail/#drafts"')
  expect(reply({ sent: 'maybe', status: 'error', help: 'sent' })).toContain('may have been sent')
  expect(reply({ sent: 'no', help: 'https://evil.test' })).not.toMatch(/evil|<a /)
  expect(reply({ sent: 'toString' as 'yes' })).not.toContain('email')
  expect(reply({ sent: 'yes', app: 'Gmail' })).not.toContain('Email sent')
  expect(leftOpen([step({ status: 'denied', sent: 'no' })])).toBeNull() // it's said already
  expect(leftOpen([step({ status: 'stopped' })])).not.toBeNull()
  const card = renderToStaticMarkup(createElement(ToolCard, { run: step({ status: 'done', sent: 'yes', mail: rest }) }))
  for (const part of ['anna@example.com', 'Re: Thursday']) expect(card).toContain(part)
})
