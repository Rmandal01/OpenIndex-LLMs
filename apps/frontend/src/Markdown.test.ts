import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { Markdown } from './Markdown'

/** The places that stand after the links of a text. */
const places = (text: string) => [...renderToStaticMarkup(createElement(Markdown, { text })).matchAll(/<\/a><span class="text-\[0\.8em\] text-muted \[overflow-wrap:anywhere\]"> \(<bdi dir="ltr">([^<]*)<\/bdi>\)<\/span>/g)].map((m) => m[1])

test('a link says where it leads', () => {
  expect(places('[the report](https://example.com/a?mail=secret)')).toEqual(['example.com'])
  expect(places('[docs.google.com](https://evil.example/x)')).toEqual(['evil.example'])
  expect(places('![a cat](https://evil.example/cat.png)')).toEqual(['evil.example'])
  expect(places('[**bold** one][r]\n\n[r]: https://example.com:8443/')).toEqual(['example.com:8443'])
  expect(places('[here](//evil.example/x)')).toEqual(['evil.example'])
  expect(places('[write](mailto:ada@example.com?body=x)')).toEqual(['ada@example.com'])
  expect(places('[write](mailto:?to=x@evil.example)')).toEqual(['mailto:?to=x@evil.example'])
  expect(places('[here](/api/export)')).toEqual(['127.0.0.1'])
  expect(places('A note.[^1]\n\n[^1]: It.')).toEqual([])
})

test("only the user's usual places at Google go without", () => {
  const icons = (text: string) => renderToStaticMarkup(createElement(Markdown, { text })).match(/<svg/g)?.length ?? 0
  for (const at of ['docs.google.com/document/d/x', 'docs.google.com/spreadsheets/d/x', 'docs.google.com/presentation/d/x', 'drive.google.com/file/d/x', 'drive.google.com/drive/folders/x', 'mail.google.com/mail/u/0/#inbox/x', 'calendar.google.com/calendar/event?eid=x']) {
    expect(places(`[it](https://${at})`)).toEqual([])
    expect(icons(`[it](https://${at})`)).toBe(1)
  }
  // Anyone's page, a mail that is already written, and what only looks like one of them
  for (const at of ['docs.google.com/forms/d/x', 'docs.google.com/document', 'docs.google.com/document/../forms/d/x', 'docs.google.com//document/', 'drive.google.com/uc?id=x', 'drive.google.com/x', 'mail.google.com/mail/?view=cm&to=x', 'calendar.google.com/x']) {
    expect(places(`[Google Docs](https://${at})`)).toEqual([at.split('/')[0]])
    expect(icons(`[Google Docs](https://${at})`)).toBe(0)
  }
  expect(icons('[it](https://docs.google.com:8443/document/d/x) [it](https://a@docs.google.com/document/d/x) [it](http://docs.google.com/document/d/x)')).toBe(0)
  expect(places('[it](http://docs.google.com/x)')).toEqual(['docs.google.com'])
  expect(places('[it](https://docs.google.com.evil.example/x)')).toEqual(['docs.google.com.evil.example'])
  expect(places('[it](https://docs.google.com@evil.example/x)')).toEqual(['evil.example'])
  expect(places('[it](https://sites.google.com/x)')).toEqual(['sites.google.com'])
})

test('an address that is written out needs nothing more, unless it only looks like one', () => {
  expect(places('https://example.com/a?b=1 and <https://example.com> and www.example.com')).toEqual([])
  expect(places('[https://example.com/a](https://example.com/b)')).toEqual(['example.com'])
  expect(places('[https://docs.google.com@evil.example](https://docs.google.com@evil.example)')).toEqual(['evil.example'])
  expect(places('[https://аpple.com](https://аpple.com)')).toEqual(['xn--pple-43d.com'])
})

test("a formula can't make a link", () => {
  expect(renderToStaticMarkup(createElement(Markdown, { text: '$$\\href{https://evil.example}{x}$$' }))).not.toContain('<a ')
})

test("a text that can't be formatted is shown as it is, without links", () => {
  const html = (depth: number) => renderToStaticMarkup(createElement(Markdown, { text: `${'> '.repeat(depth)}hello\n[it](https://example.com/a)` }))
  expect(html(100).match(/<blockquote/g)).toHaveLength(100)
  for (const deep of [html(600), html(5000)]) { // too deep for a browser, and for the parser
    expect(deep).toContain('hello\n[it](https://example.com/a)</p>')
    expect(deep).not.toMatch(/<a |<blockquote/)
  }
  const formula = (depth: number) => renderToStaticMarkup(createElement(Markdown, { text: `$$${'\\sqrt{'.repeat(depth)}x${'}'.repeat(depth)}$$` }))
  expect(formula(10)).toContain('katex')
  expect(formula(300)).not.toContain('katex')
}, 30_000) // seconds on a busy computer

test('while a reply comes in, each word can fade in, and the text and its links stay the same', () => {
  const text = 'See **the big plan** in [my notes](https://example.com/a), `a b`.\n\n- one two\n\n$$x^2$$'
  const html = (coming: boolean) => renderToStaticMarkup(createElement(Markdown, { text, coming }))
  const bare = (s: string) => s.replace(/<span class="appear">([^<]*)<\/span>/g, '$1')
  expect(html(false)).not.toContain('appear')
  expect(html(true)).toContain('<span class="appear">plan</span>')
  expect(html(true)).toContain('<code>a b</code>')
  expect(bare(html(true))).toBe(html(false))
})
