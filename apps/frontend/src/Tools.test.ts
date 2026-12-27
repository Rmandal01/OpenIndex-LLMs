import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { ToolRun } from './api'
import { parts, ReplyBody, ToolCard } from './Tools'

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

const reply = (...tools: Partial<ToolRun>[]) => renderToStaticMarkup(createElement(ReplyBody, {
  text: '', tools: tools.map((more, i) => ({ id: `r${i}`, app: 'Google Drive', tool: 'create_file', args: {}, at: 0, name: 'n', status: 'done' as const, result: '', ...more })),
}))
const outside = (html: string) => html.replace(/<details.*?<\/details>/gs, '')

test('a file that was created or edited opens without a click on the step, once for each file', () => {
  const made = { id: 'n1', kind: 'document' as const }
  const edit = { app: 'Google Docs', tool: 'update_doc', args: { documentId: 'n1' } }
  expect(outside(reply({ made }))).toContain('href="https://docs.google.com/document/d/n1/edit"')
  expect(outside(reply({ made }, edit, edit)).match(/<a /g)).toHaveLength(1)
  expect(outside(reply({ made }, { ...edit, args: { documentId: 'n2' } })).match(/<a /g)).toHaveLength(2)
  expect(outside(reply({ made }, { ...edit, status: 'error' })).match(/<a /g)).toHaveLength(1)
  for (const bad of [{ id: '../x', kind: 'document' }, { id: 'a', kind: 'toString' }, { id: 'a', kind: 'event' }, { id: 5, kind: 'document' }]) expect(reply({ made: bad as never })).not.toContain('<a ')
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

test('apps that an agent turned on for itself are all named', () => {
  const run = { app: 'Index', tool: 'connect_app', args: { app: 'Google Drive' }, alone: true }
  expect(reply({ ...run, also: ['Google Docs', 'Google Sheets'] })).toContain('>Turned on Google Drive, Google Docs and Google Sheets<')
  expect(reply(run)).toContain('>Turned on Google Drive<')
  expect(reply({ ...run, alone: undefined })).not.toContain('Turned on')
})

test('quiet steps in a row are one part, and what needs the user stands alone', () => {
  const run = (id: string, at: number, status: ToolRun['status'] = 'done', more: Partial<ToolRun> = {}): ToolRun =>
    ({ id, app: 'Gmail', tool: 't', args: {}, at, name: 'n', status, result: '', ...more })
  const shape = (text: string, ...tools: ToolRun[]) =>
    parts(text, tools).map((p) => ('text' in p ? p.text : 'run' in p ? p.run.id : p.steps.map((r) => r.id)))
  expect(shape('Hi. Then.', run('a', 3), run('b', 3, 'denied'), run('c', 9, 'stopped'))).toEqual(['Hi.', ['a', 'b'], ' Then.', ['c']])
  expect(shape('', run('a', 0), run('b', 0, 'error'), run('c', 0), run('d', 0, 'running'), run('e', 0, 'waiting'))).toEqual([['a'], 'b', ['c'], 'd', 'e'])
  expect(shape('A\n\n', run('a', 1), run('b', 3))).toEqual(['A', ['a', 'b']]) // an empty line between them isn't text
  expect(shape('', run('a', 0), run('h', 0, 'done', { app: 'Index', tool: 'hand_off' }), run('b', 0))).toEqual([['a'], 'h', ['b']])
  expect(shape('Only text')).toEqual(['Only text'])
})

test('finished steps fold into one line that says how many were declined, and hides no result', () => {
  const html = reply({}, { status: 'denied' }, { made: { id: 'n1', kind: 'document' }, args: { title: 'Plan\u202e' } }, { status: 'error', result: 'No access' })
  expect(html).toMatch(/aria-expanded="false"[^>]*>.*?3 steps, 1 declined/)
  expect(html).toContain(' hidden=""')
  const after = html.slice(html.lastIndexOf('</details></div></div>')) + html
  for (const text of ['>Plan\\u{202e}<', '>Google Drive<', 'Open the document', '>No access<']) expect(after).toContain(text)
  expect(reply({})).not.toContain('1 step')
})

test('what was made has a box with its title, and a file that was only edited a plain link', () => {
  const made = { id: 'n1', kind: 'document' }
  const edit = { app: 'Google Docs', tool: 'update_doc', args: { documentId: 'n1' } }
  expect(reply({ made }, edit)).toContain('>New document<') // told by the call that made it, though the link follows the last step
  expect(reply(edit)).not.toContain('New document')
  expect(outside(reply(edit))).toContain('Open the document')
  const event = reply({ app: 'Google Calendar', made: { id: 'e', kind: 'event' }, args: { summary: 'Lunch' } })
  expect(event).toContain('>Lunch<')
  expect(event).not.toContain('<a ')
  expect(reply({ made: { id: 'e', kind: 'toString' } })).not.toContain('New ')
})

test('a step done another way folds in like a finished one', () => {
  const html = reply({ status: 'error', other_way: true, result: 'Create it empty first.' }, {})
  expect(html).toContain('>2 steps<')
  expect(outside(html)).not.toContain('Create it')
})

test('an agent that gave itself more access says so outside the folded steps', () => {
  const html = reply({}, { app: 'Index', tool: 'connect_app', args: { app: 'Google Drive' }, alone: true }, {})
  expect(html).toContain('Turned on Google Drive')
  expect(html).not.toContain(' steps')
})

test('after a refusal, the page says once how to allow it after all', () => {
  const said = (...runs: Partial<ToolRun>[]) => outside(reply(...runs)).match(/Not done\. Write a message/g)?.length
  expect(said({}, { status: 'denied' }, { status: 'denied' }, { status: 'error' }, { status: 'denied' })).toBe(1)
  expect(said({}, { status: 'stopped' })).toBe(undefined)
})

test('a line for steps that all did not finish has no check mark', () => {
  const line = (...runs: Partial<ToolRun>[]) => reply(...runs).match(/<button.*?<\/button>/)![0]
  const no = { status: 'denied' as const }
  expect(line(no, no)).toContain('2 steps declined')
  expect(line(no, no)).not.toContain('lucide-check')
  expect(line(no, { status: 'stopped' })).toContain('2 steps, 1 declined, 1 stopped')
  expect(line(no, {})).toContain('lucide-check')
  expect(line(...Array(3).fill({ status: 'stopped', skipped: true }))).toContain('3 steps not run')
})

test("a call that a new message kept from running says so, and isn't called stopped", () => {
  const html = reply({ status: 'stopped', skipped: true }, { status: 'stopped' }, {})
  expect(html).toContain('3 steps, 1 not run, 1 stopped')
  expect(html.match(/>Not run</g)).toHaveLength(1)
})
