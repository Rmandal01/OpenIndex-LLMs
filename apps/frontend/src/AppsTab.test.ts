import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { PRESETS } from './AppsTab'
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
