import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { ToolRun } from './api'
import { Behind, doing, leftOpen, ReplyBody, ToolCard } from './Tools'

const card = (more: Partial<ToolRun>) => renderToStaticMarkup(createElement(ToolCard, {
  run: { id: 'r', app: 'Gmail', tool: 'create_draft', args: {}, at: 0, name: 'n', status: 'waiting', result: '', ...more },
}))

test('a tool that must always ask offers no "Always allow", and says why', () => {
  const html = card({ can_always_allow: false })
  expect(html).not.toContain('Always allow')
  expect(html).toContain('This kind of change in Google asks every time.')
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

const run = (more: Partial<ToolRun>, i = 0): ToolRun => ({ id: `r${i}`, app: 'Google Drive', tool: 'create_file', args: {}, at: 0, name: 'n', status: 'done', result: '', ...more })
const reply = (text: string, ...tools: Partial<ToolRun>[]) => renderToStaticMarkup(createElement(ReplyBody, { text, tools: tools.map(run), finished: true }))
const made = { id: 'n1', kind: 'document' }

test('a finished reply is only its text, whatever the agent did for it', () => {
  const html = reply('Two mails are new.', { app: 'Gmail', tool: 'search_threads' }, { status: 'denied' }, { status: 'error', result: 'No access' }, { app: 'Index', tool: 'hand_off', args: { to: 'Bo', task: 'x' } })
  expect(html.replace(/<[^>]*>/g, '').trim()).toBe('Two mails are new.')
  expect(html).not.toMatch(/<(button|details|svg)/)
})

test('what needs the user stands where it happened, and goes once it is answered', () => {
  const html = reply('First. Then.', { at: 6, status: 'waiting' })
  expect(html.indexOf('First.')).toBeLessThan(html.indexOf('Allow once'))
  expect(html.indexOf('Allow once')).toBeLessThan(html.indexOf('Then.'))
  expect(reply('First. Then.', { at: 6, status: 'running' })).not.toContain('Allow once')
})

test('a file it made has one link, unless the text has it already', () => {
  const edit = { app: 'Google Docs', tool: 'update_doc', args: { documentId: 'n1' } }
  const html = reply('Done.', { made, args: { title: 'Plan\u202e' } }, edit, { ...edit, document: { title: '', others: false } })
  expect(html.match(/<a /g)).toHaveLength(1)
  expect(html).toMatch(/href="https:\/\/docs\.google\.com\/document\/d\/n1\/edit" target="_blank" rel="noopener noreferrer"><bdi>Plan\\u\{202e\}<\/bdi>/)
  expect(reply('Here: https://docs.google.com/document/d/n1/edit', { made }).match(/<a /g)).toHaveLength(1) // the one in the text
  expect(reply('[Here](https://evil.example/n1)', { made }).match(/<a /g)).toHaveLength(2)
  expect(reply('', { ...edit, document: { title: '', others: true } })).toContain('Open the document')
  expect(reply('', { app: 'Google Docs', tool: 'read_doc', args: { documentId: 'n1' } })).not.toContain('<a ') // only read
  expect(reply('', { made, status: 'error' })).not.toContain('<a ')
  for (const bad of [{ id: '../x', kind: 'document' }, { id: 'a', kind: 'toString' }, { id: 'a', kind: 'event' }, { id: 5, kind: 'document' }]) expect(reply('', { made: bad as never })).not.toContain('<a ')
})

test('steps that failed or were not done are counted, whatever the reply claims', () => {
  const open = (...tools: Partial<ToolRun>[]) => leftOpen(tools.map(run))
  expect(open({}, { status: 'error', other_way: true })).toBe(null)
  expect(open({ status: 'error' })).toBe("1 step didn't work")
  expect(open({ status: 'denied' }, {})).toBe("1 step wasn't done")
  expect(open({ status: 'stopped', skipped: true }, { status: 'error' })).toBe("2 steps weren't done")
  expect(open({ status: 'stopped', skipped: true }, { status: 'stopped', skipped: true })).toBe('Stopped when you wrote. Nothing was done.')
  expect(open({}, { status: 'stopped', skipped: true })).toBe("1 step wasn't done")
  expect(open({ status: 'stopped', skipped: true, connect: { name: 'Gmail', agent: 'Ada', connected: false } })).toBe("1 step wasn't done") // an older sign-in may have ended
  expect(open({ status: 'stopped' })).toBe("1 step wasn't finished") // it may have had its effect
  expect(open({ status: 'denied' }, { status: 'stopped' }, { status: 'error' })).toBe("3 steps weren't finished")
  expect(open({ status: 'error' }, {})).toBe("1 step didn't work") // the second may have been about another file
})

test('the details show every step with its tool, state and result, and the model', () => {
  const html = renderToStaticMarkup(createElement(Behind, { id: 'b', model: 'gemini, 5 tokens in', tools: [
    { app: 'Gmail', tool: 'search_threads', result: 'Two' }, { status: 'denied' as const }, { status: 'error' as const, result: 'No access' }, { status: 'stopped' as const, skipped: true },
    { app: 'Index', tool: 'connect_app', args: { app: 'Google Drive' }, alone: true, also: ['Google Docs'] },
    { app: 'Index', tool: 'connect_app', args: { app: 'Google Sheets' }, alone: true, app_id: 's' },
  ].map(run) }))
  for (const text of ['search_threads', '>Two<', '>Declined<', '>Failed<', '>No access<', '>Not run<', '>Turned on Google Drive and Google Docs<', '>Loaded Google Sheets for this chat<', '>gemini, 5 tokens in<']) expect(html).toContain(text)
})

test('while it works, plain words say what it does, never a tool name', () => {
  const says = (app: string, tool: string, args = {}) => doing(run({ app, tool, args }))
  expect(says('Gmail', 'search_threads')).toBe('reading your mail')
  expect(says('Google Drive', 'create_file', { contentMimeType: 'application/vnd.google-apps.document' })).toBe('creating a document')
  expect(says('Google Sheets', 'update_values')).toBe('working on a spreadsheet')
  expect(says('Notion\u202e', 'some_tool')).toBe('working in Notion\\u{202e}')
  expect(says('Index', 'some_tool')).toBe('working')
})

test('an approval for the whole reply says so, and why it is needed', () => {
  const html = card({ app: 'Google Docs', args: { documentId: 'a' }, can_always_allow: false, for_reply: true, why: 'Not made\u202e here.', document: { title: '<b>Plan\u202e\nx', others: false } })
  for (const text of ['>Allow for this reply<', ' until this reply ends.', '>&lt;b&gt;Plan\\u{202e}\\nx<', '>Not made\\u{202e} here.<']) expect(html).toContain(text)
  for (const text of ['Allow once', 'every time', 'Auto review', 'Others may']) expect(html).not.toContain(text)
  expect(card({ for_reply: true, document: { title: 'x'.repeat(300), others: false } })).toContain(`${'x'.repeat(200)}…</bdi>`)
  const unknown = card({ app: 'Google Sheets', args: { spreadsheetId: 'a' }, can_always_allow: false, for_reply: true, document: { title: '', others: true } })
  expect(unknown).toMatch(/Allows changes to (<!-- -->)?this spreadsheet(<!-- -->)? until this reply ends\.(<!-- -->)? Others may be able to see it\./)
})

test('a step that Index turned down for a better way is no failure', () => {
  const html = card({ status: 'error', other_way: true, result: 'Create it empty first.' })
  expect(html).toContain('Tried another way')
  for (const text of ['Failed', 'text-red']) expect(html).not.toContain(text)
  expect(html.split('</details>')[1]).not.toContain('Create it')
})

test('an app on "Always allow" that asks once says why, and nothing about Google changes', () => {
  const html = card({ app: 'Lamps', can_always_allow: false, why: 'This chat has read from your Google account.' })
  expect(html).toContain('This chat has read')
  expect(html).not.toContain('This kind of change')
})

