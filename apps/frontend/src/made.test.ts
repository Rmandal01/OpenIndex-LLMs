import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { ToolRun } from './api'
import { Row } from './Library'
import { byAge, itemsIn, linksIn, type Reply } from './made'

let seq = 1000
const reply = (content: string, tools: Partial<ToolRun>[] = [], created_at = new Date(Date.UTC(2026, 11, 27) + seq).toISOString()) =>
  ({ seq: seq--, id: `m${seq}`, conversation_id: 'c', created_at, content, tools: tools.map((t) => ({ app: 'Google Docs', args: {}, status: 'done', ...t })) }) as Reply
const made = (id: string, title?: string) => ({ made: { id, kind: 'document' }, args: title ? { title } : {} })
const doc = (id: string) => `https://docs.google.com/document/d/${id}/edit`

test('finds the links that the chat shows, and none in code', () => {
  const text = 'See [the *plan*](https://a.test/x), https://b.test and www.c.test.\n\n`https://code.test`\n\n```\n[no](https://fence.test)\n```\n\n![Chart](https://d.test/c.png)'
  expect(linksIn(text)).toEqual([
    { url: 'https://a.test/x', title: 'the plan' }, { url: 'https://b.test', title: 'https://b.test' },
    { url: 'http://www.c.test', title: 'www.c.test' }, { url: 'https://d.test/c.png', title: 'Chart' },
  ])
})

test('only web pages count', () => {
  expect(linksIn('[a](javascript:alert(1)) [b](data:text/html,x) [c](mailto:a@b.test) [d](/api/quit) [e](#x) [f](file:///etc/passwd) <a href="https://raw.test">g</a>')).toEqual([])
})

test('documents come from the steps, each address once, with the newest reply and a title from an older one', () => {
  const now = reply(`Changed [it](${doc('A')}?tab=t.0). Also https://x.test`, [made('B')])
  const before = reply('Done', [made('B', 'Trip notes'), made('A', 'Plan'), { ...made('C', 'Failed'), status: 'error' }])
  expect(itemsIn([now, before]).map((i) => [i.url, i.title, i.reply.id])).toEqual([
    [doc('B'), 'Trip notes', now.id], [`${doc('A')}?tab=t.0`, 'it', now.id], ['https://x.test', 'https://x.test', now.id],
  ])
})

test('a branch has copies with the old dates and a higher seq: the original counts, and what is really newest comes first', () => {
  const at = (day: number) => `2026-12-${day}T10:00:00.000Z`
  const copy = { ...reply('https://a.test and https://b.test', [], at(21)), conversation_id: 'branch' }
  const newer = reply('https://b.test', [], at(24))
  const original = reply('https://a.test and https://b.test', [], at(21))
  expect(itemsIn([copy, newer, original]).map((i) => [i.url, i.reply.id])).toEqual([['https://b.test', newer.id], ['https://a.test', original.id]])
})

test('a reply that the parser gives up on has only its documents, and the others stay', () => {
  const text = '> '.repeat(10000) + '[a](https://a.test)'
  expect(() => linksIn(text)).toThrow()
  expect(itemsIn([reply(text, [made('A', 'Plan')]), reply('https://b.test')]).map((i) => i.url)).toEqual([doc('A'), 'https://b.test'])
}, 30_000) // on a busy computer the parser takes seconds to give up

test('groups by day', () => {
  const now = new Date(2026, 11, 27, 9)
  const at = (day: number, hour = 12) => reply('https://x.test/' + day, [], new Date(2026, 11, day, hour).toISOString())
  const groups = byAge(itemsIn([at(27, 0), at(26, 23), at(21, 0), at(20, 23)]), now)
  expect(groups.map(([age, items]) => [age, items.length])).toEqual([['Today', 1], ['This week', 2], ['Older', 1]])
})

test('a title from outside is shown as it is, and beside it the place it leads to', () => {
  const row = (url: string, title: string) => renderToStaticMarkup(createElement(Row, { item: { url, title, reply: reply('') }, onShow: () => {} }))
  const html = row('https://evil.test/a', '<b>google.com</b>\n‮x' + 'y'.repeat(500))
  expect(html).toContain('&lt;b&gt;google.com&lt;/b&gt; \\u{202e}x')
  expect(html).toContain('(<bdi dir="ltr">evil.test</bdi>)')
  expect(html).not.toMatch(/‮|y{120}/)
  expect(row(doc('A'), 'Plan')).not.toContain('docs.google.com</bdi>')
  expect(row('https://a.test/page', '')).toContain('<bdi>a.test/page</bdi>')
  const long = `https://accounts.google.com.${'a'.repeat(60)}.${'b'.repeat(60)}.evil.test/login`
  expect(row(long, long)).toContain(`(<bdi dir="ltr">${new URL(long).host}</bdi>)`)
})
