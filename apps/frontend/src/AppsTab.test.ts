import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { App } from './api'
import { about, AppsTab, PRESETS } from './AppsTab'
import { ConnectDialog } from './ConnectDialog'
import { Tile } from './Tile'

test("Google's apps use the addresses that need no approval from Google, and have logos", () => {
  const apps = PRESETS.filter((p) => p.google)
  expect(apps.map((p) => p.url)).toEqual(['calendar', 'gmail', 'drive', 'docs', 'sheets', 'slides'].map((s) => `https://${s}mcp.googleapis.com/mcp/v1self`))
  for (const p of apps) expect(renderToStaticMarkup(createElement(Tile, { name: p.name, url: p.url! })), p.name).toContain('<svg')
})

test('logos, which are inserted as HTML, hold no script or outside address', () => {
  const logos = import.meta.glob<string>('./logos/*.svg', { query: '?raw', import: 'default', eager: true })
  expect(Object.keys(logos).length).toBeGreaterThan(0)
  for (const [path, svg] of Object.entries(logos)) {
    expect(svg.replaceAll('xmlns="http://www.w3.org/2000/svg"', ''), path).not.toMatch(/<script|<foreignObject|\son\w+\s*=|href|https?:|javascript:|data:|@import/i)
  }
})

test('an app whose sign-in has ended says so in full, once, with a button', () => {
  const preset = (name: string) => PRESETS.find((p) => p.name === name)!
  const show = (name: string, more: Partial<App>) => {
    const app = { id: 'n', name, transport: 'http', command: '', args: [], url: preset(name).url, auth: 'oauth', always_allow: [], tools: [], ...more } as App
    return renderToStaticMarkup(createElement(AppsTab, { apps: [app], query: name.toLowerCase(), limited: false, onChanged: async () => {}, onSignedOut: () => {} }))
  }
  const ended = show('Notion', { state: 'error', error: 'Sign in to Notion again, under Apps.', sign_in_needed: true })
  for (const part of ['Not connected. Sign in again to use it.', '>Sign in to Notion again</button>', '>Not connected</span>']) expect(ended).toContain(part)
  for (const part of ['under Apps', 'Reconnect', '>Connected</span>']) expect(ended).not.toContain(part)

  const down = show('Notion', { state: 'error', error: "Couldn't reach it. Is the address right?" }) // a sign-in wouldn't help
  for (const part of ['Is the address right?', 'Reconnect', '>Not connected</span>']) expect(down).toContain(part)
  expect(down).not.toContain('Sign in to')

  const odd = show('Notion', { state: 'error', error: `A\u202e<b>B</b>${'x'.repeat(3000)}` }) // its server may have written it
  expect(odd).toMatch(/Not connected: <bdi>A\\u\{202e\}&lt;b&gt;B&lt;\/b&gt;x+…<\/bdi>/)
  expect(odd).not.toContain('\u202e')
  expect(odd.match(/x{9,}/g)!.map((x) => x.length)).toEqual([300 - 'A\\u{202e}<b>B</b>'.length])

  expect(show('Notion', { state: 'idle' })).toContain('>Connected</span>')
  expect(show('Gmail', { state: 'error', error: 'x', sign_in_needed: true })).not.toContain('Sign in to Gmail') // Google has its own button
})

test("an app that needs a new sign-in doesn't count as connected", () => {
  const app = (id: string, more: Partial<App> = {}) => ({ id, name: id, transport: 'http', command: '', args: [], url: `https://${id}.test/mcp`, auth: 'oauth', always_allow: [], tools: [], state: 'idle', ...more }) as App
  const count = (...apps: App[]) => renderToStaticMarkup(createElement(ConnectDialog, { providers: [], models: {}, apps, tab: 'apps', onChanged: async () => {}, onAppsChanged: async () => {}, onClose: () => {} } as never)).match(/(\d+)(?:<!-- -->)? connected/)?.[1]
  expect(count(app('a'), app('b', { state: 'connected' }))).toBe('2')
  expect(count(app('a'), app('b', { state: 'error', error: 'x', sign_in_needed: true }))).toBe('1')
})

test('only Gmail has other words for friends and guests, who cannot send', () => {
  const gmail = PRESETS.find((p) => p.name === 'Gmail')!
  expect(about(gmail, false)).toMatchObject({ description: expect.stringContaining('draft and send mail'), note: expect.stringContaining('asks every time') })
  expect(about(gmail, true)).toMatchObject({ description: expect.stringContaining('currently not send it'), note: expect.stringContaining('no tool for sending') })
  for (const p of PRESETS) if (p !== gmail) expect(about(p, true)).toBe(p)
})
