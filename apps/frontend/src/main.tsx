import { createRoot } from 'react-dom/client'
import { api, type Agent, type Conversation, type Provider, type Settings } from './api'
import { App } from './App'
import './index.css'

const root = createRoot(document.getElementById('root')!)

Promise.all([
  api.get<Settings>('/settings'),
  api.get<Provider[]>('/providers'),
  api.get<Agent[]>('/agents'),
  api.get<Conversation[]>('/conversations'),
]).then(
  ([settings, providers, agents, conversations]) => {
    document.documentElement.dataset.theme = settings.theme ?? 'dark'
    root.render(<App initial={{ settings, providers, agents, conversations }} />)
  },
  (e: Error) => root.render(<p className="p-8">Index couldn't start. {e.message}</p>),
)
