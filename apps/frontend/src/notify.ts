import type { Agent, Conversation } from './api'

let mine = false
let queued = false
const hold = () => {
  mine = true
  return new Promise<void>(() => {}) // until the tab closes, or another takes it
}
const lost = () => {
  mine = false
  queue()
}
function queue() {
  if (queued) return
  queued = true
  navigator.locks.request('notify', () => {
    queued = false
    return hold()
  }).catch(lost)
}

/** Only one tab notifies: the one used last, or another once that is closed. So nothing shows while you look at any of them. */
export function takeTurns() {
  const take = () => { if (!mine) navigator.locks.request('notify', { steal: true }, hold).catch(lost) }
  window.addEventListener('focus', take)
  if (document.hasFocus()) take()
  else queue()
}

/** Shows a desktop notification for each agent chat that finished or began to need approval between two polls. */
export function notify(before: Conversation[], after: Conversation[], agents: Agent[]) {
  if (!mine || document.hasFocus() || typeof Notification === 'undefined' || Notification.permission !== 'granted') return
  for (const c of after) {
    const name = c.agent_ids.length ? c.title || 'Group chat' : agents.find((a) => a.id === c.agent_id)?.name
    if (!name) continue // a chat without an agent
    const was = before.find((b) => b.id === c.id)
    const asks = c.activity === 'waiting' && was?.activity !== 'waiting'
    // A short turn can start and end between two polls, and then only its unread reply shows.
    const finished = !c.activity && (was?.activity || (c.unread && (!was?.unread || c.updated_at !== was.updated_at)))
    if (!asks && !finished) continue
    const shown = new Notification(name, { body: asks ? 'Needs your approval' : 'Finished', tag: c.id }) // a newer one replaces it
    shown.onclick = () => {
      window.focus()
      shown.close()
    }
  }
}
