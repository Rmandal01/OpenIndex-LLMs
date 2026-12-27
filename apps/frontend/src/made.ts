import Markdown from 'react-markdown'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import type { ToolRun } from './api'
import { normalizeMath } from './format'
import { filesOf } from './Tools'

/** A reply that may hold a link or a document, as the backend sends it. Its steps have only what tells which document it was. */
export interface Reply { seq: number; id: string; conversation_id: string; created_at: string; content: string; tools: ToolRun[] }
export interface Item { url: string; title: string; reply: Reply }

interface Node { type: string; tagName?: string; value?: string; properties?: Record<string, unknown>; children?: Node[] }
const textOf = (n: Node): string => n.value ?? (n.children ?? []).map(textOf).join('')

/** The links that the chat shows in a text: none in code, and only to web pages. */
export function linksIn(text: string): { url: string; title: string }[] {
  const links: { url: string; title: string }[] = []
  const collect = () => function walk(n: Node) {
    const { href, src, alt } = n.properties ?? {}
    const url = n.tagName === 'a' ? href : n.tagName === 'img' ? src : null
    if (typeof url === 'string' && /^https?:\/\//i.test(url)) links.push({ url, title: n.tagName === 'img' ? String(alt ?? '') : textOf(n) })
    n.children?.forEach(walk)
  }
  Markdown({ children: normalizeMath(text), remarkPlugins: [remarkGfm, [remarkMath, { singleDollarTextMath: false }]], rehypePlugins: [collect] })
  return links
}

/** The same document has many addresses: to edit it, to look at it, or to a place in it. */
const same = (url: string) => /^https:\/\/docs\.google\.com\/(?:document|spreadsheets|presentation)\/d\/[\w-]+/.exec(url)?.[0] ?? url

const kept = new WeakMap<Reply, Omit<Item, 'reply'>[]>()
function linksOf(reply: Reply) {
  try {
    return linksIn(reply.content)
  } catch { // the parser gives up on text that is nested thousands of times
    return []
  }
}
function itemsOf(reply: Reply) {
  if (!kept.has(reply)) {
    kept.set(reply, [
      ...filesOf('', reply.tools).map((f) => ({ url: f.url, title: f.title ?? '' })),
      ...linksOf(reply),
    ])
  }
  return kept.get(reply)!
}

/** Everything in these replies, newest first and each address once. One without a title gets it from an older reply. */
export function itemsIn(replies: Reply[]): Item[] {
  const items = new Map<string, Item>()
  // A branch copies replies with their dates, so its copies have the highest seq though they are old. The original comes before its copy.
  for (const reply of replies.toSorted((a, b) => b.created_at.localeCompare(a.created_at) || a.seq - b.seq)) {
    for (const { url, title } of itemsOf(reply)) {
      const key = same(url)
      const item = items.get(key)
      if (!item) items.set(key, { url, title: title.trim(), reply })
      else if (!item.title) item.title = title.trim()
    }
  }
  return [...items.values()]
}

/** Under Today, This week (the 6 days before) and Older. */
export function byAge(items: Item[], now = new Date()): [string, Item[]][] {
  const start = (days: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() - days).getTime()
  const groups: [string, Item[]][] = [['Today', []], ['This week', []], ['Older', []]]
  for (const item of items) {
    const at = new Date(item.reply.created_at).getTime()
    groups[at >= start(0) ? 0 : at >= start(6) ? 1 : 2][1].push(item)
  }
  return groups.filter(([, items]) => items.length)
}
