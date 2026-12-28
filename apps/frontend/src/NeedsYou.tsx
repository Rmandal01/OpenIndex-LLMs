import { useState } from 'react'
import { api } from './api'
import { reveal } from './format'

/** Above the message box, after a routine asked for something and nobody was there to answer. */
export function NeedsYou({ id, name, onChanged }: { id: string; name: string; onChanged: () => void }) {
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const act = async (work: () => Promise<unknown>) => {
    setSent(true)
    setError(null)
    try {
      await work()
      onChanged() // so the question comes at once
    } catch (e) {
      setError((e as Error).message)
      setSent(false)
    }
  }
  return (
    <div role="group" aria-label="Needs you" className="mb-3 flex flex-wrap items-center gap-2 rounded-2xl border border-line px-4 py-3 text-sm">
      <p className="min-w-40 flex-1 [overflow-wrap:anywhere]"><span className="font-medium">Needs you.</span> The routine "<bdi>{reveal(name)}</bdi>" needed your OK, and you weren't there.</p>
      <div className="flex gap-2">
        <button className="btn btn-primary !h-8 pointer-coarse:!h-11" disabled={sent} onClick={() => act(() => api.post(`/routines/runs/${id}/again`, {}))}>Ask me again</button>
        <button className="btn !h-8 pointer-coarse:!h-11" disabled={sent} onClick={() => act(() => api.delete(`/routines/runs/${id}/needs-you`))}>Dismiss</button>
      </div>
      {error && <p role="alert" className="w-full">{error}</p>}
    </div>
  )
}
