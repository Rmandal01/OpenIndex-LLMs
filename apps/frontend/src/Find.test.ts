import { expect, test } from 'vitest'
import { pattern, places } from './Find'

const count = (text: string, look: string) => [...text.matchAll(pattern(look)!)].length

test('case and spaces make no difference, and nothing typed is a command', () => {
  expect(count('Äpfel, äpfel and İstanbul', 'ÄPFEL')).toBe(2)
  expect(count('one\n  two', ' one two ')).toBe(1)
  for (const odd of ['.*', '(', '[a-z', 'a|b', '\\d', '$', '{2}', '/', '^', '+', '?', '-']) {
    expect(count(`x ${odd} y`, odd)).toBe(1)
    expect(count('nothing 5 of it', odd)).toBe(0)
  }
  expect(count('👩‍👩‍👧 é', 'é')).toBe(1)
  for (const empty of ['', '  ', '\n']) expect(pattern(empty)).toBe(null)
})

test('a match can go across parts of a line, and keeps to their edges', () => {
  const run = { text: 'Good to know', parts: [{ node: 'a', at: 0 }, { node: 'b', at: 5 }, { node: 'c', at: 7 }] }
  const of = (look: string) => places(run, pattern(look)!)
  expect(of('d to k')).toEqual([{ from: { node: 'a', at: 3 }, to: { node: 'c', at: 2 } }])
  expect(of('to')).toEqual([{ from: { node: 'b', at: 0 }, to: { node: 'b', at: 2 } }])
  expect(of('o')).toHaveLength(4)
  expect(places({ text: '', parts: [] }, pattern('a')!)).toEqual([])
})
