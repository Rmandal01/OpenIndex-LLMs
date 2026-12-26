import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { ToolRun } from './api'
import { ReplyBody } from './Tools'

const card = (more: Partial<ToolRun>, connect: Partial<ToolRun['connect']> = {}) => renderToStaticMarkup(createElement(ReplyBody, { text: '', tools: [{
  id: 'r', app: 'Index', tool: 'connect_app', args: { app: 'MODEL TEXT' }, at: 0, name: 'connect_app', status: 'waiting', result: 'MODEL TEXT', can_always_allow: false, ...more,
  connect: { name: 'Gmail', agent: 'Ada', connected: false, ...connect },
}] })).replaceAll('&#x27;', "'")

test('asks to connect an app, in our own words', () => {
  const html = card({})
  for (const text of ['Connect Gmail?', 'This also turns it on for Ada, and for no other agent.', 'Index currently gets no tool for sending.', 'Not now']) expect(html).toContain(text)
  expect(html).not.toContain('MODEL TEXT')
  expect(html).not.toContain('Always allow')
})

test('an app that is already connected is only turned on, and says what runs without asking', () => {
  const html = card({}, { name: 'Linear', connected: true, always_allow: ['list_issues', 'get_issue'] })
  for (const text of ['Turn on Linear for Ada?', 'Runs without asking: list_issues, get_issue.', '>Turn on<']) expect(html).toContain(text)
})

test('a card that is no longer waiting has no buttons, and never shows what the model gets', () => {
  for (const [status, text] of [
    ['done', 'Gmail was connected'], ['denied', "Gmail wasn't connected"], ['stopped', 'To try again, ask Ada to connect Gmail.'], ['error', 'Google refused.'],
  ] as const) {
    const html = card({ status, detail: status === 'error' ? 'Google refused.' : undefined })
    expect(html).toContain(text)
    expect(html).not.toContain('<button')
    expect(html).not.toContain('MODEL TEXT')
  }
})

test('a refused call without `connect` is an ordinary failed run', () => {
  const html = renderToStaticMarkup(createElement(ReplyBody, { text: '', tools: [{ id: 'r', app: 'Index', tool: 'connect_app', args: {}, at: 0, name: 'connect_app', status: 'error', result: 'No such app' }] }))
  expect(html).toContain('No such app')
})
