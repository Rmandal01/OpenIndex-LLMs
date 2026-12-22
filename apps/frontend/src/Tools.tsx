import { Ban, Check, ChevronRight, CircleAlert, LoaderCircle, Wrench } from 'lucide-react'
import { useState } from 'react'
import { api, type ToolRun } from './api'
import { Markdown } from './Markdown'

const LABEL: Record<ToolRun['status'], string> = {
  waiting: 'Waiting for your approval', running: 'Running', done: 'Done', error: 'Failed', denied: 'Declined', stopped: 'Stopped',
}

function StatusIcon({ status }: { status: ToolRun['status'] }) {
  if (status === 'running') return <LoaderCircle size={14} className="animate-spin text-muted" />
  if (status === 'done') return <Check size={14} className="text-muted" />
  if (status === 'error') return <CircleAlert size={14} className="text-red-400" />
  if (status === 'denied') return <Ban size={14} className="text-muted" />
  return <Wrench size={14} />
}

/** A tool call, with Allow and Deny while it waits for the user. */
export function ToolCard({ run }: { run: ToolRun }) {
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const waiting = run.status === 'waiting'
  const args = JSON.stringify(run.args, null, 2)

  const decide = async (decision: 'allow' | 'always' | 'deny') => {
    setSent(true)
    setError(null)
    try {
      await api.post(`/approvals/${encodeURIComponent(run.id)}`, { decision })
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <div className={`my-3 rounded-2xl border ${waiting ? 'border-muted' : 'border-line'} bg-raised text-sm`}>
      <details open={waiting} className="group/tool">
        <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5">
          <StatusIcon status={run.status} />
          <span><span className="text-muted">{run.app} ·</span> {run.tool}</span>
          <span className="ml-auto text-xs text-muted">{LABEL[run.status]}</span>
          <ChevronRight size={14} className="text-muted transition-transform group-open/tool:rotate-90" />
        </summary>
        <div className="border-t border-line px-4 py-3">
          <p className="mb-1 text-xs text-muted">Input</p>
          <pre className="max-h-60 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs">{args}</pre>
          {run.result && (
            <>
              <p className="mb-1 mt-3 text-xs text-muted">Result</p>
              <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs">{run.result}</pre>
            </>
          )}
        </div>
      </details>
      {waiting && (
        <div className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-3">
          <span className="mr-auto text-muted">Run this tool?</span>
          <button className="btn !h-8 !px-3 text-xs" disabled={sent} onClick={() => decide('deny')}>Deny</button>
          <button className="btn !h-8 !px-3 text-xs" disabled={sent} title={`Run ${run.tool} without asking from now on`} onClick={() => decide('always')}>Always allow</button>
          <button className="btn btn-primary !h-8 !px-3 text-xs" disabled={sent} onClick={() => decide('allow')}>Allow once</button>
          {error && <p role="alert" className="w-full text-red-400">{error}</p>}
        </div>
      )}
    </div>
  )
}

/** A reply's text with its tool calls placed where they happened. */
export function ReplyBody({ text, tools }: { text: string; tools: ToolRun[] }) {
  if (!tools.length) return <Markdown text={text} />
  const parts: React.ReactNode[] = []
  let pos = 0
  tools.forEach((run, i) => {
    if (run.at > pos) parts.push(<Markdown key={`t${i}`} text={text.slice(pos, run.at)} />)
    pos = Math.max(pos, run.at)
    parts.push(<ToolCard key={run.id} run={run} />)
  })
  if (pos < text.length) parts.push(<Markdown key="end" text={text.slice(pos)} />)
  return <>{parts}</>
}
