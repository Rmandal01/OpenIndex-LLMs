import { useEffect, useRef, useState } from 'react'
import type { Message } from './api'
import { foundRunning } from './sessions'

const WHOLE = String.raw`!?\[[^\]\n]*\]\([^)\n]*\)|\*\*[^*\n]+\*\*|\`[^\`\n]+\``
// A word with the space after it. A link, bold text and code in it count as one, so that no half of their marks is ever shown.
const PIECE = new RegExp(String.raw`(?:${WHOLE}|\S)+\s*|\s+`)
// The same marks, or an address, that go on to the end: they may still be being written.
const OPEN = new RegExp(String.raw`\`{3,}.*|${WHOLE}|(!?\[[^\]\n]*(?:\](?:\([^)\n]*)?)?$|\*(?:\*[^*\n]*\*?)?$|\`[^\`\n]*$|(?:https?:\/\/|www\.)\S*$)|.`, 'g')
// A last word that may still go on: one without a mark after it. Not a long one, since some languages have no spaces.
const WORD = /(?<!\S)\S{0,29}[\p{L}\p{N}]$/u
const MOST = 2000 // characters that are looked through for the end of such marks

/** How much of a text to show next: at least `room` more characters, up to the end of a word. `more`: the text may still grow. */
export function letOut(text: string, from: number, room: number, more: boolean): number {
  let end = text.length
  if (more) {
    const line = Math.max(text.lastIndexOf('\n') + 1, end - MOST)
    for (const m of text.slice(line).matchAll(OPEN)) if (m[1]) end = line + m.index
    end = Math.min(end, text.length - (WORD.exec(text.slice(-31))?.[0].length ?? 0))
  }
  let at = from
  while (at < end && at < from + room) {
    at += PIECE.exec(text.slice(at, at + MOST))![0].length
  }
  return Math.max(from, Math.min(at, end))
}

const EVERY = 40 // ms between two steps
const PART = 0.2 // how much of what waits comes out in one step, so that it never falls far behind
const REST = 300 // ms for what is left when the reply has ended

/**
 * The last message with only as much of its text as is out yet. Models send theirs in lumps, which come out evenly this way.
 * Out at once is what was there when the chat was opened, what stands before a step or a question, and all of a reply that was cut short.
 */
export function useEven(last: Message | undefined, busy: boolean): Message | undefined {
  const reply = last?.role === 'assistant' ? last : undefined
  const text = reply?.content ?? ''
  const [out, setOut] = useState({ id: '', length: 0 })
  const stepped = useRef(0)
  const atOnce = !reply || reply.status !== 'complete' || (out.id !== reply.id && (!busy || foundRunning.has(reply.id)))
    || reply.tools.some((t) => t.status === 'waiting' || t.connect) || document.hidden || matchMedia('(prefers-reduced-motion: reduce)').matches
  const length = atOnce ? text.length : Math.min(text.length, Math.max(reply.tools.at(-1)?.at ?? 0, out.id === reply.id ? out.length : 0))

  const due = useRef(0) // when all of a finished reply is out
  useEffect(() => { if (!busy) due.current = Date.now() + REST }, [busy])
  useEffect(() => {
    if (!reply) return
    const show = (length: number) => setOut((o) => (o.id === reply.id && o.length === length ? o : { id: reply.id, length }))
    if (length >= text.length) return show(length)
    const timer = setTimeout(() => {
      stepped.current = Date.now()
      const part = busy ? PART : EVERY / Math.max(EVERY, due.current - Date.now())
      show(letOut(text, length, (text.length - length) * part, busy))
    }, Math.max(0, stepped.current + EVERY - Date.now())) // new text must not put the step off
    return () => clearTimeout(timer)
  })
  return reply && length < text.length ? { ...reply, content: text.slice(0, length) } : last
}
