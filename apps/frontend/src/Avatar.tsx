import { useEffect, useMemo, useRef, useSyncExternalStore } from 'react'
import { createVisi } from 'visi-react'
import type { AgentDraft } from './api'
import { LiveVisi } from './Figure'

/**
 * Agent faces for lists. A page can only keep about 16 live WebGL canvases, so each face is drawn once
 * by a single hidden renderer and kept as a picture. Live, animated figures are used only in a chat.
 */
type Look = Pick<AgentDraft, 'head' | 'body' | 'hue' | 'mood'>

const key = (a: Look) => `${a.head}|${a.body}|${a.hue}|${a.mood}`
const pictures = new Map<string, string>()
let queue: Look[] = []
const listeners = new Set<() => void>()
const changed = () => listeners.forEach((l) => l())
const subscribe = (l: () => void) => (listeners.add(l), () => void listeners.delete(l))

function usePicture(look: Look): string | undefined {
  const k = key(look)
  const picture = useSyncExternalStore(subscribe, () => pictures.get(k))
  useEffect(() => {
    if (!pictures.has(k) && !queue.some((q) => key(q) === k)) {
      queue = [...queue, look]
      changed()
    }
  })
  return picture
}

export function Avatar({ agent, size, unread = false }: { agent: Look & { name: string }; size: number; unread?: boolean }) {
  const picture = usePicture(agent)
  return (
    <span className="relative flex-none" style={{ width: size, height: size }}>
      {picture
        ? <img src={picture} alt="" width={size} height={size} draggable={false} />
        : <span className="block size-full rounded-full bg-line" />}
      {unread && (
        <span className="absolute bottom-0 right-0 size-2.5 rounded-full border-2 border-bg bg-fg" role="img" aria-label="Unread reply" />
      )}
    </span>
  )
}

const SIZE = 128

/** Mount once. Draws queued faces one at a time. */
export function AvatarRenderer() {
  const job = useSyncExternalStore(subscribe, () => queue[0])
  return job ? <Painter key={key(job)} look={job} /> : null
}

function Painter({ look }: { look: Look }) {
  const box = useRef<HTMLDivElement>(null)
  const visi = useMemo(
    () => createVisi({ head: look.head, body: look.body, restingMood: look.mood, colours: { turn: look.hue }, followPointer: false }),
    [look],
  )

  useEffect(() => {
    let frame = 0
    const done = (picture?: string) => {
      if (picture) pictures.set(key(look), picture)
      queue = queue.slice(1)
      changed()
    }
    // Give the figure time to settle, then read the canvas in the frame right after visi draws it.
    const wait = setTimeout(() => {
      frame = requestAnimationFrame(() => {
        const canvas = box.current?.querySelector('canvas')
        try {
          done(canvas?.toDataURL('image/png'))
        } catch {
          done()
        }
      })
    }, 900)
    return () => {
      clearTimeout(wait)
      cancelAnimationFrame(frame)
    }
  }, [look])

  return (
    <div ref={box} aria-hidden className="pointer-events-none fixed left-0 top-0 opacity-0" style={{ width: SIZE, height: SIZE }}>
      <LiveVisi visi={visi} framing="face" target={{ x: 0, y: 0 }} />
    </div>
  )
}
