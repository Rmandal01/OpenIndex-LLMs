import { expect, test, vi } from 'vitest'
vi.mock('./sessions', () => ({ foundRunning: new Set() }))
import { letOut } from './even'

/** What is on the page after each step. */
const steps = (text: string, more = false) => {
  const seen = []
  for (let at = 0, next; (next = letOut(text, at, 1, more)) > at; at = next) seen.push(text.slice(0, next))
  return seen
}

test('text comes out by whole words, and all of it', () => {
  expect(steps('Here you go.\n\nDone')).toEqual(['Here ', 'Here you ', 'Here you go.\n\n', 'Here you go.\n\nDone'])
  expect(letOut('one two three four', 0, 6, false)).toBe(8)
  expect(steps('  a')).toEqual(['  ', '  a'])
  expect(steps('👩‍👩‍👧 é')).toEqual(['👩‍👩‍👧 ', '👩‍👩‍👧 é'])
})

test('a link, bold text and code are never shown by halves', () => {
  const link = '[Budget 2027, second draft](https://mail.google.com/mail/u/0/#inbox/0)'
  expect(steps(`See ${link}. Ok`)).toEqual(['See ', `See ${link}. `, `See ${link}. Ok`])
  expect(steps('**Good to know** `a b` c')).toEqual(['**Good to know** ', '**Good to know** `a b` ', '**Good to know** `a b` c'])
})

test('what is still being written waits, but not after the reply has ended', () => {
  for (const half of ['[Bud', '[Budget 2027]', '[Budget 2027](https://mail.goo', '![a c', '**Good to', '**Good to know*', '*', '`a b', 'https://docs.goo', 'www.exam']) {
    expect(steps(`See ${half}`, true)).toEqual(['See '])
    expect(steps(`See ${half}`).at(-1)).toBe(`See ${half}`)
  }
  for (const text of ['A list[0] of\n[not a link\nmore ', 'It is **so** good ', '[a](https://b.c) ', '```py\n', '- [ ] Buy ']) expect(steps(text, true).at(-1)).toBe(text)
  expect(steps(`[${'a '.repeat(2000)}`, true).length).toBeGreaterThan(900) // never closed, so it doesn't wait for good
})

test('odd text is quick to cut', () => {
  const at = performance.now()
  letOut('['.repeat(50000), 0, 1, true)
  letOut(`${'a'.repeat(50000)}[x](`, 0, 1, true)
  letOut('**`['.repeat(20000), 0, 100, true)
  expect(performance.now() - at).toBeLessThan(1000)
})

test('a word that is cut off waits for its rest, but text without spaces goes on', () => {
  expect(letOut('hazel nectar quart', 0, 99, true)).toBe('hazel nectar '.length)
  expect(letOut('hazel nectar quartz ', 0, 99, true)).toBe('hazel nectar quartz '.length)
  expect(letOut('I look at your calendar.', 0, 99, true)).toBe('I look at your calendar.'.length) // the agent may work for a while now
  expect(letOut('hazel nectar quart', 0, 99, false)).toBe('hazel nectar quart'.length)
  expect(letOut('山'.repeat(40), 0, 99, true)).toBe(40)
})
