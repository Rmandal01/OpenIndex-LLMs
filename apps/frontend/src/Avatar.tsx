import { useEffect, useMemo, useRef, useSyncExternalStore, type ComponentProps } from 'react'
import { createVisi, Visi } from 'visi-react'
import type { AgentDraft } from './api'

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

let kind: 'live' | 'still' | 'none' | undefined
/**
 * How this browser can show the figures. Without a graphics card, drawing a picture of one freezes the page for several seconds,
 * so only an agent being edited is live there and the rest are plain faces. Asked once, as asking takes up one of the few WebGL contexts.
 */
export function graphics() {
  if (!kind) {
    const gl = document.createElement('canvas').getContext('webgl')
    const info = gl?.getExtension('WEBGL_debug_renderer_info')
    const name = gl ? String(gl.getParameter(info ? info.UNMASKED_RENDERER_WEBGL : gl.RENDERER)) : ''
    kind = !gl ? 'none' : /swiftshader|llvmpipe|softpipe|basic render/i.test(name) ? 'still' : 'live' // the ones drawn by the processor
    gl?.getExtension('WEBGL_lose_context')?.loseContext()
  }
  return kind
}

/** A plain face in about the colour visi gives the agent (it turns from sand towards red), for browsers without WebGL or a graphics card, and until the real picture is ready. */
export function DrawnFace({ hue }: { hue: number }) {
  return (
    <svg viewBox="0 0 40 40" className="size-full" aria-hidden>
      <path d="M7 34V20a13 13 0 0 1 26 0v14q-13 4-26 0Z" fill={`hsl(${46 - hue} 42% 72%)`} />
      <rect x="11.5" y="19" width="6" height="8" rx="3" fill="#fff" /><rect x="22.5" y="19" width="6" height="8" rx="3" fill="#fff" />
    </svg>
  )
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

/** An agent's picture, filling its box. */
export function Picture({ look }: { look: Look }) {
  const picture = usePicture(look)
  return picture ? <img src={picture} alt="" className="size-full" draggable={false} /> : <DrawnFace hue={look.hue} />
}

export function Avatar({ agent, size, unread = false }: { agent: Look & { name: string }; size: number; unread?: boolean }) {
  return (
    <span className="relative block flex-none" style={{ width: size, height: size }}>
      <Picture look={agent} />
      {unread && (
        <span className="absolute bottom-0 right-0 size-2.5 rounded-full border-2 border-bg bg-fg" role="img" aria-label="Unread reply" />
      )}
    </span>
  )
}

const SIZE = 256 // the largest a still figure is shown

/** Mount once. Draws queued faces one at a time. */
export function AvatarRenderer() {
  const job = useSyncExternalStore(subscribe, () => queue[0])
  return job && graphics() === 'live' ? <Painter key={key(job)} look={job} /> : null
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
