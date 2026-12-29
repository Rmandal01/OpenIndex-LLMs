// @ts-expect-error the page has no types for Node, and Vitest empties imported CSS
import { readFileSync } from 'node:fs'
import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test, vi } from 'vitest'
import type { App, ToolRun } from './api'
import { Connecting } from './ConnectCard'
import { tooSoon } from './NeedsOk'
import { Behind, doing, Ended, leftOpen, Question, ReplyBody, SignInAgain, switched, ToolCard, workingOn } from './Tools'

const card = (more: Partial<ToolRun>, agent = 'Ines') => {
  const run = { id: 'r', app: 'Gmail', tool: 'create_draft', args: {}, at: 0, name: 'n', status: 'waiting' as const, result: '', ...more }
  return renderToStaticMarkup(run.status === 'waiting' ? createElement(Question, { run, agent }) : createElement(ToolCard, { run }))
}
/** What the question says, without tags. */
const question = (html: string) => /<p id="[^"]*-question"[^>]*>(.*?)<\/p>/s.exec(html)![1].replace(/<[^>]*>/g, '').replace(/&quot;/g, '"').replace(/&#x27;/g, "'")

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
  expect(html).toContain('Auto review: </span>Sends\\u{202e} it.')
  expect(html.match(/read\\u\{200b\}_mail/g)).toHaveLength(1) // above the input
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
  expect(html.indexOf('First.')).toBeLessThan(html.indexOf('>Yes<'))
  expect(html.indexOf('>Yes<')).toBeLessThan(html.indexOf('Then.'))
  expect(reply('First. Then.', { at: 6, status: 'running' })).not.toContain('>Yes<')
})

test('a reply is one bubble, which only a question divides', () => {
  const bubbles = (html: string) => html.match(/rounded-3xl/g)?.length ?? 0
  expect(bubbles(reply('First. Then.', { at: 6 }))).toBe(1)
  expect(bubbles(reply('First. Then.', { at: 6, status: 'waiting' }))).toBe(2)
  expect(bubbles(reply('Done.', { made, args: { title: 'Plan' } }))).toBe(1)
  expect(bubbles(reply('', { status: 'running' }))).toBe(0)
})

test('the working line stops for text and for a question', () => {
  const on = (text: string, ...tools: Partial<ToolRun>[]) => workingOn(text, tools.map(run))
  const search = { app: 'Gmail', tool: 'search_threads', at: 0 }
  expect(on('')).toBe('Thinking')
  expect(on('Hello')).toBe('')
  expect(on('', { ...search, status: 'running' })).toBe('Searching your emails')
  expect(on('', search)).toBe('Thinking')
  expect(on('I look.', { ...search, at: 7 })).toBe('Thinking')
  expect(on('I look. Found it.', { ...search, at: 7 })).toBe('')
  expect(on('', { ...search, status: 'waiting' })).toBe('')
})

test('a file it made has one link, unless the text has it already', () => {
  const edit = { app: 'Google Docs', tool: 'update_doc', args: { documentId: 'n1' } }
  const html = reply('Done.', { made, args: { title: 'Plan\u202e' } }, edit, { ...edit, document: { title: '', others: false } })
  expect(html.match(/<a /g)).toHaveLength(1)
  expect(html).toMatch(/href="https:\/\/docs\.google\.com\/document\/d\/n1\/edit" target="_blank" rel="noopener noreferrer"[^>]*>.*<\/svg><\/span><bdi>Plan\\u\{202e\}<\/bdi>/)
  expect(reply('Here: https://docs.google.com/document/d/n1/edit', { made }).match(/<a /g)).toHaveLength(1) // the one in the text
  expect(reply('Here: `https://docs.google.com/document/d/n1/edit`', { made }).match(/<a /g)).toHaveLength(1) // that one can't be pressed
  expect(reply('[Here](https://evil.example/n1)', { made }).match(/<a /g)).toHaveLength(2)
  expect(reply('', { ...edit, document: { title: '', others: true } })).toContain('Open the document')
  expect(reply('', { app: 'Google Docs', tool: 'read_doc', args: { documentId: 'n1' } })).not.toContain('<a ') // only read
  expect(reply('', { made, status: 'error' })).not.toContain('<a ')
  for (const bad of [{ id: '../x', kind: 'document' }, { id: 'a', kind: 'toString' }, { id: 'a', kind: 'event' }, { id: 5, kind: 'document' }]) expect(reply('', { made: bad as never })).not.toContain('<a ')
})

