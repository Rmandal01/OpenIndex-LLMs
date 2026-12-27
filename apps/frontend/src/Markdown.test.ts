import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { Markdown } from './Markdown'

/** The places that stand after the links of a text. */
const places = (text: string) => [...renderToStaticMarkup(createElement(Markdown, { text })).matchAll(/<\/a><span class="text-xs text-muted"> \(<bdi dir="ltr">([^<]*)<\/bdi>\)<\/span>/g)].map((m) => m[1])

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
  for (const host of ['docs', 'drive', 'mail', 'calendar']) expect(places(`[it](https://${host}.google.com/x)`)).toEqual([])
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
