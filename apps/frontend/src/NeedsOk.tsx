import { ShieldQuestionMark } from 'lucide-react'

/** The mark of Index's own questions. No reply can make this icon, so it stands nowhere else in the page. */
export function NeedsOk() {
  return <p className="flex items-center gap-1.5 text-xs text-muted"><ShieldQuestionMark size={14} className="flex-none text-fg" aria-hidden />Needs your OK</p>
}

/** Whether a click may still have been meant for the question that was here before. */
export const tooSoon = (shown: number) => performance.now() - shown < 500