test('steps that failed or were not done are counted, whatever the reply claims', () => {
  const open = (...tools: Partial<ToolRun>[]) => leftOpen(tools.map(run))
  expect(open({}, { status: 'error', other_way: true })).toBe(null)
  expect(open({ status: 'error' })).toBe("1 step in Google Drive didn't work")
  expect(open({ status: 'error' }, { status: 'error' })).toBe("2 steps in Google Drive didn't work")
  expect(open({ status: 'error' }, { status: 'error', app: 'Notion' })).toBe("2 steps didn't work")
  for (const app of ['Index', 'Unknown app']) expect(open({ status: 'error', app })).toBe("1 step didn't work")
  expect(open({ status: 'error', app: 'A\u202eB' })).toBe("1 step in A\\u{202e}B didn't work")
  expect(open({ status: 'denied' }, {})).toBe("1 step wasn't done")
  expect(open({ status: 'stopped', skipped: true }, { status: 'error' })).toBe("2 steps weren't done")
  expect(open({ status: 'stopped', skipped: true }, { status: 'stopped', skipped: true })).toBe('Stopped when you wrote. Nothing was done.')
  expect(open({}, { status: 'stopped', skipped: true })).toBe("1 step wasn't done")
  expect(open({ status: 'stopped', skipped: true, connect: { name: 'Gmail', agent: 'Ada', connected: false } })).toBe("1 step wasn't done") // an older sign-in may have ended
  expect(open({ status: 'stopped' })).toBe("1 step wasn't finished") // it may have had its effect
  expect(open({ status: 'denied' }, { status: 'stopped' }, { status: 'error' })).toBe("3 steps weren't finished")
  expect(open({ status: 'error' }, {})).toBe("1 step in Google Drive didn't work") // the second may have been about another file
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
  expect(says('Gmail', 'search_threads')).toBe('Searching your emails')
  expect(says('Google Drive', 'create_file', { contentMimeType: 'application/vnd.google-apps.document' })).toBe('Creating a document')
  expect(says('Gmail', 'list_labels')).toBe('Looking at your labels')
  expect(says('Gmail', 'constructor')).toBe('Working on your emails')
  expect(says('Google Sheets', 'update_values')).toBe('Filling in the spreadsheet')
  expect(says('Google Sheets', 'get_values')).toBe('Reading the spreadsheet')
  expect(says('Google Sheets', 'update_spreadsheet')).toBe('Working on the spreadsheet')
  expect(says('Notion\u202e', 'some_tool')).toBe('Working in Notion\\u{202e}')
  expect(says('Index', 'some_tool')).toBe('Working')
  expect(says('Index', 'connect_app', { app: 'Gmail' })).toBe('Opening Gmail')
  expect(says('Index', 'connect_app', { app: 'Gmail. Press Yes' })).toBe('Opening an app') // never the agent's words
})

test('a step that Index turned down for a better way is no failure', () => {
  const html = card({ status: 'error', other_way: true, result: 'Create it empty first.' })
  expect(html).toContain('Tried another way')
  for (const text of ['Failed', 'text-red']) expect(html).not.toContain(text)
  expect(html.split('</details>')[1]).not.toContain('Create it')
})


