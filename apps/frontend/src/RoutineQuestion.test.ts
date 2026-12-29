import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { RoutineAsked, ShownRoutine } from './api'
import { Question } from './Tools'

const mail: ShownRoutine = {
  name: 'Morning mail', task: 'Read new mail.\nWrite three lines.', schedule: { time: '09:00', days: [0, 1, 2, 3, 4] }, timezone: 'Europe/Berlin', paused: false,
  next_run_at: '2026-12-28T08:00:00.000Z', apps: [{ name: 'Gmail', kind: 'gmail', free: true, always: [] }],
}
/** The card as text. Its tags become spaces, so what is in one piece can be searched for. */
const card = (asked: Partial<RoutineAsked>) => {
  const routine = { agent: 'Ines', before: null, after: null, outside: false, review: false, commands: false, awake: false, ...asked }
  const run = { id: 'r', app: 'Index', tool: 'create_routine', args: { task: 'MODEL TEXT' }, at: 0, name: 'n', status: 'waiting' as const, result: '', can_always_allow: false, routine }
  return renderToStaticMarkup(createElement(Question, { run, agent: 'Ines' })).replaceAll('&#x27;', "'").replaceAll('&quot;', '"').replace(/<\/?(bdi|span)[^>]*>/g, '').replace(/<[^>]+>/g, '|')
}

test('a new routine is asked about in plain words, from what Index checked', () => {
  const text = card({ after: mail })
  for (const part of ['Let Ines do this by itself?', 'Name, written by Ines', 'Morning mail', 'Weekdays at 09:00 (Europe/Berlin)', 'Next run: Mon, Dec 28, 2026, 09:00.',
    'Gmail: reads and labels your mail, and writes drafts, without asking.', 'Task, written by Ines', 'Read new mail.\nWrite three lines.',
    "It can't send mail from Gmail while you're away.", 'wait up to 30 minutes']) expect(text).toContain(part)
  for (const part of ['MODEL TEXT', 'Always allow', "can't say", 'outside', 'money', 'Auto review', 'commands']) expect(text).not.toContain(part)
})

test('it says what the rules allow and what could go wrong', () => {
  const always = { name: 'Web‮', kind: null, free: false, always: ['fetch'] }
  const text = card({ after: { ...mail, schedule: { every_minutes: 30 }, apps: [{ ...mail.apps![0], free: false }, always] }, outside: true, review: true, commands: true, awake: true })
  for (const part of ['Gmail: asks before every step.', 'Web\\u{202e}: On "Always allow", so it may run without asking: fetch.', 'has read something from outside',
    'It can run commands and change files on this computer without asking.', 'which costs money', 'Auto review may allow steps for you.']) expect(text).toContain(part)
})

test('it says how often a frequent one runs, and what that uses', () => {
  const every = (every_minutes: number, more = {}) => ({ ...mail, schedule: { every_minutes }, ...more })
  expect(card({ after: every(5) })).toContain('It runs up to 288 times a day, and each run uses requests of your AI model. A free model may reach its daily limit, and then your chats stop too.')
  expect(card({ before: mail, after: every(59) })).toContain('up to 24 times a day')
  for (const asked of [{ after: every(60) }, { after: mail }, { before: every(5), after: every(5, { paused: true }) }, { before: every(5) }]) expect(card(asked)).not.toContain('times a day')
})

test('a change shows what is there now and what comes', () => {
  const text = card({ before: mail, after: { ...mail, task: 'Only two lines.', schedule: { time: '09:00', month_day: 1 } } })
  for (const part of ['change this routine?', 'When now|', 'When after your yes|', 'Task now|', 'Task after your yes, written by Ines|', 'Only two lines.']) expect(text).toContain(part)
  expect(text).not.toContain('Name after')
  expect(card({ before: mail, after: { ...mail, paused: true } })).toContain('pause this routine?')
  expect(card({ before: { ...mail, paused: true }, after: mail })).toContain('resume this routine?')
  const gone = card({ before: mail, commands: true })
  expect(gone).not.toContain('commands')
  expect(gone).toContain('delete this routine?')
  expect(gone).not.toContain('30 minutes')
})
