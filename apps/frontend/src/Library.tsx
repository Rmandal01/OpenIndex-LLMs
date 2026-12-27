import { Link2 } from 'lucide-react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { api, type Agent } from './api'
import { reveal } from './format'
import { byAge, itemsIn, type Item, type Reply } from './made'
import { leadsTo, Link } from './Link'

const STEP = 10 // entries
const MAX_TITLE = 120

const when = (iso: string) => new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })

export function Row({ item, onShow }: { item: Item; onShow: (reply: Reply) => void }) {
  const title = [...reveal(item.title || item.url.replace(/^https?:\/\//, '')).replace(/\s+/g, ' ')]
  const cut = title.length > MAX_TITLE
  const text = cut ? '' : item.title // of a title that is cut, the end could be what says where the link leads
  const short = title.slice(0, MAX_TITLE).join('') + (cut ? '…' : '')
  return (
    <li className="mt-3 pointer-coarse:mt-6">
      <div className="relative text-[15px] [overflow-wrap:anywhere] pointer-coarse:[&_a]:inline-block pointer-coarse:[&_a]:py-3 pointer-coarse:[&_a>span]:top-[calc(0.75rem+0.18em)]">
        {/* Google's apps have an icon of their own in the link */}
        {leadsTo(item.url, '') === null
          ? <Link href={item.url} text={text}><bdi>{short}</bdi></Link>
          : <div className="pl-[1.65em]"><Link2 size={14} aria-hidden className="absolute left-[0.15em] top-[0.3em] text-muted pointer-coarse:top-[calc(0.75rem+0.3em)]" /><Link href={item.url} text={text}><bdi>{short}</bdi></Link></div>}
      </div>
      <p className="text-xs text-muted">
        {when(item.reply.created_at)} · <button className="link hover:text-fg pointer-coarse:min-h-11 pointer-coarse:px-2" aria-label={`Show in chat: ${short}`} onClick={() => onShow(item.reply)}>Show in chat</button>
      </p>
    </li>
  )
}

/** The documents and links in an agent's replies. Nothing is fetched for them, and they look like in the chat. */
export function Library({ agent, onShow }: { agent: Agent; onShow: (reply: Reply) => void }) {
  const [replies, setReplies] = useState<Reply[] | null>(null)
  const [more, setMore] = useState(false)
  const [shown, setShown] = useState(STEP)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const list = useRef<HTMLDivElement>(null)
  const items = useMemo(() => itemsIn(replies ?? []), [replies])

  const get = (before?: number) => api.get<{ replies: Reply[]; more: boolean }>(`/agents/${encodeURIComponent(agent.id)}/library${before === undefined ? '' : `?before=${before}`}`)
  // The preview changes with each new reply
  useEffect(() => {
    let here = true
    get().then((now) => {
      if (!here) return
      setReplies(now.replies)
      setMore(now.more)
      setError(null)
    }, (e: Error) => here && setError(e.message))
    return () => { here = false }
  }, [agent.id, agent.preview])

  const showMore = async () => {
    setLoading(true)
    setError(null)
    try {
      let all = replies!
      let older = more
      while (older && itemsIn(all).length < shown + STEP) {
        const next = await get(all.at(-1)!.seq)
        all = [...all, ...next.replies]
        older = next.more
      }
      setReplies(all)
      setMore(older)
      setShown(shown + STEP)
    } catch (e) {
      setError((e as Error).message)
    }
    setLoading(false)
  }
  const first = useRef(0) // the first new entry gets the focus, as the button may be gone
  useEffect(() => {
    if (first.current) list.current?.querySelectorAll<HTMLElement>('li a')[first.current]?.focus()
    first.current = 0
  }, [shown])

  const all = !more && items.length <= shown
  return (
    <div ref={list}>
      <h3 className="mt-6 font-semibold">Library</h3>
      {replies && !items.length && all && <p className="mt-2 text-muted">Documents and links from {agent.name}'s replies will be here.</p>}
      {byAge(items.slice(0, shown)).map(([age, group]) => (
        <section key={age} aria-label={age}>
          <h4 className="mt-3 text-xs text-muted">{age}</h4>
          <ul>{group.map((item) => <Row key={item.url} item={item} onShow={onShow} />)}</ul>
        </section>
      ))}
      {error && <p role="alert" className="mt-3 break-words">{error}</p>}
      {replies && !all && <button className="btn mt-3" disabled={loading} onClick={() => { first.current = shown; void showMore() }}>Show more</button>}
    </div>
  )
}
