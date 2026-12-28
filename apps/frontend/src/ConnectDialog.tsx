import { Cloud, Monitor, Search, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { AppsTab, isGoogle, needsSignIn } from './AppsTab'
import { api, hosted, type App, type Preset, type Provider, type Settings } from './api'
import { Tile } from './Tile'
import { ConfirmButton } from './ui'

const CUSTOM: Preset = {
  name: 'Custom', kind: 'openai', base_url: '',
  description: `Any OpenAI- or Anthropic-compatible server${hosted ? ' on the internet' : ', including Ollama or LM Studio on this computer'}`,
}

/** Where each provider hands out its API keys. */
const KEYS: Record<string, string> = {
  OpenAI: 'https://platform.openai.com/api-keys',
  Anthropic: 'https://platform.claude.com/settings/keys',
  xAI: 'https://console.x.ai',
  'Google Gemini': 'https://aistudio.google.com/apikey',
  DeepSeek: 'https://platform.deepseek.com/api_keys',
  Mistral: 'https://console.mistral.ai/api-keys',
  OpenRouter: 'https://openrouter.ai/settings/keys',
}

type Tab = 'models' | 'apps'

/** How much of the included AI is used today. The limit can be on more than requests, so `reached` decides. */
export function Usage({ usage }: { usage: Provider['usage'] }) {
  if (!usage) return 'Comes with this Index'
  const time = new Date(usage.resets_at).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
  return usage.reached ? `Today's limit is reached. It starts again at ${time}.` : `${usage.used} of ${usage.limit} requests used today. Starts again at ${time}.`
}

/** Where model providers and apps are connected. Keys and tokens go to the system's credential store, or an encrypted file when hosted. */
export function ConnectDialog({ guest, limited, tab, onTab, providers, apps, onChanged, onAppsChanged, onClose }: {
  guest: boolean; limited: boolean; tab: Tab; onTab: (tab: Tab) => void; providers: Provider[]; apps: App[]
  onChanged: () => Promise<void>; onAppsChanged: () => Promise<void>; onClose: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [presets, setPresets] = useState<Preset[]>([])
  const [query, setQuery] = useState('')
  const [signedOut, setSignedOut] = useState(false) // of Google
  const [form, setForm] = useState<(Preset & { key: string; custom: boolean }) | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
    dialog.current?.querySelector<HTMLElement>('[aria-selected=true]')?.focus() // not the first tab, which may not be the open one
  }, [])
  useEffect(() => { void onAppsChanged() }, [onAppsChanged]) // tools and permissions change while agents work
  const [locked, setLocked] = useState<boolean | null>(hosted ? null : false) // null until it's known
  useEffect(() => {
    if (!hosted) return
    void onChanged().catch(() => {}) // how much of the included AI is used
    api.get<Settings>('/settings').then((s) => setLocked(!!s.providers_locked), () => setLocked(false))
  }, [])
  useEffect(() => { api.get<Preset[]>('/presets').then(setPresets, (e: Error) => setError(e.message)) }, [])

  const q = query.trim().toLowerCase()
  const matches = (p: { name: string; description?: string }) => `${p.name} ${p.description ?? ''}`.toLowerCase().includes(q)
  const connected = (p: Preset) => providers.some((x) => x.base_url === p.base_url)
  const available = [...presets, CUSTOM].filter(matches)

  const submit = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.post('/providers', { name: form!.name, kind: form!.kind, base_url: form!.base_url, key: form!.key })
      await onChanged()
      setForm(null)
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const start = (p: Preset) => {
    setError(null)
    setForm({ ...p, name: p === CUSTOM ? '' : p.name, key: '', custom: p === CUSTOM })
  }

  return (
    <dialog ref={dialog} aria-labelledby="connect-title" onClose={onClose} onClick={(e) => e.target === e.currentTarget && onClose()}
      className="m-auto flex max-h-[85vh] w-full max-w-3xl flex-col overflow-hidden rounded-3xl border border-line bg-raised text-fg shadow-2xl">
      <div className="flex items-center gap-3 px-8 pb-4 pt-7">
        <h2 id="connect-title" className="sr-only">Connect</h2>
        <div role="tablist" aria-label="Connect" className="mr-auto flex gap-1">
          {(guest ? ['models'] as const : ['models', 'apps'] as const).map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} onClick={() => { onTab(t); setQuery('') }}
              className={`rounded-full px-4 py-1.5 text-lg font-semibold capitalize ${tab === t ? 'bg-line' : 'text-muted hover:text-fg'}`}>
              {t}
            </button>
          ))}
        </div>
        <span className="text-muted">{tab === 'models' ? providers.length : apps.filter((a) => !(signedOut && isGoogle(a)) && !needsSignIn(a)).length} connected</span>
        <button className="icon-btn" aria-label="Close" onClick={onClose}><X size={16} /></button>
      </div>
      <div className="px-8 pb-4">
        <label className="flex h-10 items-center gap-2 rounded-full border border-edge px-4 pointer-coarse:h-11 focus-within:border-muted">
          <Search size={16} className="text-muted" />
          <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder={tab === 'models' ? 'Search providers' : 'Search apps'} aria-label="Search"
            className="flex-1 bg-transparent placeholder:text-muted" />
        </label>
      </div>

      {tab === 'apps' ? <AppsTab apps={apps} query={q} limited={limited} onChanged={onAppsChanged} onSignedOut={setSignedOut} /> : (
      <div className="overflow-y-auto px-8 pb-8">
        {providers.filter(matches).length > 0 && (
          <section className="mb-6">
            <h3 className="mb-2 font-semibold">Connected</h3>
            <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
              {providers.filter(matches).map((p) => (
                <div key={p.id} className="flex items-center gap-3 py-2.5">
                  <Tile name={p.name} url={p.base_url} />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">{p.name}{p.local ? <Monitor size={12} className="text-muted" aria-label="Local" /> : <Cloud size={12} className="text-muted" aria-label="Cloud" />}</span>
                    <span className={`block text-xs text-muted ${p.managed ? '' : 'truncate'}`}>{p.managed ? <Usage usage={p.usage} /> : p.base_url}</span>
                  </span>
                  {p.managed ? <span className="text-xs text-muted">Included</span> : <ConfirmButton label={`Remove ${p.name}`} confirm="Remove?" className="btn -mr-3 !h-8 !border-transparent !px-3 text-xs text-muted hover:text-fg"
                    onConfirm={() => api.delete(`/providers/${p.id}`).then(onChanged)}>Remove</ConfirmButton>}
                </div>
              ))}
            </div>
          </section>
        )}

        <section>
          <h3 className="mb-2 font-semibold">Providers</h3>
          {locked && <p className="text-muted">{guest ? 'Guests can only use the AI that comes with this Index.' : 'This Index has Google apps, or had them, so it can only use the AI that comes with it. For a provider of your own, ask its owner for an Index without Google apps.'}</p>}
          {locked === false && available.length === 0 && <p className="py-4 text-muted">No provider matches “{query}”.</p>}
          <div className="grid grid-cols-1 gap-x-8 sm:grid-cols-2">
            {locked === false && available.map((p) => {
              const editing = form && (form.custom ? p === CUSTOM : p.base_url === form.base_url && p !== CUSTOM)
              return (
                <div key={p.name} className={editing ? 'py-2.5 sm:col-span-2' : 'py-2.5'}>
                  <div className="flex items-center gap-3">
                    <Tile name={p.name} url={p.base_url} />
                    <span className="min-w-0 flex-1">
                      <span className="block">{p.name}</span>
                      <span className={`block text-xs text-muted ${editing ? '' : 'truncate'}`}>{p.description}</span>
                    </span>
                    {p !== CUSTOM && connected(p) && !editing
                      ? <span className="text-xs text-muted">Connected</span>
                      : !editing && <button className="btn !h-8 !px-3 text-xs" onClick={() => start(p)}>Connect</button>}
                  </div>
                  {editing && (
                    <form className="mt-3 flex flex-col gap-2 sm:pl-[52px]" onSubmit={(e) => { e.preventDefault(); void submit() }}>
                      {form.custom && (
                        <div className="grid gap-2 sm:grid-cols-3">
                          <input autoFocus required maxLength={80} className="field" placeholder="Name" aria-label="Name" value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
                          <input required type="url" className="field" placeholder="https://api.example.com/v1" aria-label="Base URL" value={form.base_url} onChange={(e) => setForm({ ...form, base_url: e.target.value })} />
                          <select className="field" aria-label="API format" value={form.kind} onChange={(e) => setForm({ ...form, kind: e.target.value as Provider['kind'] })}>
                            <option className="bg-raised" value="openai">OpenAI format</option>
                            <option className="bg-raised" value="anthropic">Anthropic format</option>
                          </select>
                        </div>
                      )}
                      <div className="flex flex-wrap justify-end gap-2 sm:flex-nowrap">
                        <input autoFocus={!form.custom} required={!form.custom} type="password" autoComplete="off" className="field" aria-label="API key"
                          placeholder={form.custom ? 'API key (optional for local servers)' : `${form.name} API key`} value={form.key} onChange={(e) => setForm({ ...form, key: e.target.value })} />
                        <button type="button" className="btn" onClick={() => { setForm(null); setError(null) }}>Cancel</button>
                        <button className="btn btn-primary" disabled={busy}>{busy ? 'Checking' : 'Connect'}</button>
                      </div>
                      {!form.custom && KEYS[form.name] && (
                        <p className="text-xs text-muted">
                          <a className="text-fg underline" href={KEYS[form.name]} target="_blank" rel="noopener noreferrer">Get an API key from {form.name}</a>. Using it may cost money.
                        </p>
                      )}
                      {error && <p role="alert">{error}</p>}
                    </form>
                  )}
                </div>
              )
            })}
          </div>
        </section>
        {error && !form && <p role="alert">{error}</p>}
      </div>
      )}
    </dialog>
  )
}
