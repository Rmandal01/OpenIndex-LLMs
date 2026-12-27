import { createRoot } from 'react-dom/client'
import { api, connection, RESTARTED, type Agent, type Conversation, type Provider, type Settings } from './api'
import { App } from './App'
import { takeTurns } from './notify'
import './index.css'

const root = createRoot(document.getElementById('root')!)
let restarted = false

connection.restarted = () => {
  if (restarted) return
  restarted = true
  root.render(<p className="p-8">{RESTARTED}</p>)
  // Opening Index again stores a new token, which works here too.
  window.addEventListener('storage', (e) => { if (e.key === 'token' && e.newValue) location.reload() })
}

const note = document.createElement('p')
note.setAttribute('role', 'status')
note.className = 'fixed inset-x-0 top-4 z-50 mx-auto w-fit rounded-full border border-line bg-raised px-4 py-2 text-sm empty:hidden'
document.body.append(note)
connection.waiting = (message) => { note.textContent = message }

const start = () => Promise.all([
  api.get<Settings>('/settings'),
  api.get<Provider[]>('/providers'),
  api.get<Agent[]>('/agents'),
  api.get<Conversation[]>('/conversations'),
]).then(
  ([settings, providers, agents, conversations]) => {
    document.documentElement.dataset.theme = settings.theme ?? 'dark'
    root.render(<App initial={{ settings, providers, agents, conversations }} />)
  },
  (e: Error) => {
    if (restarted) return
    root.render(<p className="p-8">Index couldn't start. {e.message}</p>)
    setTimeout(start, 2000)
  },
)
takeTurns()
void start()
