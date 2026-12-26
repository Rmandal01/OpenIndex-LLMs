import { expect, test } from 'vitest'
import type { Agent, Conversation } from './api'
import { arrange } from './Sidebar'

const agent = (id: string, more: Partial<Agent> = {}) => ({ id, name: id, group_name: '', pinned: false, hidden: false, ...more }) as Agent
const chat = (id: string, more: Partial<Conversation> = {}) =>
  ({ id, title: id, agent_id: null, agent_ids: [], pinned: 0, hidden: 0, updated_at: new Date().toISOString(), ...more }) as Conversation

test('the sidebar lists each agent and chat once, with the primary agent first', () => {
  const agents = [agent('a'), agent('b', { pinned: true }), agent('c', { pinned: true }), agent('d', { hidden: true })]
  const chats = [chat('group', { agent_ids: ['a', 'b'] }), chat('plain'), chat('with-a', { agent_id: 'a' }), chat('gone', { hidden: 1 })]
  const list = arrange(agents, chats, 'c')
  expect(list.primary?.id).toBe('c')
  expect(list.pinned.map((a) => a.id)).toEqual(['b'])
  expect(list.sections.map(([, items]) => items.map((a) => a.id))).toEqual([['a']])
  expect(list.groupChats.map((c) => c.id)).toEqual(['group'])
  expect(list.dated.flatMap(([, items]) => items.map((c) => c.id))).toEqual(['plain'])
})

test('a primary agent that was deleted or hidden counts as none', () => {
  expect(arrange([agent('a')], [], 'deleted').primary).toBeUndefined()
  expect(arrange([agent('a', { hidden: true })], [], 'a').primary).toBeUndefined()
})
