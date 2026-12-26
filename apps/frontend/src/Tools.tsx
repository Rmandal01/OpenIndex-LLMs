import { Ban, Check, ChevronRight, CircleAlert, CornerDownRight, LoaderCircle, Wrench } from 'lucide-react'
import { useId, useRef, useState } from 'react'
import { api, type ToolRun } from './api'
import { ConnectCard } from './ConnectCard'
import { Markdown } from './Markdown'

const LABEL: Record<ToolRun['status'], string> = {
  waiting: 'Waiting for your approval', running: 'Running', done: 'Done', error: 'Failed', denied: 'Declined', stopped: 'Stopped',
}

function StatusIcon({ status }: { status: ToolRun['status'] }) {
  if (status === 'running') return <LoaderCircle size={14} className="animate-spin text-muted" />
  if (status === 'done') return <Check size={14} className="text-muted" />
  if (status === 'error') return <CircleAlert size={14} className="text-red-400 [[data-theme=light]_&]:text-red-700" />
  if (status === 'denied') return <Ban size={14} className="text-muted" />
  return <Wrench size={14} />
}

/** Shows characters that are invisible or reorder text, so a command can't look like a different one. */
const reveal = (command: string) =>
  command.replace(/[\p{Cc}\p{Cf}]/gu, (c) => (c === '\n' || c === '\t' ? c : `\\u{${c.codePointAt(0)!.toString(16)}}`))

/** A tool call, with Allow and Deny while it waits for the user. */
export function ToolCard({ run }: { run: ToolRun }) {
  const [sent, setSent] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const waiting = run.status === 'waiting'
  const id = useId()
  const summary = useRef<HTMLElement>(null)
  const builtIn = run.app === 'Index'
  const alwaysAsks = !builtIn && run.can_always_allow === false
  const command = builtIn && run.tool === 'run_command' && typeof run.args.command === 'string' ? reveal(run.args.command) : null

  const decide = async (decision: 'allow' | 'always' | 'deny') => {
    setSent(true)
    summary.current?.focus() // the buttons are about to go
    setError(null)
    try {
      await api.post(`/approvals/${encodeURIComponent(run.id)}`, { decision })
    } catch (e) {
      setError((e as Error).message)
      setSent(false)
    }
  }

  return (
    <div className={`my-3 rounded-2xl border ${waiting ? 'border-muted' : 'border-line'} bg-raised text-sm`}>
      <details open={waiting} className="group/tool">
        <summary ref={summary} className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5">
          <StatusIcon status={run.status} />
          <span><span className="text-muted">{run.app} ·</span> {run.tool}</span>
          <span className="ml-auto text-xs text-muted">{LABEL[run.status]}</span>
          <ChevronRight size={14} className="text-muted transition-transform group-open/tool:rotate-90" />
        </summary>
        <div className="border-t border-line px-4 py-3">
          <p className="mb-1 text-xs text-muted">{command === null ? 'Input' : 'Command'}</p>
          <pre className={`${waiting && command !== null ? '' : 'max-h-60'} overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs`}>{command ?? JSON.stringify(run.args, null, 2)}</pre>
          {run.result && (
            <>
              <p className="mb-1 mt-3 text-xs text-muted">Result</p>
              <pre className="max-h-80 overflow-auto whitespace-pre-wrap break-words rounded-lg bg-bg p-2 text-xs">{run.result}</pre>
            </>
          )}
        </div>
      </details>
      {waiting && (
        <div role="group" aria-labelledby={`${id}-reason ${id}-warning ${id}-question`} className="flex flex-wrap items-center gap-2 border-t border-line px-4 py-3">
          {run.reason && <p id={`${id}-reason`} className="w-full min-w-0 break-words">Auto review: {run.reason}</p>}
          {command !== null && <p id={`${id}-warning`} className="w-full">This runs with your access to the whole computer, not only the workspace folder. It can read, change or delete anything you can.</p>}
          {alwaysAsks && <p className="w-full text-muted">Changes in Google apps always ask.</p>}
          <span id={`${id}-question`} className="mr-auto text-muted">{command === null ? 'Run this tool?' : 'Run this command?'}</span>
          <button className="btn !h-8 !px-3 text-xs" disabled={sent} onClick={() => decide('deny')}>Deny</button>
          {!builtIn && !alwaysAsks && <button className="btn !h-8 !px-3 text-xs" disabled={sent} title={`Run ${run.tool} without asking from now on`} onClick={() => decide('always')}>Always allow</button>}
          <button className="btn btn-primary !h-8 !px-3 text-xs" disabled={sent} onClick={() => decide('allow')}>Allow once</button>
          {error && <p role="alert" className="w-full text-red-400 [[data-theme=light]_&]:text-red-700">{error}</p>}
        </div>
      )}
    </div>
  )
}

/** A handoff that worked is one line. One that failed keeps its card, which shows why. */
const isHandoff = (run: ToolRun) => run.app === 'Index' && run.tool === 'hand_off' && (run.status === 'running' || run.status === 'done')

function Handoff({ run }: { run: ToolRun }) {
  return (
    <p className="my-3 flex gap-2 text-sm text-muted">
      <CornerDownRight size={14} className="mt-[3px] flex-none" />
      <span className="min-w-0 break-words">Handed to <span className="text-fg">{String(run.args.to)}</span>: {String(run.args.task)}</span>
    </p>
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
    parts.push(isHandoff(run) ? <Handoff key={run.id} run={run} /> : run.connect ? <ConnectCard key={run.id} run={run} /> : <ToolCard key={run.id} run={run} />)
  })
  if (pos < text.length) parts.push(<Markdown key="end" text={text.slice(pos)} />)
  return <>{parts}</>
}