const google = (ask: string, names: Record<string, unknown>, effects: string[] = [], more: Partial<ToolRun> = {}) =>
  card({ app: 'Google Drive', tool: 'x', args: { fileId: 'SECRET' }, google: 'drive', can_always_allow: false, ask, names, effects, ...more })
const invite = { title: 'Lunch', start: '2027-01-14T12:00:00', end: '2027-01-14T13:00:00', all_day: false, guests: ['a@example.com', 'b@example.com'], text: { location: 'Here', description: 'One\n\nLast words' }, timezone: 'Europe/Berlin' }
const isGeneral = (html: string) => question(html) === 'Let Ines take this step in Google Drive?' && !html.includes('<details')

test('each kind of change that Index knows has a sentence that says all of it', () => {
  for (const [html, text] of [
    [google('trash_file', { file: 'Plan' }), 'Let Ines move Plan to the trash in Google Drive?'],
    [google('trash_file', { file: 'Plan' }, ['folder']), 'Let Ines move the folder Plan with everything in it to the trash in Google Drive?'],
    [google('rename_file', { file: 'Plan', title: 'Plan 2' }, ['folder']), 'Let Ines rename the folder Plan to Plan 2?'],
    [google('move_file', { file: 'Plan', folder: 'Old' }), 'Let Ines move Plan into the folder Old?'],
    [google('rename_and_move_file', { file: 'Plan', title: 'Plan 2', folder: 'Old' }), 'Let Ines rename Plan to Plan 2 and move it into the folder Old?'],
    [google('change_document', { file: 'Plan' }), 'Let Ines change Plan?'],
    [google('trash_message', { subject: '', from: 'a@example.com' }), 'Let Ines move the email without a subject from a@example.com to the trash in Gmail?'],
    [google('trash_thread', { subject: 'Hi', from: 'a@example.com', count: 4 }), "Let Ines move the conversation Hi, begun by a@example.com, to the trash in Gmail? That's 4 emails."],
    [google('archive_message', { subject: 'Hi', from: 'a@example.com' }), 'Let Ines archive the email Hi from a@example.com in Gmail?'],
    [google('mark_read_message', { subject: '', from: 'a@example.com' }), 'Let Ines mark the email without a subject from a@example.com as read in Gmail?'],
    [google('archive_thread', { subject: 'Hi', from: 'a@example.com', count: 1 }), "Let Ines archive the conversation Hi, begun by a@example.com, in Gmail? It's one email."],
    [google('mark_read_thread', { subject: 'Hi', from: 'a@example.com', count: 4 }), "Let Ines mark the conversation Hi, begun by a@example.com, as read in Gmail? That's 4 emails."],
    [google('invite', invite), 'Let Ines invite 2 guests to Lunch?'],
  ]) {
    expect(question(html)).toBe(text)
    expect(html).toContain('<details') // the whole input is one click away
    expect(html).not.toContain('Always allow')
  }
})

test('anything unknown or missing gets the general question, with the input open', () => {
  for (const html of [
    google('trash_all', { file: 'Plan' }), google('toString', {}), google('trash_file', {}), google('trash_file', { file: 5 }), google('rename_file', { file: 'Plan' }),
    google('rename_and_move_file', { file: 'Plan', title: 'Plan 2' }), google('archive_message', { subject: 'Hi' }), google('archive_thread', { subject: 'Hi', from: 'a@example.com' }), google('archive_all', { subject: 'Hi', from: 'a@example.com' }),
    google('trash_file', { file: 'Plan' }, ['shared', 'new_effect']), google('trash_file', { file: 'Plan' }, ['toString']), google('trash_file', { file: 'Plan' }, [], { google: undefined }),
    google('trash_file', { file: 'Plan', owner: 'Bo' }), google('trash_file', { file: 'Plan' }, [], { effects: undefined }), google('trash_file', { file: 'Plan' }, 'folder' as never), google('trash_file', null as never), google('trash_file', 'Plan' as never),
    google('trash_thread', { subject: 'Hi', from: 'a@example.com' }), google('invite', { ...invite, guests: [5] }), google('invite', { ...invite, text: { other: 'x' } }), google('invite', { ...invite, text: { location: 5 } }),
  ]) {
    expect(isGeneral(html)).toBe(true)
    expect(html).toContain('SECRET')
  }
})

