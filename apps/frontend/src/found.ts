import { useSyncExternalStore } from 'react'

/** The message that a link elsewhere on the page leads to, until its chat has shown it. */
let wanted: string | null = null
const listeners = new Set<() => void>()

export function want(id: string | null) {
  wanted = id
  listeners.forEach((l) => l())
}

export const useWanted = () => useSyncExternalStore((l) => { listeners.add(l); return () => listeners.delete(l) }, () => wanted)
