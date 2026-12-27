import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { AppChoices } from './Agents'
import type { App } from './api'

const app = (id: string, name: string, url: string): App =>
  ({ id, name, transport: 'http', command: '', args: [], url, auth: 'oauth', always_allow: [], state: 'idle', tools: [] })
const apps = [app('m', 'Gmail', 'https://gmailmcp.googleapis.com/mcp/v1self'), app('l', 'Linear', 'https://mcp.linear.app/mcp')]

/** The choices of each app, with the chosen one in brackets. */
const shown = (on: string[], off: string[], actAlone = true) =>
  renderToStaticMarkup(createElement(AppChoices, { apps, on, off, actAlone, onChange: () => {} }))
    .split('role="radiogroup"').slice(1)
    .map((row) => [...row.matchAll(/<input([^>]*)>([^<]+)/g)].map(([, input, name]) => (input.includes('checked') ? `[${name}]` : name)).join(' '))

test('an app of Google in neither list is for when the agent needs it, and others are on or off', () => {
  expect(shown([], [])).toEqual(['On [When needed] Off', 'On [Off]'])
  expect(shown(['m', 'l'], [])).toEqual(['[On] When needed Off', '[On] Off'])
  expect(shown([], ['m'])).toEqual(['On When needed [Off]', 'On [Off]'])
})

test('agents that don\'t work on their own have no "When needed"', () => {
  expect(shown([], [], false)).toEqual(['On [Off]', 'On [Off]'])
})