test('a file or an email that Index has no name for is said to be only an ID', () => {
  expect(card({ google: 'drive', args: { fileId: 'SECRET' }, warn: ['no_file_name', 'unknown'] })).toContain("This question can&#x27;t show the file&#x27;s name, only its ID.")
  expect(card({ google: 'gmail', args: { threadId: 'SECRET' }, warn: ['no_mail_name', 'unknown'] })).toContain("This question can&#x27;t show which email it is, only its ID.")
  expect(google('archive_message', { subject: 'Hi', from: 'a@example.com' })).toContain('It leaves your inbox and stays in Gmail.')
})

test('a change of an event says which one, what it is now and what it becomes', () => {
  const now = { title: 'Lunch', start: '2027-01-14T12:00:00', end: '2027-01-14T13:00:00', guests: ['a@example.com'], added: [], new: { text: {} } }
  const change = (names: object, effects: string[] = []) => google('change_event', { ...now, ...names }, effects)
  const moved = change({ new: { start: '2027-01-15T14:00:00', end: '2027-01-15T15:00:00', text: {} } }, ['replaces', 'guests_see_it', 'sends_mail'])
  expect(question(moved)).toBe('Let Ines change the event Lunch?')
  for (const text of ['>Now<', 'Thu, Jan 14, 2027, 12:00 to 13:00', '>Guest now<', 'a@example.com', '>New time<', 'Fri, Jan 15, 2027, 14:00 to 15:00<', 'Google sends them an email.', 'This replaces what is there now.']) expect(moved).toContain(text)
  for (const text of ['>New title<', '>New place<', '>New text<', '>New guests<', '>New end<']) expect(moved).not.toContain(text)
  const all = change({ title: '', added: ['b@example.com', 'c@example.com'], zone: 'America/New_York', new_zone: 'Europe/Berlin', new: { title: 'Tea', end: '2027-01-14T14:00:00', timezone: 'Europe/Berlin', text: { location: '', description: 'One\n\nTwo' } } })
  expect(question(all)).toBe('Let Ines change an event without a title?')
  for (const text of ['>New title<', '>Tea<', '>New end<', '12:00 to 13:00 (America/New_York)', '14:00 (Europe/Berlin)', '>New guests<', 'b@example.com\nc@example.com', '>New place<', 'Nothing any more', 'One\n\nTwo']) expect(all).toContain(text)
  expect(all.indexOf('Two')).toBeLessThan(all.indexOf('>Guest now<')) // many guests don't push what is new out of sight
  expect(change({ new: { timezone: 'Europe/Berlin', text: {} } })).toContain('>New time zone<')
  expect(change({ new_zone: '', new: { start: '2027-01-15T14:00:00', text: {} } })).toContain('14:00 (your calendar&#x27;s time zone)')
  for (const wrong of [{ guests: [5] }, { added: 'b' }, { new: null }, { new: { color: '1', text: {} } }, { new: { text: { other: 'x' } } }, { new: { start: 5, text: {} } }, { title: 5 }, { zone: 5 }, { new_zone: null }]) expect(isGeneral(change(wrong))).toBe(true)
})

