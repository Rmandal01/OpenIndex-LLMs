import { ArrowUpRight } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { createPortal } from 'react-dom'
import { reveal } from './format'

/** The only addresses that Index knows, by their beginning. What is called a form or a site there can be anyone's page. */
const KNOWN: [string, string][] = [
  ['https://docs.google.com/document/', 'googledocs'], ['https://docs.google.com/spreadsheets/', 'googlesheets'], ['https://docs.google.com/presentation/', 'googleslides'],
  ['https://drive.google.com/file/', 'googledrive'], ['https://drive.google.com/drive/', 'googledrive'],
  ['https://mail.google.com/mail/', 'gmail'], ['https://calendar.google.com/calendar/', 'googlecalendar'],
]
// Google's marks in their own colours
const ICONS: Record<string, string> = Object.fromEntries(
  Object.entries(import.meta.glob<string>('./logos/colour/*.svg', { query: '?raw', import: 'default', eager: true })).map(([path, svg]) => [path.slice(15, -4), svg]),
)

function parse(href: string): URL | null {
  try {
    return new URL(href, globalThis.location?.href ?? 'http://127.0.0.1')
  } catch {
    return null
  }
}

/** Which of Google's apps an address opens. Only the address decides, never what the link says. */
function appOf(url: URL): string | undefined {
  const app = KNOWN.find(([start]) => url.href.startsWith(start))?.[1]
  return app === 'gmail' && url.search ? undefined : app // it could write a mail
}

/** Where a link leads, unless its text already says so or its icon does. */
export function leadsTo(href: string, text: string): string | null {
  const url = parse(href)
  if (!url) return href
  if (url.protocol === 'mailto:') return text && text === url.pathname ? null : url.pathname || url.href
  const bare = (address: string) => address.replace(/^https?:\/\//, '').replace(/\/$/, '')
  if (!url.username && !url.password && (appOf(url) || bare(text) === bare(url.href))) return null
  return url.host || url.href
}

const MAX_ADDRESS = 60

/** A link with its app's icon, or with the place it leads to. The place stands outside the link and in a look of its own, so that no reply can write it. */
export function Link({ href, text, children }: { href: string; text: string; children: ReactNode }) {
  const [at, setAt] = useState<DOMRect | null>(null)
  useEffect(() => { // it would stay behind
    if (!at) return
    const hide = () => setAt(null)
    window.addEventListener('scroll', hide, true)
    return () => window.removeEventListener('scroll', hide, true)
  }, [at])
  if (href.startsWith('#')) return <a href={href}>{children}</a> // a footnote

  const url = parse(href)
  const app = url && appOf(url)
  const place = leadsTo(href, text)
  const address = [...reveal(url?.protocol === 'mailto:' ? url.pathname : (url?.href ?? href).replace(/^https?:\/\//, '').replace(/\/$/, ''))]
  return (
    <>
      <a href={href} target="_blank" rel="noopener noreferrer" className={`link ${app ? 'relative ml-[0.15em] pl-[1.5em]' : ''}`}
        onMouseEnter={(e) => setAt(e.currentTarget.getClientRects()[0])} onMouseLeave={() => setAt(null)}
        onFocus={(e) => { if (e.currentTarget.matches(':focus-visible')) setAt(e.currentTarget.getClientRects()[0]) }} onBlur={() => setAt(null)}>
        {app && <span className="absolute left-0 top-[0.18em] size-[1em] [&>svg]:size-full" aria-hidden dangerouslySetInnerHTML={{ __html: ICONS[app] }} />}
        {children}
      </a>
      {place && <span className="text-[0.8em] text-muted [overflow-wrap:anywhere]"> (<bdi dir="ltr">{place}</bdi>)</span>}
      {at && createPortal(
        <span aria-hidden className="appear pointer-events-none fixed z-50 flex max-w-80 items-center gap-1 rounded-xl border border-line bg-raised px-3 py-2 text-xs text-muted shadow-lg [@media(hover:none)]:hidden"
          style={{ left: Math.max(8, Math.min(at.left, innerWidth - 328)), ...(at.top > 56 ? { bottom: innerHeight - at.top + 6 } : { top: at.bottom + 6 }) }}>
          <bdi dir="ltr" className="min-w-0 [overflow-wrap:anywhere]">{address.slice(0, MAX_ADDRESS).join('')}{address.length > MAX_ADDRESS && '…'}</bdi><ArrowUpRight size={12} className="flex-none" />
        </span>, document.body)}
    </>
  )
}
