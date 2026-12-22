import { useEffect, useMemo, useRef, type ComponentProps } from 'react'
import { createVisi, Visi } from 'visi-react'
import type { AgentDraft } from './api'

export type Activity = 'idle' | 'listening' | 'thinking' | 'speaking'

/** An agent's face. It morphs when the character changes, and acts out what the agent is doing. */
export function Figure({ agent, activity = 'idle', failed = false }: {
  agent: Pick<AgentDraft, 'name' | 'head' | 'body' | 'hue' | 'mood'>; activity?: Activity; failed?: boolean
}) {
  const { head, body, hue, mood } = agent
  // Colours are fixed when a visi is created; everything else changes on the live one.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const visi = useMemo(() => createVisi({ head, body, restingMood: mood, colours: { turn: hue } }), [hue])
  const previous = useRef(activity)

  useEffect(() => visi.character({ head, body }), [visi, head, body])
  useEffect(() => visi.setRestingMood(mood), [visi, mood])
  useEffect(() => {
    ;({ idle: visi.idle, listening: visi.listen, thinking: visi.think, speaking: visi.speak })[activity]()
    if (activity === 'idle' && previous.current === 'speaking' && !failed) visi.feel('warm', { hold: 2 })
    previous.current = activity
  }, [visi, activity, failed])
  useEffect(() => {
    if (failed) visi.feel('deflated', { hold: 5 })
  }, [visi, failed])

  return <LiveVisi visi={visi} label={agent.name ? `${agent.name}, ${activity}` : 'Agent preview'} />
}

/**
 * visi's own cleanup leaves the WebGL context to the garbage collector, and Chrome only allows about 16
 * at once. Releasing it on unmount keeps morphing figures and drawing avatars from starving each other.
 */
export function LiveVisi(props: ComponentProps<typeof Visi>) {
  const box = useRef<HTMLDivElement>(null)
  useEffect(() => {
    const canvas = box.current?.querySelector('canvas')
    return () => canvas?.getContext('webgl')?.getExtension('WEBGL_lose_context')?.loseContext()
  }, [props.visi])
  return <div ref={box} className="size-full"><Visi {...props} /></div>
}