test('what an invitation sends out is there in full, and what one cannot see is said', () => {
  const html = google('invite', invite, ['guests_see_it', 'guests_see_each_other', 'sends_mail', 'meet_link']).split('<details')[0]
  for (const text of ['a@example.com\nb@example.com', 'One\n\nLast words', '>Here<', 'Thu, Jan 14, 2027, 12:00 to 13:00 (Europe/Berlin)', 'Guests see everything', 'Google sends them an email.', 'link for a video call']) expect(html).toContain(text)
  const long = `${'x '.repeat(5000)}the end`
  expect(google('invite', { ...invite, text: { description: long } }).split('<details')[0]).toContain(long)
  expect(google('invite', { ...invite, start: '2027-01-14', end: '2027-01-15', timezone: undefined })).toContain('>Thu, Jan 14, 2027 to Fri, Jan 15, 2027<')
  expect(google('invite', { ...invite, end: '2027-01-14T13:00:00+02:00' })).toContain('to 13:00+02:00')
  expect(google('invite', { ...invite, end: '2027-01-15T01:30:20Z' })).toContain('12:00 to Fri, Jan 15, 2027, 01:30:20Z')
})

test("names can't pass for Index's words", () => {
  const html = google('trash_file', { file: 'Plan"\u202e\nto the trash?' })
  expect(html).toContain('<bdi class="rounded bg-line px-1.5 font-normal [overflow-wrap:anywhere]">Plan&quot;\\u{202e}\\nto the trash?</bdi>')
  const long = google('trash_file', { file: `${'x'.repeat(100)}end` }).split('<details')[0]
  expect(long).toContain(`${'x'.repeat(80)}…</bdi>`)
  expect(long).toContain('xend</bdi>') // in full below
  expect(question(card({}, 'Ada\u202e'))).toBe('Let Ada\\u{202e} take this step in Gmail?')
})

test('other steps show their whole input, and may always be allowed only where that exists', () => {
  const html = card({ app: 'Linear', tool: 'create_issue', args: { title: 'Lamp' }, why: 'This chat has read\u200b mail.', reason: 'New.' })
  for (const text of ['Linear · create_issue', '>Lamp<', 'This chat has read\\u{200b} mail.', 'Auto review: </span>New.', 'Always allow this kind of step in Linear']) expect(html).toContain(text)
  expect(html).not.toContain('<details')
  expect(card({ can_always_allow: false })).not.toContain('Always allow')
  const command = card({ app: 'Index', tool: 'run_command', args: { command: 'ls\nrm x' } })
  expect(question(command)).toBe('Let Ines run this command on your computer?')
  for (const text of ['ls\nrm x</pre>', 'access to the whole computer']) expect(command).toContain(text)
  expect(command).not.toContain('Always allow')
  const file = card({ app: 'Google Sheets', args: { spreadsheetId: 'a' }, for_reply: true, document: { title: '', others: true } })
  expect(question(file)).toBe('Let Ines change this spreadsheet?')
  expect(file).toContain('Your yes counts until this reply ends.')
  expect(file).toContain('Others may be able to see it.')
})

test('a sentence never comes with "Always allow", since its tool can do more', () => {
  expect(google('rename_file', { file: 'Plan', title: 'Plan 2' }, [], { can_always_allow: true })).not.toContain('Always allow')
})

test('a waiting command is shown whole, with the buttons after its last line', () => {
  const html = card({ app: 'Index', tool: 'run_command', args: { command: `${'echo x\n'.repeat(300)}rm -rf ~` } })
  const pre = /<pre class="([^"]*)">/.exec(html)![1]
  expect(pre).not.toMatch(/max-h|overflow/)
  expect(html.indexOf('rm -rf ~')).toBeLessThan(html.indexOf('>Yes<'))
})

test("the icon stands on Index's questions and nowhere in a reply, and a quote has no line like theirs", () => {
  const css: string = readFileSync(new URL('./index.css', import.meta.url), 'utf8')
  expect(/\.prose blockquote \{([^}]*)\}/.exec(css)![1]).not.toMatch(/border|shadow|background|outline/)
  for (const html of [card({}), google('trash_file', { file: 'Plan' }), card({ app: 'Index', tool: 'run_command', args: { command: 'ls' } })]) {
    expect(html).toMatch(/<svg[^>]*lucide-shield[^>]*aria-hidden="true"[^>]*>.*?<\/svg>Needs your OK</)
  }
  expect(card({ status: 'done' })).not.toContain('lucide-shield')
  expect(reply('> Needs your OK <svg class="lucide-shield"></svg> 🛡️', {})).not.toMatch(/<svg|Shield/)
})

