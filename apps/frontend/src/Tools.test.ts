import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { ToolRun } from './api'
import { ToolCard } from './Tools'

const card = (more: Partial<ToolRun>) => renderToStaticMarkup(createElement(ToolCard, {
  run: { id: 'r', app: 'Gmail', tool: 'create_draft', args: {}, at: 0, name: 'n', status: 'waiting', result: '', ...more },
}))

test('a tool that must always ask offers no "Always allow", and says why', () => {
  const html = card({ can_always_allow: false })
  expect(html).not.toContain('Always allow')
  expect(html).toContain('Changes in Google apps always ask.')
  expect(html).toContain('Allow once')
})

test('other tools, and those in older chats, still offer it', () => {
  for (const html of [card({ can_always_allow: true }), card({})]) {
    expect(html).toContain('Always allow')
    expect(html).not.toContain('Google')
  }
})

test("Index's own tools say nothing about Google", () => {
  const html = card({ app: 'Index', tool: 'run_command', args: { command: 'ls' }, can_always_allow: false })
  expect(html).not.toContain('Always allow')
  expect(html).not.toContain('Google')
})

const doc = (args: Record<string, unknown>, more: Partial<ToolRun> = {}) => card({ app: 'Google Docs', tool: 'update_doc', args, ...more })

test("hidden characters can't make a text look like another one", () => {
  const textContent = 'Pay \u202e001\u202c dollars\u200b to\u2028Ada\u3164'
  for (const html of [card({ args: { textContent } }), card({ args: { a: [textContent] }, result: textContent, status: 'done' }), card({ args: { [textContent]: 1 } })]) {
    expect(html).toContain('Pay \\u{202e}001\\u{202c} dollars\\u{200b} to\\u{2028}Ada\\u{3164}')
    expect(html).not.toMatch(/[\u202e\u202c\u200b\u2028\u3164]/)
  }
})

test('a text keeps its line breaks and quotes, in a box of its own', () => {
  const html = card({ args: { textContent: 'One "why"\n\ntitle\nTwo \\n\n', title: '' } })
  expect(html).toMatch(/<pre[^>]*>One &quot;why&quot;\n\ntitle\nTwo \\n\n\n<\/pre>/)
  expect(html.match(/<dt[^>]*>[^<]*/g)!.map((t) => t.replace(/.*>/, ''))).toEqual(['textContent', 'title'])
  expect(html).toContain('empty text')
})

test('nothing of the input is left out or rendered', () => {
  const html = doc({ requests: [{ insertText: { location: { index: 37 }, text: '<img src=x> **b**' } }, {}], n: null, b: false, rows: [['a', 1], ['x\ny']], 'a\nb': 's' })
  for (const part of ['insertText', 'location', '>37<', '&lt;img src=x&gt; **b**', '>{}<', '>null<', '>false<', '[&quot;a&quot;,1]', '>x\ny<', '>a\\nb<']) expect(html).toContain(part)
  expect(card({ args: {} })).toContain('>{}<')
})

test('a Google file opens at our own address, and only for a plain id', () => {
  expect(doc({ documentId: '1aB_-9' })).toMatch(/<a [^>]*href="https:\/\/docs\.google\.com\/document\/d\/1aB_-9\/edit" target="_blank" rel="noopener noreferrer">Open the document</)
  expect(card({ app: 'Google Sheets', args: { spreadsheetId: 'a' } })).toContain('/spreadsheets/d/a/edit')
  expect(card({ app: 'Google Slides', args: { presentationId: 'a' } })).toContain('/presentation/d/a/edit')
  for (const documentId of ['', '../x', 'a/b', 'a?b', 'a\n', '\u00e9', 5, null, ['a']]) expect(doc({ documentId })).not.toContain('<a ')
  expect(card({ app: 'Lamps', args: { documentId: 'a' } })).not.toContain('<a ')
})

test('a failed call says why without a click, briefly', () => {
  const why = (html: string) => html.split('</details>')[1]
  expect(why(card({ status: 'error', result: 'Sign in\u202e again.' }))).toContain('>Sign in\\u{202e} again.<')
  expect(why(card({ status: 'error', result: 'x'.repeat(500) }))).toContain(`>${'x'.repeat(200)}…<`)
  for (const status of ['done', 'denied', 'stopped'] as const) expect(why(card({ status, result: 'Fine' }))).not.toContain('Fine')
})

test("hidden characters show in Auto review's reason and the tool's name too", () => {
  const html = card({ reason: 'Sends\u202e it.', tool: 'read\u200b_mail' })
  expect(html).toContain('Auto review: Sends\\u{202e} it.')
  expect(html.match(/read\\u\{200b\}_mail/g)).toHaveLength(2) // in the title line and on Always allow
  expect(html).not.toMatch(/[\u202e\u200b]/)
})

test("letters written from right to left can't change the order of a list", () => {
  for (const letter of ['\u05d0', '\u0627', '\ufb1d', '\u{1e900}']) {
    const html = card({ args: { values: [letter, '100', '5'] } })
    for (const text of [letter, '100', '5']) expect(html).toMatch(new RegExp(`<pre[^>]*>${text}</pre>`, 'u'))
  }
})

test('a field without a name is not left unmarked', () => {
  expect(card({ args: { '': 'x' } })).toMatch(/<dt[^>]*>&quot;&quot;<\/dt>/)
})
