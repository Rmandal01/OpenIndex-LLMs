import { memo, useRef, type ComponentProps } from 'react'
import ReactMarkdown, { type ExtraProps } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import { normalizeMath } from './format'
import { CopyButton } from './ui'

function Pre({ children }: ComponentProps<'pre'>) {
  const ref = useRef<HTMLPreElement>(null)
  const props = (children as { props?: { className?: string } })?.props
  const language = /language-(\S+)/.exec(props?.className ?? '')?.[1]
  return (
    <div className="overflow-hidden rounded-xl border border-line">
      <div className="flex h-9 items-center justify-between border-b border-line pl-4 pr-1 text-xs text-muted">
        <span>{language}</span>
        <CopyCode of={ref} />
      </div>
      <pre ref={ref} tabIndex={0}>{children}</pre>
    </div>
  )
}

function CopyCode({ of }: { of: React.RefObject<HTMLPreElement | null> }) {
  // Read at click time: the text is still arriving while a reply streams.
  return <CopyButton label="Copy code" text={() => of.current?.textContent ?? ''} />
}

const OWN = ['docs.google.com', 'drive.google.com', 'mail.google.com', 'calendar.google.com'].map((host) => `https://${host}`)

/** Where a link leads, unless its text already says so or it's one of the user's usual places at Google. */
export function leadsTo(href: string, text: string): string | null {
  if (href.startsWith('#')) return null // a footnote
  let url
  try {
    url = new URL(href, globalThis.location?.href ?? 'http://127.0.0.1')
  } catch {
    return href
  }
  if (url.protocol === 'mailto:') return text && text === url.pathname ? null : url.pathname || url.href
  const bare = (address: string) => address.replace(/^https?:\/\//, '').replace(/\/$/, '')
  if (!url.username && !url.password && (OWN.includes(url.origin) || bare(text) === bare(url.href))) return null
  return url.host || url.href
}

type Node = NonNullable<ExtraProps['node']>['children'][number]
const textOf = (nodes: Node[]): string => nodes.map((n) => (n.type === 'text' ? n.value : 'children' in n ? textOf(n.children) : '')).join('')

/** The place stands outside the link and in a look of its own, so that no reply can write it. */
function Place({ of }: { of: string | null }) {
  return of && <span className="text-xs text-muted"> (<bdi dir="ltr">{of}</bdi>)</span>
}

const components = {
  pre: Pre,
  a: ({ href = '', children, node }: ComponentProps<'a'> & ExtraProps) => <><a href={href} title={href} target="_blank" rel="noreferrer">{children}</a><Place of={leadsTo(href, textOf(node?.children ?? []))} /></>,
  // Loading a remote image would tell its server what you are reading, so images are shown as links.
  img: ({ src, alt }: ComponentProps<'img'>) => <><a href={String(src)} target="_blank" rel="noreferrer">{alt || 'Image'}</a><Place of={leadsTo(String(src), alt ?? '')} /></>,
}

export const Markdown = memo(function Markdown({ text }: { text: string }) {
  return (
    <div className="prose">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, [remarkMath, { singleDollarTextMath: false }]]}
        rehypePlugins={[rehypeKatex, rehypeHighlight]}
        components={components}
      >
        {normalizeMath(text)}
      </ReactMarkdown>
    </div>
  )
})
