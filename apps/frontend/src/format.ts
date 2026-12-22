import type { Conversation, Message } from './api'

/** Groups recent-first conversations under the headings shown in the sidebar. */
export function groupByDate(conversations: Conversation[], now = new Date()): [string, Conversation[]][] {
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime()
  const day = 86_400_000
  const groups = new Map<string, Conversation[]>()
  for (const c of conversations) {
    const t = new Date(c.updated_at).getTime()
    const label = c.pinned ? 'Pinned'
      : t >= today ? 'Today'
      : t >= today - day ? 'Yesterday'
      : t >= today - 7 * day ? 'Last 7 days'
      : new Date(t).toLocaleDateString(undefined, { month: 'long', year: 'numeric' })
    groups.set(label, [...(groups.get(label) ?? []), c])
  }
  return [...groups]
}

/** Models write math as \(x\), \[x\], $x$ or $$x$$. Turns them all into $$, leaving code and prices like $5 alone. */
export function normalizeMath(text: string): string {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/)
    .map((part, i) =>
      i % 2 ? part : part
        .replace(/\\\[([\s\S]+?)\\\]/g, (_, m) => `\n$$\n${m.trim()}\n$$\n`)
        .replace(/\\\((.+?)\\\)/g, (_, m) => `$$${m.trim()}$$`)
        .replace(/(?<![\\$\w])\$(?![\s\d$])([^$\n]+?)(?<![\s\\])\$(?![\d$])/g, (_, m) => `$$${m}$$`),
    )
    .join('')
}

export function toMarkdown(title: string, messages: Message[], agentName?: string): string {
  return [`# ${title}`, ...messages.map((m) => `**${m.role === 'user' ? 'You' : (agentName ?? m.model ?? 'Assistant')}**\n\n${m.content}`)].join('\n\n') + '\n'
}

export function download(filename: string, text: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown' }))
  a.download = filename
  a.click()
  URL.revokeObjectURL(a.href)
}
