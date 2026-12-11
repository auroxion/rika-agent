/**
 * The desktop shell, from the web side.
 *
 * The window is the same web build as the browser tab, so everything that is
 * only true inside the shell (a native window, a sidecar runtime) is behind one
 * check rather than sprinkled through components.
 */

/** A file the shell read from a drop and handed to the page. */
export interface DroppedFile {
  name: string
  size: number
  mime: string
  text?: string
  base64?: string
}

/** A dropped file the shell would not take, and why. */
export interface RefusedFile {
  name: string
  reason: string
}

export interface BridgeEndpoint {
  baseUrl: string
  token: string
  /** Which run of the app this endpoint belongs to; see setDesktopEndpoint. */
  launch?: string
}

/** Must match the key the shell's injected script uses. */
const STORAGE_KEY = 'aira.bridge.endpoint'

type DesktopWindow = Window & { __AIRA_BRIDGE__?: BridgeEndpoint }

export function isDesktopShell(): boolean {
  return typeof window !== 'undefined' && '__TAURI_INTERNALS__' in window
}

/** What the shell last told us about the runtime, if anything. */
export function desktopEndpoint(): BridgeEndpoint | null {
  if (typeof window === 'undefined') return null
  const injected = (window as DesktopWindow).__AIRA_BRIDGE__
  return injected?.baseUrl ? injected : null
}

/**
 * Point the page at a runtime the shell started (the port and token move).
 *
 * The saved copy carries the current launch id, which is how the page tells an
 * endpoint it saved during this session from one left behind by the last run.
 * The shell's injected script prefers a saved endpoint with the same launch.
 */
export function setDesktopEndpoint(endpoint: BridgeEndpoint): void {
  if (typeof window === 'undefined') return
  const current = desktopEndpoint()
  const next: BridgeEndpoint = { ...endpoint, launch: endpoint.launch ?? current?.launch }
  ;(window as DesktopWindow).__AIRA_BRIDGE__ = next
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(next))
  } catch {
    /* storage disabled: the in-memory value still works for this page load */
  }
}
