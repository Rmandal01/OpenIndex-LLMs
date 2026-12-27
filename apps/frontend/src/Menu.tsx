import { ChevronRight } from 'lucide-react'
import { useEffect, useLayoutEffect, useRef, useState, type ReactNode } from 'react'

export type MenuItem =
  | 'separator'
  | {
      label: string
      icon?: ReactNode
      onSelect?: () => void
      items?: MenuItem[] // a submenu
      danger?: boolean
      disabled?: boolean
      confirm?: string // asks once more, in place, before running onSelect
    }

export interface MenuAt { x: number; y: number; items: MenuItem[] }

/** Opens a menu at the pointer, or under the button that was pressed. */
export function menuAt(e: React.MouseEvent, items: MenuItem[]): MenuAt {
  e.preventDefault()
  e.stopPropagation()
  if (e.type === 'contextmenu') return { x: e.clientX, y: e.clientY, items }
  const box = e.currentTarget.getBoundingClientRect()
  return { x: box.left, y: box.bottom + 4, items }
}

export function Menu({ at, onClose, onDone = onClose, label = 'Options', sub = false }: {
  at: MenuAt
  onClose: () => void // closes this menu (a submenu returns to its parent)
  onDone?: () => void // closes every level, once an item is chosen
  label?: string
  sub?: boolean
}) {
  const box = useRef<HTMLDivElement>(null)
  const opener = useRef<HTMLElement | null>(null) // gets the focus back, or a keyboard user would start again at the top
  const [pos, setPos] = useState({ left: at.x, top: at.y })
  const [open, setOpen] = useState<{ index: number; at: MenuAt } | null>(null)
  const [confirming, setConfirming] = useState<number | null>(null)

  const done = () => {
    opener.current?.focus() // before the item runs, which may move the focus on
    onDone()
  }

  // Keep the whole menu on screen. A submenu that doesn't fit on the right opens to the left.
  useLayoutEffect(() => {
    const { width, height } = box.current!.getBoundingClientRect()
    const left = at.x + width > innerWidth - 8 ? (sub ? at.x - width * 2 : innerWidth - width - 8) : at.x
    setPos({ left: Math.max(8, left), top: Math.max(8, Math.min(at.y, innerHeight - height - 8)) })
  }, [at, sub])

  useEffect(() => {
    if (sub) return
    opener.current ??= document.activeElement as HTMLElement | null
    box.current?.querySelector<HTMLElement>('[role=menuitem]:not(:disabled)')?.focus()
    const away = (e: Event) => { if (!(e.target as Element).closest?.('[data-menu]')) onClose() }
    document.addEventListener('pointerdown', away)
    window.addEventListener('blur', onClose)
    window.addEventListener('resize', onClose)
    return () => {
      document.removeEventListener('pointerdown', away)
      window.removeEventListener('blur', onClose)
      window.removeEventListener('resize', onClose)
    }
  }, [sub, onClose])

  const openSub = (index: number, button: HTMLElement, items: MenuItem[], focus = false) => {
    const r = button.getBoundingClientRect()
    setOpen({ index, at: { x: r.right + 4, y: r.top - 4, items } })
    if (focus) requestAnimationFrame(() => box.current?.parentElement?.querySelector<HTMLElement>(`[data-sub="${index}"] [role=menuitem]:not(:disabled)`)?.focus())
  }

  const onKeyDown = (e: React.KeyboardEvent) => {
    const items = [...box.current!.querySelectorAll<HTMLElement>(':scope > [role=menuitem]:not(:disabled)')]
    const i = items.indexOf(document.activeElement as HTMLElement)
    const move = (to: number) => { e.preventDefault(); items[(to + items.length) % items.length]?.focus() }
    if (e.key === 'ArrowDown') move(i + 1)
    else if (e.key === 'ArrowUp') move(i - 1)
    else if (e.key === 'Home') move(0)
    else if (e.key === 'End') move(items.length - 1)
    else if (e.key === 'ArrowRight' && document.activeElement?.getAttribute('aria-haspopup')) {
      e.preventDefault()
      ;(document.activeElement as HTMLElement).click()
    } else if (e.key === 'Escape' || (sub && e.key === 'ArrowLeft') || e.key === 'Tab') {
      e.preventDefault()
      e.stopPropagation()
      opener.current?.focus()
      onClose()
    }
  }

  return (
    <>
      <div ref={box} data-menu role="menu" aria-label={label} onKeyDown={onKeyDown} style={pos} onContextMenu={(e) => e.preventDefault()}
        className="appear fixed z-50 min-w-52 rounded-xl border border-line bg-raised p-1 shadow-2xl">
        {at.items.map((item, i) => item === 'separator' ? <div key={i} role="separator" className="my-1 h-px bg-line" /> : (
          <button
            key={item.label} type="button" role="menuitem" disabled={item.disabled}
            aria-haspopup={item.items ? 'menu' : undefined} aria-expanded={item.items ? open?.index === i : undefined}
            onPointerEnter={(e) => { setConfirming(null); if (item.items) openSub(i, e.currentTarget, item.items); else setOpen(null) }}
            onClick={(e) => {
              if (item.items) return openSub(i, e.currentTarget, item.items, true)
              if (item.confirm && confirming !== i) return setConfirming(i)
              done()
              item.onSelect?.()
            }}
            className={`flex h-9 w-full items-center gap-3 rounded-lg px-3 text-left -outline-offset-2 hover:bg-line focus-visible:bg-line disabled:opacity-40 disabled:hover:bg-transparent ${item.danger ? 'text-red-400 [[data-theme=light]_&]:text-red-700' : ''}`}
          >
            <span className="flex size-4 flex-none items-center justify-center">{item.icon}</span>
            <span className="flex-1 truncate">{confirming === i ? item.confirm : item.label}</span>
            {item.items && <ChevronRight size={14} className="text-muted" />}
          </button>
        ))}
      </div>
      {open && (
        <div data-sub={open.index}>
          <Menu sub at={open.at} label="Submenu" onDone={done} onClose={() => {
            setOpen(null)
            box.current?.querySelectorAll<HTMLElement>(':scope > [role=menuitem]')[open.index]?.focus()
          }} />
        </div>
      )}
    </>
  )
}
