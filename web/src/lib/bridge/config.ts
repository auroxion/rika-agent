export interface BridgeConfig {
  baseUrl: string
  token: string
}

type BridgeWindow = Window & { __AIRA_BRIDGE__?: { token?: string; baseUrl?: string } }

const STORAGE_KEY = 'relay.bridge.connection'
const DEFAULT_BASE_URL = 'http://127.0.0.1:8765'

function trimBase(url: string): string {
  return url.replace(/\/+$/, '')
}

/**
 * Dev convenience: `?bridge=http://127.0.0.1:8765&bridgeToken=...` connects this
 * tab to a running bridge and then strips the parameters from the address bar so
 * the token does not stay in history. The token lives in sessionStorage only.
 */
function fromQuery(): Partial<BridgeConfig> | null {
  if (typeof window === 'undefined') return null
  const params = new URLSearchParams(window.location.search)
  const baseUrl = params.get('bridge')
  const token = params.get('bridgeToken')
  if (!baseUrl && !token) return null
  const next: Partial<BridgeConfig> = {}
  if (baseUrl) next.baseUrl = trimBase(baseUrl)
  if (token) next.token = token
  try {
    window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    /* private mode: the query parameters still work for this page load */
  }
  params.delete('bridge')
  params.delete('bridgeToken')
  const query = params.toString()
  window.history.replaceState({}, '', `${window.location.pathname}${query ? `?${query}` : ''}${window.location.hash}`)
  return next
}

function fromSession(): Partial<BridgeConfig> | null {
  if (typeof window === 'undefined') return null
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY)
    return raw ? (JSON.parse(raw) as Partial<BridgeConfig>) : null
  } catch {
    return null
  }
}

/**
 * The bridge this page was given, or null when there is none and the demo
 * backend should run instead. Order: injected by the desktop shell, then the
 * build-time env, then a dev query parameter.
 */
export function bridgeConfig(): BridgeConfig | null {
  const injected = typeof window === 'undefined' ? undefined : (window as BridgeWindow).__AIRA_BRIDGE__
  const stored = fromQuery() ?? fromSession()
  const baseUrl = injected?.baseUrl || import.meta.env.VITE_AIRA_API_URL || stored?.baseUrl || DEFAULT_BASE_URL
  const token = injected?.token || import.meta.env.VITE_AIRA_BRIDGE_TOKEN || stored?.token || ''
  if (!token) return null
  return { baseUrl: trimBase(baseUrl), token }
}
