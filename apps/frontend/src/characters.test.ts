import { BODY_NAMES, HEAD_NAMES } from 'visi-react'
import { expect, test } from 'vitest'
import { newLook } from './Agents'
import { INDEX } from './Figure'

test('new agents start with a look no other agent has, until all are taken', () => {
  const agents: ReturnType<typeof newLook>[] = []
  const face = (a: { head: string; hue: number }) => `${a.head} ${a.hue}`
  for (let i = 0; i < 63; i++) {
    const look = newLook(agents)
    expect(HEAD_NAMES).toContain(look.head)
    expect(BODY_NAMES).toContain(look.body)
    expect([...agents, INDEX].map(face)).not.toContain(face(look))
    agents.push(look)
  }
  expect(new Set(agents.slice(0, 7).map((a) => a.head)).size).toBe(7) // different heads first
  expect(newLook(agents).head).toBeTruthy() // every look is taken now, so one repeats
})
