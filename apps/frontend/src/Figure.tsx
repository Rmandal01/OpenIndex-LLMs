import { useEffect, useMemo, useRef } from 'react'
import { createVisi } from 'visi-react'
import type { AgentDraft } from './api'
import { graphics, LiveVisi, Picture } from './Avatar'

export type Activity = 'idle' | 'listening' | 'thinking' | 'speaking' | 'waiting' // waiting: for your approval
type Look = Pick<AgentDraft, 'head' | 'body' | 'hue' | 'mood'>

/** Index's own character, for chats without an agent. It is not an agent and isn't saved anywhere. */
export const INDEX = { name: 'Index', head: 'dome', body: 'shrug', hue: 180, mood: 'warm' } satisfies Look & { name: string }

/** An agent's face. It morphs when the character changes, and acts out what the agent is doing. */
export function Figure({ agent, activity = 'idle', failed = false, editing = false }: {
  agent: Look & { name: string }; activity?: Activity; failed?: boolean
  editing?: boolean // live on slow graphics too: starting once is quicker than a new picture for every change
}) {
  const { head, body, hue, mood } = agent
  // Colours are fixed when a visi is created; everything else changes on the live one.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const visi = useMemo(() => createVisi({ head, body, restingMood: mood, colours: { turn: hue } }), [hue])
  const previous = useRef(activity)

  useEffect(() => visi.character({ head, body }), [visi, head, body])
  useEffect(() => visi.setRestingMood(mood), [visi, mood])
  useEffect(() => {
    ;({ idle: visi.idle, listening: visi.listen, thinking: visi.think, speaking: visi.speak, waiting: visi.listen })[activity]()
    if (activity === 'idle' && previous.current === 'speaking' && !failed) visi.feel('warm', { hold: 2 })
    if (activity === 'thinking' && previous.current !== 'thinking') visi.accent('soft-nod') // it got the message
    if (activity === 'waiting') visi.feel('curious')
    else if (previous.current === 'waiting') visi.feel(null)
    previous.current = activity
  }, [visi, activity, failed])
  useEffect(() => {
    if (failed) visi.feel('deflated', { hold: 5 })
  }, [visi, failed])

  const label = agent.name ? `${agent.name}, ${activity}` : 'Agent preview'
  if (graphics() === 'none' || (graphics() === 'still' && !editing)) {
    return <div role="img" aria-label={label} className={`size-full ${activity === 'thinking' || activity === 'speaking' ? 'waiting' : ''}`}><Picture look={agent} /></div>
  }
  return <LiveVisi key={hue} visi={visi} label={label} /> // a new visi needs a canvas of its own, as the old one's is given up
}
