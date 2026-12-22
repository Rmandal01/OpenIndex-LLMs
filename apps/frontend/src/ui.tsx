import { Check, Copy } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'

/** Asks once more, in place, before running something that can't be undone. */
export function ConfirmButton({ label, confirm, className, children, onConfirm }: {
  label: string; confirm: string; className: string; children: ReactNode; onConfirm: () => void
}) {
  const [asking, setAsking] = useState(false)
  return (
    <button
      type="button" aria-label={asking ? confirm : label} title={asking ? undefined : label}
      className={asking ? 'btn btn-primary !h-7 !px-3 text-xs' : className}
      onBlur={() => setAsking(false)} onPointerLeave={() => setAsking(false)}
      onClick={(e) => {
        e.stopPropagation()
        if (asking) onConfirm()
        setAsking(!asking)
      }}
    >
      {asking ? confirm : children}
    </button>
  )
}

export function CopyButton({ text, label = 'Copy' }: { text: string | (() => string); label?: string }) {
  const [copied, setCopied] = useState(false)
  useEffect(() => {
    if (!copied) return
    const t = setTimeout(() => setCopied(false), 1500)
    return () => clearTimeout(t)
  }, [copied])
  return (
    <button type="button" className="icon-btn" aria-label={copied ? 'Copied' : label} title={label}
      onClick={() => navigator.clipboard.writeText(typeof text === 'function' ? text() : text).then(() => setCopied(true), () => {})}>
      {copied ? <Check size={14} /> : <Copy size={14} />}
    </button>
  )
}
