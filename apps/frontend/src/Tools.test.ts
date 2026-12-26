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