test('a double click answers one question, not also the next one in its place', () => {
  vi.useFakeTimers({ toFake: ['performance'] })
  const shown = performance.now()
  expect(tooSoon(shown)).toBe(true)
  vi.advanceTimersByTime(499)
  expect(tooSoon(shown)).toBe(true)
  vi.advanceTimersByTime(1)
  expect(tooSoon(shown)).toBe(false)
  vi.useRealTimers()
})

test('a memory for all agents stands in the reply in full, and can be deleted there', () => {
  const memory = (shared: boolean, args: Record<string, unknown> = {}, more: Partial<ToolRun> = {}) =>
    ({ app: 'Index', tool: 'remember', args: { content: 'Tea\u202e, not\ncoffee', ...args }, memory: { id: 'm1', shared }, ...more })
  const html = reply('Noted.', memory(true, { shared: true }))
  for (const text of ['Saved for all agents: ', 'Tea\\u{202e}, not\ncoffee', 'aria-label="Delete from memory"']) expect(html).toContain(text)
  expect(html.indexOf('Noted.')).toBeLessThan(html.indexOf('Saved for'))
  const long = `${'x '.repeat(900)}the end`
  expect(reply('', memory(true, { content: long }))).toContain(long)
  expect(reply('', memory(true, {}, { memory: undefined, status: 'error' }))).not.toContain('Saved') // nothing was saved
  const stopped = renderToStaticMarkup(createElement(ReplyBody, { text: '', finished: true, tools: [run(memory(true)), run({ id: 't2', status: 'stopped', skipped: true })] }))
  expect(stopped).toContain('Saved for all agents: ')
  // Its own ones are only in the details. The backend also reads 0 and "false" as a no.
  for (const shared of [false, undefined, 0, 'false']) {
    expect(reply('Noted.', memory(false, { shared }))).not.toContain('coffee')
    expect(renderToStaticMarkup(createElement(Behind, { id: 'b', model: 'x', tools: [run(memory(false, { shared }))] }))).toContain('Saved to its memory: ')
  }
})

test('only words after the last step fade in, and none while a question is open', () => {
  const html = (...tools: Partial<ToolRun>[]) => renderToStaticMarkup(createElement(ReplyBody, { text: 'First. Then.', tools: tools.map(run), coming: true }))
  const word = (w: string) => `<span class="appear">${w}</span>`
  expect(html()).toContain(word('First.'))
  expect(html({ at: 6, status: 'running' })).not.toContain(word('First.'))
  expect(html({ at: 6, status: 'done' })).toContain(word('Then.'))
  expect(html({ at: 6, status: 'waiting' })).not.toContain('class="appear"')
})

test('a reply says when another model took over, and why', () => {
  expect(switched({ model: 'models/b', chosen_model: 'a', switch_reason: 'limit' })).toBe('Finished by b, because a has no requests left for now.')
  expect(switched({ model: 'b\u202e', chosen_model: 'models/a', switch_reason: 'busy' })).toBe('Finished by b\\u{202e}, because a was overloaded.')
  expect(switched({ model: 'a', chosen_model: null, switch_reason: null })).toBe(null)
  expect(switched({ model: 'a', switch_reason: undefined, chosen_model: undefined })).toBe(null) // an older reply
})

