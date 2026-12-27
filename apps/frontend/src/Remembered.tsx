import { useEffect, useRef, useState } from 'react'
import { api, type Memory, type ToolRun } from './api'
import { reveal } from './format'
import { ConfirmButton } from './ui'

/** Whether a step saved a memory for every agent, by what the backend saved and not by what the agent asked for. */
export const isShared = (run: ToolRun) => run.memory?.shared === true

const asked = new Map<string, Promise<Memory[]>>()
/** The memories there are now. Steps that ask at the same time share one request. */
function memories(id: string | null) { // of the agent; without it, only the shared ones
  const path = id ? `/memories?agent_id=${encodeURIComponent(id)}` : '/memories'
  if (!asked.has(path)) asked.set(path, api.get<Memory[]>(path).finally(() => asked.delete(path)))
  return asked.get(path)!
}

/** What an agent saved to its memory, in full, with a way to delete it. */
export function Remembered({ run, agentId }: { run: ToolRun; agentId: string | null }) {
  const [gone, setGone] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const line = useRef<HTMLDivElement>(null)
  const shared = isShared(run)
  const { id } = run.memory!
  useEffect(() => {
    if (!shared && !agentId) return
    let here = true
    memories(shared ? null : agentId).then((all) => { if (here && !all.some((m) => m.id === id)) setGone(true) }, () => {}) // then Delete finds out
    return () => { here = false }
  }, [id, shared, agentId])

  const remove = async () => {
    line.current?.focus() // the button is about to go
    setError(null)
    try {
      await api.delete(`/memories/${encodeURIComponent(id)}`)
      setGone(true)
    } catch (e) {
      if ((e as { status?: number }).status === 404) setGone(true)
      else setError((e as Error).message)
    }
  }

  return (
    <div ref={line} tabIndex={-1} className="my-2 text-sm text-muted">
      <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{gone ? 'Deleted from memory: ' : shared ? 'Saved for all agents: ' : 'Saved to its memory: '}<bdi className={gone ? '' : 'text-fg'}>{reveal(String(run.args.content))}</bdi></p>
      {!gone && <ConfirmButton label="Delete from memory" confirm={shared ? 'Delete for all agents?' : 'Delete?'} className="btn mt-1 !h-7 !px-3 text-xs" onConfirm={() => void remove()}>Delete</ConfirmButton>}
      {error && <p role="alert" className="mt-1 text-red-400 [[data-theme=light]_&]:text-red-700">{error}</p>}
    </div>
  )
}
