import { useEffect, useRef } from 'react'
import { api } from './api'

/** Google doesn't let Index register itself, so the user makes a client once, for all of Google's apps. The secret is never sent back. */
export interface GoogleClient {
  client_id: string; redirect_uri: string | null // no address: Index is on the user's own computer
  managed?: boolean // the owner of this Index has set it up
  apps?: string[] // the apps on offer, if not all
  consent?: { version: number; ai: string | null; agreed: boolean } // only if this Index's user has to agree first
  google?: { signed_in: boolean; missing: string[] } // missing: apps that Google didn't give every permission for
}

const READS: Record<string, string> = {
  'Google Calendar': 'calendar', Gmail: 'mail', 'Google Drive': 'files', 'Google Docs': 'documents', 'Google Sheets': 'spreadsheets', 'Google Slides': 'presentations',
}
export const GOOGLE_APPS = Object.keys(READS)
export const list = (words: string[]) => new Intl.ListFormat('en-GB').format(words)
export const mustAgree = (client: GoogleClient | null) => !!client?.consent && !client.consent.agreed
/** The version of the text below. Whoever changes its meaning must raise this and CONSENT in backend/core/apps.py; everyone is then asked again. */
export const VERSION = 1
/** Sends what the user has read, not what the server has now: if they differ, the server refuses. */
export const agree = (client: GoogleClient) =>
  api.post<GoogleClient>('/google-consent', { version: VERSION, apps: client.apps, ai: client.consent!.ai })

/** What the user of a shared Index accepts before Google gets connected. */
export function GoogleConsent({ client, onAgree, onClose }: { client: GoogleClient; onAgree: () => void; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => dialog.current?.showModal(), [])
  const { ai } = client.consent!
  return (
    <dialog ref={dialog} aria-labelledby="consent-title" onClose={(e) => { e.stopPropagation(); onClose() }}
      className="m-auto max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-3xl border border-line bg-raised p-7 text-sm text-fg shadow-2xl">
      <h2 id="consent-title" tabIndex={-1} autoFocus className="mb-3 text-lg font-semibold outline-none">Before you connect Google</h2>
      <ul className="mb-3 flex list-disc flex-col gap-2 pl-5">
        <li>Agents can read your {list((client.apps ?? GOOGLE_APPS).map((name) => READS[name] ?? name))} when you ask them to, or when a routine you made runs. They ask before each change in Google. Reading asks too, unless you choose “Always allow” or turn on Auto review.</li>
        <li>What they read, including what other people wrote to you, is sent to {ai && `${ai}, `}the AI this Index uses, to answer you. It stays in your chats until you delete them.</li>
        <li>An agent can also pass on what it read through your other apps. If you chose “Always allow” there or turned on Auto review, it can do that without asking you first.</li>
        <li>Mail and shared documents can contain hidden instructions meant to trick an agent, so read each approval.</li>
        <li>The owner of this Index runs the server it is on, and could access everything stored there, including your Google sign-in.</li>
        <li>Deleted chats can stay in backups and in copies of the machine until newer ones replace them. That only happens when you use Index. If you stop, they stay until the owner deletes your Index.</li>
        <li>After this, this Index can only use {ai ?? 'the AI that comes with it'}, even if you disconnect Google later.</li>
        <li>To disconnect, choose Disconnect Google under Connect models &gt; Apps, or remove all Google apps there. Index then deletes its sign-in and asks Google to end its access. You can also end it in your Google account.</li>
      </ul>
      <p className="mb-3">Use a personal Google account, not one from work or school.</p>
      <p className="mb-5"><a className="underline" href="/privacy" target="_blank" rel="noopener noreferrer">How this Index handles your data</a></p>
      <div className="flex justify-end gap-2">
        <button type="button" className="btn" onClick={onClose}>Not now</button>
        <button type="button" className="btn btn-primary" onClick={onAgree}>I agree</button>
      </div>
    </dialog>
  )
}
