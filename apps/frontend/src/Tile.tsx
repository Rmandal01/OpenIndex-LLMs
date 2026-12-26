// Official marks from @lobehub/icons (MIT) and Simple Icons (CC0), keyed by the service's host.
const LOGOS: Record<string, string> = Object.fromEntries(
  Object.entries(import.meta.glob<string>('./logos/*.svg', { query: '?raw', import: 'default', eager: true }))
    .map(([path, svg]) => [path.slice(8, -4), svg]),
)
const HOSTS: Record<string, string> = {
  'api.openai.com': 'openai', 'api.anthropic.com': 'anthropic', 'api.x.ai': 'xai', 'generativelanguage.googleapis.com': 'gemini',
  'api.deepseek.com': 'deepseek', 'api.mistral.ai': 'mistral', 'openrouter.ai': 'openrouter',
  'mcp.notion.com': 'notion', 'mcp.linear.app': 'linear', 'mcp.atlassian.com': 'atlassian', 'mcp.sentry.dev': 'sentry',
  'mcp.vercel.com': 'vercel', 'api.githubcopilot.com': 'github', 'mcp.stripe.com': 'stripe',
  'calendarmcp.googleapis.com': 'googlecalendar', 'docsmcp.googleapis.com': 'googledocs', 'sheetsmcp.googleapis.com': 'googlesheets',
  'drivemcp.googleapis.com': 'googledrive', 'gmailmcp.googleapis.com': 'gmail', 'slidesmcp.googleapis.com': 'googleslides',
}
const logo = (url: string) => { try { return LOGOS[HOSTS[new URL(url).hostname]] } catch { return undefined } }

/** A service's logo, or its first letter when there is none. */
export function Tile({ name, url }: { name: string; url: string }) {
  const svg = logo(url)
  return svg
    ? <span className="flex size-10 flex-none items-center justify-center rounded-xl border border-line bg-bg [&>svg]:size-5" aria-hidden dangerouslySetInnerHTML={{ __html: svg }} />
    : <span className="flex size-10 flex-none items-center justify-center rounded-xl border border-line bg-bg font-semibold" aria-hidden>{name[0]}</span>
}
