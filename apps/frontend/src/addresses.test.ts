import { expect, test } from 'vitest'

const sources = import.meta.glob<string>(['./*.ts', './*.tsx', '!./*.test.ts'], { eager: true, query: '?raw', import: 'default' })

// A server can keep the addresses it was asked for, so what the user types goes into the body of a request.
test('the addresses that the page asks for hold ids, and nothing that was typed', () => {
  const addresses = Object.values(sources).flatMap((code) => [...code.matchAll(/`(\/(?!api\$)[a-z][^`]*)`/g)].map((m) => m[1]))
  expect(addresses.length).toBeGreaterThan(20)
  const parts = addresses.flatMap((a) => [...a.matchAll(/\$\{((?:[^{}]|\{[^}]*\})*)\}/g)].map((m) => m[1]))
  for (const part of parts) expect(part).toMatch(/^(encodeURIComponent\()?(\w+!?\.)?(id|conversationId)\)?$/)
  for (const code of Object.values(sources)) expect(code).not.toMatch(/['"`]\/[\w/?=&-]+['"`] ?\+/)
})
