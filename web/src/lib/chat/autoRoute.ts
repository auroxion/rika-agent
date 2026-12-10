/**
 * Offline stand-in for the bridge's routing.
 *
 * The bridge decides whether a message runs agentically (see `_route_request` in
 * the backend), and that decision is the real one. The local demo store has no
 * bridge to ask, so it repeats the same rule here to stay honest about what a
 * given message would do. Keep the two in step when either changes.
 */
const AGENTIC = new RegExp(
  '\\b(run|execute|install|uninstall|build|compile|delete|remove|download|upload|fetch|browse|scrape|' +
    'search the web|git|commit|push|pull|patch|refactor|tests?|debug|fix|deploy|script|terminal|shell|' +
    'command|curl|bash|python|node|npm|pip|docker|podman|csv|file|files|folder|directory|repo|repository|' +
    'api|log|logs|config)\\b',
  'i',
)

export function looksAgentic(text: string): boolean {
  const trimmed = text.trim()
  if (!trimmed) return false
  if (trimmed.includes('```')) return true
  return AGENTIC.test(trimmed)
}
