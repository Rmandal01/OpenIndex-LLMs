import type { Agent, Conversation } from './api'

/** Shows a desktop notification for each agent chat that finished or began to need approval between two polls. */
export function notify(before: Conversation[], after: Conversation[], agents: Agent[]) {
  if (document.hasFocus() || typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  for (const c of after) {
    const name = c.agent_ids.length ? c.title || 'Group chat' : agents.find((a) => a.id === c.agent_id)?.name
    if (!name) continue // a chat without an agent
    const was = before.find((b) => b.id === c.id)
    const asks = c.activity === 'waiting' && was?.activity !== 'waiting'
    // A short turn can start and end between two polls, and then only its unread reply shows.
    const finished = !c.activity && (was?.activity || (c.unread && (!was?.unread || c.updated_at !== was.updated_at)))
    if (!asks && !finished) continue
    const shown = new Notification(name, { body: asks ? 'Needs your approval' : 'Finished', tag: c.id }) // one per chat, even with several windows
    shown.onclick = () => {
      window.focus()
      shown.close()
    }
  }
}
