import { Check, ChevronDown, Cloud, Monitor } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, type Model, type ModelChoice, type Provider } from './api'

export type ModelLists = Record<string, { models: Model[]; error?: string }>

export function useModels(providers: Provider[]): ModelLists {
  const [lists, setLists] = useState<ModelLists>({})
  useEffect(() => {
    for (const p of providers) {
      api.get<Model[]>(`/providers/${p.id}/models`).then(
        (models) => setLists((l) => ({ ...l, [p.id]: { models } })),
        (e: Error) => setLists((l) => ({ ...l, [p.id]: { models: [], error: e.message } })),
      )
    }
  }, [providers])
  return lists
}

export function ModelPicker({ providers, models, value, onChange, onConnect }: {
  providers: Provider[]; models: ModelLists; value: ModelChoice | null; onChange: (m: ModelChoice) => void; onConnect: () => void
}) {
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const box = useRef<HTMLDivElement>(null)
  const provider = providers.find((p) => p.id === value?.provider_id)

  useEffect(() => {
    if (!open) return
    const close = (e: PointerEvent) => !box.current?.contains(e.target as Node) && setOpen(false)
    document.addEventListener('pointerdown', close)
    return () => document.removeEventListener('pointerdown', close)
  }, [open])

  if (!providers.length) return <button type="button" className="btn !h-9" onClick={onConnect}>Connect a provider</button>

  const q = query.trim().toLowerCase()
  const pick = (provider_id: string, m: Model) => {
    onChange({ provider_id, id: m.id, name: m.name })
    setOpen(false)
    setQuery('')
    box.current?.querySelector('button')?.focus()
  }
  /** Arrow keys walk the list; the search box is the first stop. */
  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') {
      e.stopPropagation()
      setOpen(false)
      box.current?.querySelector('button')?.focus()
    }
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return
    e.preventDefault()
    const stops = [...box.current!.querySelectorAll<HTMLElement>('[data-stop]')]
    const i = stops.indexOf(document.activeElement as HTMLElement)
    stops[Math.max(0, Math.min(stops.length - 1, i + (e.key === 'ArrowDown' ? 1 : -1)))]?.focus()
  }

  return (
    <div ref={box} className="relative min-w-0 max-sm:static" onKeyDown={open ? onKeyDown : undefined}>
      <button
        type="button" aria-expanded={open} onClick={() => setOpen(!open)}
        title={provider ? `${provider.name}: ${provider.local ? 'runs on this computer' : 'messages are sent to the cloud'}` : undefined}
        className="flex h-9 max-w-[min(16rem,100%)] items-center gap-2 rounded-full px-3 hover:bg-line"
      >
        {provider && (provider.local ? <Monitor size={14} className="flex-none text-muted" aria-label="Local" /> : <Cloud size={14} className="flex-none text-muted" aria-label="Cloud" />)}
        <span className="truncate">{provider ? value!.name : 'Choose a model'}</span>
        <ChevronDown size={14} className="flex-none text-muted" />
      </button>
      {open && (
        <div className="appear absolute bottom-11 right-0 z-20 flex max-h-96 w-80 max-sm:bottom-14 max-sm:max-w-full flex-col overflow-hidden rounded-2xl border border-line bg-raised shadow-xl">
          <input
            autoFocus data-stop value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search models" aria-label="Search models"
            className="border-b border-line bg-transparent px-4 py-3 placeholder:text-muted"
            onKeyDown={(e) => {
              if (e.key !== 'Enter') return
              e.preventDefault()
              const stops = box.current!.querySelectorAll<HTMLElement>('button[data-stop]')
              ;([...stops].find((b) => b.title) ?? stops[0])?.click() // a listed model, which has a title, before a typed ID
            }}
          />
          <div className="overflow-y-auto p-2">
            {providers.map((p) => {
              const list = models[p.id]
              const found = list?.models.filter((m) => `${m.name} ${m.id}`.toLowerCase().includes(q)) ?? []
              const exact = found.some((m) => m.id.toLowerCase() === q)
              return (
                <section key={p.id} className="mb-2 last:mb-0">
                  <h3 className="flex items-center gap-2 px-2 py-1 text-xs text-muted">
                    {p.local ? <Monitor size={12} /> : <Cloud size={12} />}
                    {p.name}
                    {!list && ' (loading)'}
                  </h3>
                  {list?.error && <p className="break-words px-2 py-1 text-muted">{list.error}</p>}
                  {found.map((m) => (
                    <button key={m.id} type="button" data-stop title={m.id} onClick={() => pick(p.id, m)}
                      className="flex w-full items-center justify-between gap-2 rounded-lg px-2 py-1.5 text-left -outline-offset-2 hover:bg-line focus-visible:bg-line">
                      <span className="truncate">{m.name}</span>
                      {value?.id === m.id && value.provider_id === p.id && <Check size={14} className="flex-none" />}
                    </button>
                  ))}
                  {q && !exact && list && (
                    <button type="button" data-stop onClick={() => pick(p.id, { id: query.trim(), name: query.trim() })}
                      className="w-full truncate rounded-lg px-2 py-1.5 text-left text-muted -outline-offset-2 hover:bg-line focus-visible:bg-line">
                      Use model ID “{query.trim()}”
                    </button>
                  )}
                </section>
              )
            })}
          </div>
        </div>
      )}
    </div>
  )
}
