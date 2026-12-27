import { memo, useRef, type ComponentProps, type ReactNode } from 'react'
import ReactMarkdown, { type ExtraProps } from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import rehypeKatex from 'rehype-katex'
import remarkGfm from 'remark-gfm'
import remarkMath from 'remark-math'
import { normalizeMath, reveal } from './format'
import { Link } from './Link'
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

type Node = NonNullable<ExtraProps['node']>['children'][number]
const textOf = (nodes: Node[]): string => nodes.map((n) => (n.type === 'text' ? n.value : 'children' in n ? textOf(n.children) : '')).join('')

const components = {
  pre: Pre,
  a: ({ href = '', children, node }: ComponentProps<'a'> & ExtraProps) => <Link href={href} text={textOf(node?.children ?? [])}>{children}</Link>,
  // Loading a remote image would tell its server what you are reading, so images are shown as links.
  img: ({ src, alt }: ComponentProps<'img'>) => <Link href={String(src)} text={alt ?? ''}>{alt || 'Image'}</Link>,
}

type Parent = { children: Node[]; tagName?: string; properties?: { className?: unknown } }
/** Puts each word into an element of its own, which fades in when it is new. Not in code and formulas. */
const words = () => function walk(parent: Parent) {
  parent.children = parent.children.flatMap((n): Node[] => {
    if (n.type === 'text') return n.value.split(/(\s+)/).filter(Boolean).map((value) => {
      const text = { type: 'text' as const, value }
      return value.trim() ? { type: 'element', tagName: 'span', properties: { className: ['appear'] }, children: [text] } : text
    })
    if (n.type === 'element' && n.tagName !== 'code' && !String(n.properties.className).includes('katex')) walk(n)
    return [n]
  })
}
/** Some 2,000 elements in each other, from quotes or a formula, crash the browser's tab. */
const shallow = () => (tree: Parent) => {
  const check = (parent: Parent, depth: number) => {
    if (depth > 500) throw new Error('Nested too deep')
    for (const n of parent.children) if ('children' in n) check(n, depth + 1)
  }
  check(tree, 0)
}
const PLUGINS = [rehypeKatex, shallow, rehypeHighlight]
const MOST = 6000 // characters whose words fade in; more would make each step slow

/** `coming`: the text is being written while the user watches. */
export const Markdown = memo(function Markdown({ text, coming = false }: { text: string; coming?: boolean }) {
  let shown: ReactNode
  try { // Called, not rendered, to catch what it throws, also by itself at thousands of nested quotes: the page would go blank.
    shown = ReactMarkdown({
      remarkPlugins: [remarkGfm, [remarkMath, { singleDollarTextMath: false }]],
      rehypePlugins: coming && text.length < MOST ? [...PLUGINS, words] : PLUGINS,
      components,
      children: normalizeMath(text),
    })
  } catch {
    shown = <p className="whitespace-pre-wrap [overflow-wrap:anywhere]">{reveal(text)}</p>
  }
  return <div className="prose">{shown}</div>
})
