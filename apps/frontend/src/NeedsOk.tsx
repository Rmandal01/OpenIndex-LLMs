import { ShieldQuestionMark } from 'lucide-react'

/** The mark of Index's own questions. No reply can make this icon, so it stands nowhere else in the page. */
export function NeedsOk() {
  return <p className="flex items-center gap-1.5 text-[13px] text-muted"><ShieldQuestionMark size={16} className="flex-none text-fg" aria-hidden />Needs your OK</p>
}

/** Whether a click may still have been meant for the question that was here before. */
export const tooSoon = (shown: number) => performance.now() - shown < 500

/** Keeps clicks from the buttons of the questions in `list` until the clicked one has been in view and uncovered for half a second, at the same size of the list, without moving up in it. A click just after something has closed was meant for that. */
export function guardQuestions(list: HTMLElement) {
  let since = new WeakMap<Element, number[]>() // for three points in the part of a button that is in view: since when it can be seen
  const places = new WeakMap<Element, number>() // in the list, however it is scrolled
  let size = ''
  const look = () => {
    const view = list.getBoundingClientRect()
    if (size !== (size = `${view.width} ${view.height}`)) since = new WeakMap()
    for (const button of list.querySelectorAll('[data-question] button:not(dialog *)')) {
      const at = button.getBoundingClientRect()
      const place = at.top + list.scrollTop
      if (place < places.get(button)! - 2) since.delete(button) // up, as something above it folded; not down, or text growing there would keep it from working
      places.set(button, place)
      const top = Math.max(at.top, view.top)
      const bottom = Math.min(at.bottom, view.bottom)
      since.set(button, [0.1, 0.5, 0.9].map((part, i) =>
        top < bottom && button.contains(document.elementFromPoint(at.left + at.width * part, (top + bottom) / 2))
          ? Math.min(since.get(button)?.[i] ?? Infinity, performance.now()) : Infinity))
    }
  }
  const asked = (e: MouseEvent) => (e.target as Element).closest('[data-question] button:not(dialog *)')
  const early = (button: Element) => {
    look()
    const seen = since.get(button)!.filter((time) => time < Infinity) // a point can stay covered, by something that doesn't cover the others
    return !seen.length || seen.some(tooSoon)
  }
  let held: Element | null = null // pressed too early, so letting go later doesn't count either
  const onDown = (e: MouseEvent) => {
    const button = asked(e)
    held = button && early(button) ? button : null
    if (held) e.preventDefault() // or it gets the focus, and the next space typed presses it
  }
  const onClick = (e: MouseEvent) => {
    const button = asked(e)
    if (button && e.detail && (button === held || early(button))) e.stopPropagation() // 0: by keyboard
  }
  look()
  const timer = setInterval(look, 100)
  list.addEventListener('mousedown', onDown, true)
  list.addEventListener('click', onClick, true)
  return () => {
    clearInterval(timer)
    list.removeEventListener('mousedown', onDown, true)
    list.removeEventListener('click', onClick, true)
  }
}
