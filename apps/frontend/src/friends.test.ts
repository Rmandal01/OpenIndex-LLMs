import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { Usage } from './ConnectDialog'

const text = (usage?: Parameters<typeof Usage>[0]['usage']) => renderToStaticMarkup(createElement(Usage, { usage }))

test('the included AI shows today\'s use, and says when a limit is reached even before the last request', () => {
  const usage = { used: 12, limit: 200, resets_at: '2026-12-27T00:00:00Z', reached: false }
  expect(text(usage)).toMatch(/^12 of 200 requests used today\. Starts again at .+\.$/)
  expect(text({ ...usage, reached: true })).toContain('limit is reached')
  expect(text()).toBe('Comes with this Index')
})
