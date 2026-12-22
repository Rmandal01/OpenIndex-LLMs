import { memo, useRef, type ComponentProps } from 'react'
import ReactMarkdown from 'react-markdown'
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

const components = {
  pre: Pre,
  a: ({ href, children }: ComponentProps<'a'>) => <a href={href} title={href} target="_blank" rel="noreferrer">{children}</a>,
  // Loading a remote image would tell its server what you are reading, so images are shown as links.
  img: ({ src, alt }: ComponentProps<'img'>) => <a href={String(src)} target="_blank" rel="noreferrer">{alt || 'Image'}</a>,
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
