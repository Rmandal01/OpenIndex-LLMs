import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { App, ToolRun } from './api'
import { Connecting } from './ConnectCard'
import { ReplyBody } from './Tools'

const card = (more: Partial<ToolRun>, connect: Partial<ToolRun['connect']> = {}) => renderToStaticMarkup(createElement(ReplyBody, { text: '', tools: [{
  id: 'r', app: 'Index', tool: 'connect_app', args: { app: 'MODEL TEXT' }, at: 0, name: 'connect_app', status: 'waiting', result: 'MODEL TEXT', can_always_allow: false, ...more,
  connect: { name: 'Gmail', agent: 'Ada', connected: false, ...connect },
}] })).replaceAll('&#x27;', "'")

test('asks to connect an app, in our own words', () => {
  const html = card({})
  for (const text of ['Connect Gmail for Ada?', 'This also turns it on for Ada, and for no other agent.', 'Index currently gets no tool for sending.', 'Not now']) expect(html).toContain(text)
  expect(html).not.toContain('MODEL TEXT')
  expect(html).not.toContain('Always allow')
  expect(html).toMatch(/lucide-shield.*?<\/svg>Needs your OK</)
})

test('says of Gmail that Index sends after a yes, but not where it cannot send', () => {
  const run = { id: 'r', app: 'Index', tool: 'connect_app', args: {}, at: 0, name: 'connect_app', status: 'waiting', result: '', connect: { name: 'Gmail', agent: 'Ada', connected: false } } as ToolRun
  const html = (limited: boolean) => renderToStaticMarkup(createElement(Connecting, { value: { apps: [], open: false, openApps: () => {}, onConnected: () => {}, limited } }, createElement(ReplyBody, { text: '', tools: [run] })))
  expect(html(false)).toContain('sends a mail only after you said yes to it')
  expect(html(false)).not.toContain('no tool for sending')
  expect(html(true)).toContain('Index currently gets no tool for sending.')
  expect(html(true)).not.toContain('said yes')
})

test('an app that is already connected is only turned on, and says what runs without asking', () => {
  const html = card({}, { name: 'Linear', connected: true, always_allow: ['list_issues', 'get_issue'] })
  for (const text of ['Let Ada use Linear?', 'Runs without asking: list_issues, get_issue.', '>Yes<']) expect(html).toContain(text)
})

test('a card that is no longer waiting has no buttons, and never shows what the model gets', () => {
  for (const [status, text] of [
    ['done', 'Gmail was connected'], ['denied', "Gmail wasn't connected"], ['stopped', 'To try again, ask Ada to connect Gmail.'], ['error', 'Google refused.'],
  ] as const) {
    const html = card({ status, detail: status === 'error' ? 'Google refused.' : undefined })
    expect(html).toContain(text)
    expect(html).not.toContain('<button')
    expect(html).not.toContain('lucide-shield')
    expect(html).not.toContain('MODEL TEXT')
  }
})

test("the page's own list of apps decides: connected meanwhile, or signed out", () => {
  const gmail: App = { id: 'g', name: 'Gmail', transport: 'http', command: '', args: [], url: 'https://gmailmcp.googleapis.com/mcp/v1self', auth: 'oauth', always_allow: ['search\u202Ethreads'], state: 'idle', tools: [] }
  const shown = (app: App, connected: boolean) => renderToStaticMarkup(createElement(Connecting, {
    value: { apps: [app], open: false, openApps: () => {}, onConnected: () => {}, limited: false },
    children: createElement(ReplyBody, { text: '', tools: [{ id: 'r', app: 'Index', tool: 'connect_app', args: {}, at: 0, name: 'connect_app', status: 'waiting', result: '', connect: { name: 'Gmail', agent: 'Ada', connected } }] }),
  }))
  expect(shown(gmail, false)).toContain('Let Ada use Gmail?')
  expect(shown(gmail, false)).toContain('Runs without asking: search\\u{202e}threads.')
  expect(shown({ ...gmail, state: 'error' }, true)).toContain('Connect Gmail for Ada?')
})