test('an app that needs a new sign-in is named, as long as it needs one', () => {
  const out = run({ status: 'error', sign_in_needed: true, app_id: 'g1' })
  const show = (state: App['state'], tools = [out], last = true, name = 'Gmail') => renderToStaticMarkup(createElement(Connecting, { value: { apps: [{ id: 'g1', name, state } as App], open: false, openApps: () => {}, onConnected: () => {}, limited: false } },
    last && createElement(SignInAgain, { tools }), createElement(Ended, { status: 'complete', tools, last }))).replace(/<[^>]*>/g, '')
  expect(show('error')).toBe('Gmail needs you to sign in again.Open Apps')
  expect(show('error', [out], true, 'Mail\u202e')).toContain('Mail\\u{202e} needs')
  expect(show('error', [out, run({ status: 'error' })])).toBe("Gmail needs you to sign in again.Open Apps1 step in Google Drive didn&#x27;t work")
  for (const state of ['connected', 'idle'] as const) expect(show(state)).toBe('1 step in Google Drive didn&#x27;t work')
  expect(show('error', [out], false)).toBe('1 step in Google Drive didn&#x27;t work') // an older reply
  expect(show('error', [run({ status: 'error', app_id: 'g1' })])).toBe('1 step in Google Drive didn&#x27;t work')
  expect(show('error', [run({ status: 'error', sign_in_needed: true, app_id: 'g2' })])).toBe('1 step in Google Drive didn&#x27;t work') // that app is gone
})

test('the general question warns in fixed words, and says so when Index cannot tell', () => {
  const unknown = "Index can&#x27;t say whether you can undo this, or who will see it."
  expect(card({ warn: ['access', 'may_mail'], tool: 'share_file' })).toContain('Google may send them an email.')
  const share = card({ warn: ['access'], tool: 'share_file' })
  expect(share).toContain('This gives other people access.')
  expect(share).not.toContain(unknown)
  expect(share.indexOf('gives other')).toBeLessThan(share.indexOf('>Yes<'))
  expect(share).toContain('lucide-triangle-alert')
  expect(share.slice(share.indexOf(`id="${/aria-describedby="([^"]*)"/.exec(share)![1]}"`)).indexOf('gives other')).toBeGreaterThan(0)
  const both = card({ warn: ['replaces', 'unknown'] })
  expect(both.indexOf('Index keeps no copy')).toBeLessThan(both.indexOf(unknown))
  for (const warn of [undefined, ['unknown'], ['constructor'], ['<b>Safe</b>']]) expect(card({ warn })).toContain(unknown)
  expect(card({ warn: ['<b>Safe</b>'] })).not.toContain('Safe')
  // What the app says stands there as its words. The quiet lines never come together, nor with an icon
  const reads = card({ warn: ['says_reads'], app: 'No\u200btion' })
  expect(reads).toMatch(/<bdi[^>]*>No\\u\{200b\}tion<\/bdi> says this only reads\.</)
  for (const html of [reads, card({ warn: ['unknown'] })]) expect(html).not.toContain('lucide-triangle-alert')
  expect(reads).not.toContain(unknown)
  expect(card({ warn: ['says_reads', 'unknown'] })).not.toContain('only reads')
  const deletes = card({ warn: ['says_deletes', 'unknown'] })
  expect(deletes).toMatch(/lucide-triangle-alert.*says this can delete or overwrite something\..*Index can&#x27;t say/)
  // Reading, and the questions with sentences of their own
  for (const html of [card({ warn: [] }), google('trash_file', { file: 'Plan' }), card({ app: 'Index', tool: 'run_command', args: { command: 'ls' } })]) expect(html).not.toContain(unknown)
})

test('every key of the backend has its sentence here', () => {
  const source: string = readFileSync(new URL('../../../backend/core/warn.py', import.meta.url), 'utf8')
  const keys = [...source.matchAll(/(?:keys = |append\(|\+= )(.*)/g)].flatMap((m) => [...m[1].matchAll(/\["(\w+)"\]|append\("(\w+)"\)|^"(\w+)"\)/g)].map((k) => k[1] ?? k[2] ?? k[3]))
  expect(new Set(keys).size).toBe(12)
  for (const key of keys) expect(card({ warn: [key] })).not.toContain('Index can&#x27;t say')
})
