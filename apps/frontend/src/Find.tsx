import { ChevronDown, ChevronUp, X } from 'lucide-react'
import { useEffect, useState } from 'react'

/** What to look for: upper and lower case are the same, and so is any space. Null if there is nothing to look for. */
export function pattern(text: string): RegExp | null {
  const words = text.trim().split(/\s+/).map((w) => w.replace(/[\\^$.*+?()[\]{}|/]/g, '\\$&'))
  return words[0] ? new RegExp(words.join('\\s+'), 'giu') : null
}

/** Texts that follow each other on one line, as one: a word can be part bold. `at`: where each begins. */
export interface Run<T> { text: string; parts: { node: T; at: number }[] }

/** Where a match begins and ends, as a text and a place in it. */
export function places<T>(run: Run<T>, look: RegExp) {
  const place = (at: number, end: boolean) => {
    const part = run.parts.findLast((p) => (end ? p.at < at : p.at <= at))!
    return { node: part.node, at: at - part.at }
  }
  return [...run.text.matchAll(look)].map((m) => ({ from: place(m.index, false), to: place(m.index + m[0].length, true) }))
}

const BLOCK = 'p, li, pre, td, th, dt, dd, h1, h2, h3, h4, h5, h6, summary, div'
const LEFT_OUT = 'button, input, textarea, select, .sr-only, .katex-mathml, svg' // not text of the chat, or the same once more

/** All matches in the messages, in order. Only what can be seen counts. */
function search(box: Element, look: RegExp): Range[] {
  const found: Range[] = []
  let block: Element | null = null
  let run: Run<Node> = { text: '', parts: [] }
  const close = () => {
    for (const { from, to } of places(run, look)) {
      const range = document.createRange()
      range.setStart(from.node, from.at)
      range.setEnd(to.node, to.at)
      found.push(range)
    }
    run = { text: '', parts: [] }
  }
  const texts = document.createTreeWalker(box, NodeFilter.SHOW_TEXT)
  while (texts.nextNode()) {
    const node = texts.currentNode
    const parent = node.parentElement!
    if (!node.nodeValue || parent.closest(LEFT_OUT) || !parent.checkVisibility()) continue
    const its = parent.closest(BLOCK)
    if (its !== block) close()
    block = its
    run.parts.push({ node, at: run.text.length })
    run.text += node.nodeValue
  }
  close()
  return found
}

const mark = (name: string, ranges: Range[]) => {
  if (!('highlights' in CSS)) return // an old browser still goes to each match
  if (ranges.length) CSS.highlights.set(name, new Highlight(...ranges))
  else CSS.highlights.delete(name)
}

function show(range: Range, box: Element) {
  range.startContainer.parentElement!.scrollIntoView({ block: 'nearest' }) // also sideways, in a wide table or code
  const [at, all] = [range.getBoundingClientRect(), box.getBoundingClientRect()]
  if (at.top < all.top + 24 || at.bottom > all.bottom - 24) box.scrollTop += at.top - all.top - all.height / 2
}

/** Searches the open chat. `box`: the id of the element with its messages. */
export function Find({ box: id, onClose }: { box: string; onClose: () => void }) {
  const [text, setText] = useState('')
  const [found, setFound] = useState<Range[]>([])
  const [at, setAt] = useState(0)

  useEffect(() => {
    const box = document.getElementById(id)!
    const look = pattern(text)
    const first = look ? search(box, look) : []
    setFound(first)
    setAt(0)
    if (first.length) show(first[0], box)
    let timer = 0
    const changes = new MutationObserver(() => { // a reply is written, or details open
      clearTimeout(timer)
      timer = window.setTimeout(() => setFound(look ? search(box, look) : []), 200)
    })
    changes.observe(box, { childList: true, characterData: true, subtree: true, attributes: true, attributeFilter: ['open', 'hidden'] })
    return () => {
      changes.disconnect()
      clearTimeout(timer)
    }
  }, [id, text])

  const now = Math.min(at, found.length - 1)
  useEffect(() => {
    mark('found', found)
    mark('found-now', found.slice(now, now + 1))
  }, [found, now])
  useEffect(() => () => { mark('found', []); mark('found-now', []) }, [])
  const go = (to: number) => {
    if (!found.length) return
    const next = (to + found.length) % found.length
    setAt(next)
    show(found[next], document.getElementById(id)!)
  }

  return (
    <div role="search" aria-label="Find in this chat" className="flex flex-none items-center gap-1 border-b border-line px-3 pb-2 sm:px-6"
      onKeyDown={(e) => { if (e.key === 'Escape' && !e.nativeEvent.isComposing) { e.preventDefault(); onClose() } } /* keeps Esc from stopping a reply */}>
      <input id="find" autoFocus value={text} maxLength={200} placeholder="Find in this chat" aria-label="Find in this chat" autoComplete="off"
        className="field min-w-0 !w-auto max-w-md flex-1" onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || e.nativeEvent.isComposing || e.keyCode === 229) return
          e.preventDefault()
          go(now + (e.shiftKey ? -1 : 1))
        }} />
      <p role="status" className="min-w-24 px-2 text-xs text-muted">{!text.trim() ? '' : found.length ? `${now + 1} of ${found.length}` : 'Nothing found'}</p>
      <button type="button" className="icon-btn" aria-label="Previous" title="Previous (Shift+Enter)" disabled={!found.length} onClick={() => go(now - 1)}><ChevronUp size={16} /></button>
      <button type="button" className="icon-btn" aria-label="Next" title="Next (Enter)" disabled={!found.length} onClick={() => go(now + 1)}><ChevronDown size={16} /></button>
      <button type="button" className="icon-btn" aria-label="Close" title="Close (Esc)" onClick={onClose}><X size={16} /></button>
    </div>
  )
}
