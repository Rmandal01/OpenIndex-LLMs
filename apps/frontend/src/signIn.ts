const BROWSER = 'app-sign-in' // in localStorage; the gateway's callback page reads and deletes it
const CARD = 'app-sign-in-card' // the card in a chat that the value above was made for, if any

/** Makes the value that the page the user returns to sends back, to show it's the same browser. A new one replaces the last. */
export function newBrowser(card = ''): string {
  const browser = crypto.randomUUID()
  localStorage.setItem(BROWSER, browser)
  localStorage.setItem(CARD, card)
  return browser
}

/** Whether a card's sign-in can be finished in this browser. */
export const startedHere = (card: string) => localStorage.getItem(CARD) === card

/** An app's server chooses its sign-in address, and a javascript: link would run in this page. */
export const isSafe = (url: string) => URL.canParse(url) && new URL(url).protocol === 'https:'

/** Opens a tab for an app's sign-in page. Call it during the click, because browsers block a tab that opens later.
 *  It stays empty until Index has the address. The browser may still block it, so always show a link too. */
export function openTab(name: string) {
  let tab = window.open('', '_blank')
  if (tab) {
    tab.document.title = 'Index'
    tab.document.body.textContent = `Opening the sign-in page of ${name}…`
    tab.opener = null
  }
  return {
    go(url: string) {
      if (tab && !tab.closed) tab.location.replace(url)
      tab = null // it's the app's page now
    },
    /** Closes the tab if it's still empty. */
    close() {
      tab?.close()
      tab = null
    },
  }
}
