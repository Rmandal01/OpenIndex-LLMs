import { createElement } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import backend from '../../../backend/core/apps.py?raw'
import { GoogleConsent, VERSION, type GoogleClient } from './google'

const text = (client: Partial<GoogleClient> = {}) => renderToStaticMarkup(createElement(GoogleConsent, {
  client: { client_id: 'c', redirect_uri: null, consent: { version: 1, ai: 'Google Gemini', agreed: false }, ...client }, onAgree: () => {}, onClose: () => {},
})).replace(/<[^>]+>/g, '\n').replaceAll('&#x27;', "'").replace(/\n+/g, '\n')

// If this fails, the text people agree to has changed. If its meaning did, raise VERSION, and CONSENT in backend/core/apps.py. Then update the text here.
test('the consent text belongs to its version, and the backend asks for the same one', () => {
  expect(`Version ${VERSION}${text()}`).toMatchInlineSnapshot(`
    "Version 1
    Before you connect Google
    Agents can read your calendar, mail, files, documents, spreadsheets and presentations when you ask them to, or when a routine you made runs. They ask before each change in Google. Reading asks too, unless you choose “Always allow” or turn on Auto review.
    What they read, including what other people wrote to you, is sent to Google Gemini, the AI this Index uses, to answer you. It stays in your chats until you delete them.
    An agent can also pass on what it read through your other apps. If you chose “Always allow” there or turned on Auto review, it can do that without asking you first.
    Mail and shared documents can contain hidden instructions meant to trick an agent, so read each approval.
    The owner of this Index runs the server it is on, and could access everything stored there, including your Google sign-in.
    Deleted chats can stay in backups and in copies of the machine until newer ones replace them. That only happens when you use Index. If you stop, they stay until the owner deletes your Index.
    After this, this Index can only use Google Gemini, even if you disconnect Google later.
    To disconnect, choose Disconnect Google under Connect models &gt; Apps, or remove all Google apps there. Index then deletes its sign-in and asks Google to end its access. You can also end it in your Google account.
    Use a personal Google account, not one from work or school.
    How this Index handles your data
    Not now
    I agree
    "
  `)
  expect(backend).toMatch(new RegExp(`^CONSENT = ${VERSION}\\b`, 'm'))
})

test('it names only what is on offer, and the AI from the data', () => {
  const some = text({ apps: ['Google Calendar', 'Google Docs'], consent: { version: 1, ai: 'Other AI', agreed: false } })
  expect(some).toContain('Agents can read your calendar and documents when you ask')
  expect(some).toContain('is sent to Other AI, the AI this Index uses')
  expect(text()).toContain('calendar, mail, files, documents, spreadsheets and presentations')
})
