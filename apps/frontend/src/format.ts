import type { Conversation, Message, Schedule } from './api'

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
  return [`# ${title}`, ...messages.map((m) => `**${m.role === 'user' ? (m.source_name ?? 'You') : (m.agent_name ?? agentName ?? m.model ?? 'Assistant')}**\n\n${m.content}`)].join('\n\n') + '\n'
}

const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

const dayText = (date: string) => new Date(`${date}T00:00:00Z`).toLocaleDateString('en-US', { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric', timeZone: 'UTC' })

/** A routine's schedule in plain words: "Every 30 minutes", "Weekdays at 08:00". */
export function scheduleText(schedule: Schedule): string {
  if ('every_minutes' in schedule) {
    const m = schedule.every_minutes
    return m === 60 ? 'Every hour' : m % 60 ? `Every ${m} minutes` : `Every ${m / 60} hours`
  }
  if ('date' in schedule) return `Once, on ${dayText(schedule.date)} at ${schedule.time}`
  if ('month_day' in schedule) {
    const day = schedule.month_day
    if (day < 0) return `On the last day of each month at ${schedule.time}`
    const end = { one: 'st', two: 'nd', few: 'rd', other: 'th' }[new Intl.PluralRules('en', { type: 'ordinal' }).select(day) as 'one']
    return `On the ${day}${end} of each month${day > 28 ? ', or its last day,' : ''} at ${schedule.time}`
  }
  const days = [...schedule.days].sort()
  const names = days.map((d) => DAYS[d])
  const when = days.length === 7 ? 'Every day'
    : days.join() === '0,1,2,3,4' ? 'Weekdays'
    : days.join() === '5,6' ? 'Weekends'
    : names.length > 1 ? `${names.slice(0, -1).join(', ')} and ${names.at(-1)}` : names[0]
  return `${when} at ${schedule.time}`
}

/** What to know before a yes to a routine that runs more often than every hour. */
export function oftenText(schedule: Schedule): string | null {
  if (!('every_minutes' in schedule) || !(schedule.every_minutes >= 5 && schedule.every_minutes < 60)) return null
  return `It runs up to ${Math.floor(1440 / schedule.every_minutes)} times a day, and each run uses requests of your AI model. A free model may reach its daily limit, and then your chats stop too.`
}

export function download(filename: string, text: string) {
  const a = document.createElement('a')
  a.href = URL.createObjectURL(new Blob([text], { type: 'text/markdown' }))
  a.download = filename
  a.click()
  URL.revokeObjectURL(a.href)
}

/** The start of a message on one line, without the marks of its formatting. The text may begin or end within a link. */
export const excerpt = (text: string) => reveal(text.slice(0, 400).replace(/!?\[([^[\]]*)\]\([^()\s]*(\)|…?$)/g, '$1').replace(/^([^[\]]*)\]\([^()\s]*\)/, '$1').replace(/!?\[([^[\]]*)$/, '$1').replace(/^\s*(#+|>|[-*]) +/gm, '').replace(/\*\*|`+/g, '').replace(/\s+/g, ' ').trim())

/** Shows characters that are invisible or reorder text, so what the user approves can't look like something else. */
export const reveal = (text: string) =>
  text.replace(/[\p{Cc}\p{Cf}\p{Cs}\p{Zl}\p{Zp}\u115f\u1160\u3164\uffa0]/gu, (c) => (c === '\n' || c === '\t' ? c : `\\u{${c.codePointAt(0)!.toString(16)}}`))
