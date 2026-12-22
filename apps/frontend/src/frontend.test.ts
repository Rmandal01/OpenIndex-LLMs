import { expect, test } from 'vitest'
import { jsonLines, type Conversation } from './api'
import { groupByDate, normalizeMath } from './format'

test('JSON lines survive any network split, including inside a character', async () => {
  const bytes = new TextEncoder().encode('{"t":"né"}\n{"t":"b"}\n')
  const stream = new ReadableStream<Uint8Array>({
    start(c) {
      for (const b of bytes) c.enqueue(new Uint8Array([b]))
      c.close()
    },
  })
  const out: unknown[] = []
  for await (const batch of jsonLines(stream)) out.push(...batch)
  expect(out).toEqual([{ t: 'né' }, { t: 'b' }])
})

test('math is normalized but prices and code are not', () => {
  expect(normalizeMath('so \\(x^2\\) and $y$')).toBe('so $$x^2$$ and $$y$$')
  expect(normalizeMath('\\[a\\]')).toBe('\n$$\na\n$$\n')
  for (const same of ['costs $5 or $10', '`$x$` stays', '```\n\\(x\\)\n```', '$$z$$']) expect(normalizeMath(same)).toBe(same)
})

test('conversations are grouped by day, pinned first', () => {
  const c = (id: string, updated_at: string, pinned: 0 | 1 = 0): Conversation => ({ id, title: id, agent_id: null, pinned, updated_at, unread: 0, hidden: 0 })
  const now = new Date(2026, 5, 10, 12)
  const iso = (d: number) => new Date(2026, 5, d, 9).toISOString()
  const groups = groupByDate([c('p', iso(1), 1), c('a', iso(10)), c('b', iso(9)), c('w', iso(5))], now)
  expect(groups.map(([label, items]) => [label, items[0].id])).toEqual([
    ['Pinned', 'p'], ['Today', 'a'], ['Yesterday', 'b'], ['Last 7 days', 'w'],
  ])
})

import { splitCommand } from './AppsTab'

test('command lines split on spaces, keeping quoted parts and Windows paths whole', () => {
  expect(splitCommand('npx -y server "C:\\My folder" D:\\data')).toEqual(['npx', '-y', 'server', 'C:\\My folder', 'D:\\data'])
})
