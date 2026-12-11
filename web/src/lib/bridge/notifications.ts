import { isDesktopShell } from '../desktop'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * A desktop notification when a run finishes while the window is in the
 * background. The runtime already declares whether it wants these
 * (`notifications.enabled` and one key per event), so this reads those rather
 * than inventing its own switch, and the body stays redacted: it says a reply
 * finished in a chat, never what the reply said.
 */

export type WorkEvent = 'completion' | 'failure'

const PREFERENCE: Record<WorkEvent, string> = {
  completion: 'notifications.on_completion',
  failure: 'notifications.on_failure',
}

let preferences: Record<string, unknown> | null = null
let loading: Promise<void> | null = null

async function loadPreferences(): Promise<Record<string, unknown>> {
  if (preferences) return preferences
  const config = bridgeConfig()
  if (!config) return {}
  loading ??= (async () => {
    try {
      const body = await bridgeFetch<{ settings: { key: string; value: unknown }[] }>(config, '/api/settings')
      const wanted = ['notifications.enabled', ...Object.values(PREFERENCE)]
      preferences = Object.fromEntries(
        (body.settings ?? []).filter((s) => wanted.includes(s.key)).map((s) => [s.key, s.value]),
      )
    } catch {
      preferences = {}
    } finally {
      loading = null
    }
  })()
  await loading
  return preferences ?? {}
}

function allowed(event: WorkEvent, values: Record<string, unknown>): boolean {
  // A setting the runtime does not declare is not a reason to stay silent.
  const on = (key: string) => (key in values ? Boolean(values[key]) : true)
  return on('notifications.enabled') && on(PREFERENCE[event])
}

const BODY: Record<WorkEvent, (title: string) => string> = {
  completion: (title) => `Aira finished a reply${title ? ` in ${title}` : ''}.`,
  failure: (title) => `A reply failed${title ? ` in ${title}` : ''}.`,
}

/**
 * The shell's own notification channel. A packaged window has no browser chrome
 * and no notification permission prompt behind it, so the OS notification comes
 * from the shell rather than from `new Notification`.
 *
 * Returns whether the shell handled it: true means the page must not fall back.
 */
async function notifyFromShell(body: string): Promise<boolean> {
  if (!isDesktopShell()) return false
  try {
    const plugin = await import('@tauri-apps/plugin-notification')
    let granted = await plugin.isPermissionGranted()
    if (!granted) granted = (await plugin.requestPermission()) === 'granted'
    // Asked and refused: stay quiet rather than reaching for an API this window does not have.
    if (!granted) return true
    plugin.sendNotification({ title: 'Aira', body })
    return true
  } catch {
    return false
  }
}

let finishedWhileHidden = 0

/**
 * The tray cannot see the page's state, so the page tells it. The icon stays the
 * placeholder, which leaves the tooltip as the surface that can carry this.
 */
async function tellTray(working: boolean, finished: number): Promise<void> {
  if (!isDesktopShell()) return
  try {
    const { invoke } = await import('@tauri-apps/api/core')
    await invoke('set_tray_status', { working, finished })
  } catch {
    // An older shell without the command is not a reason to fail a notification.
  }
}

export async function notifyWorkEvent(event: WorkEvent, title: string): Promise<void> {
  if (typeof window === 'undefined') return
  // Only when the window is in the background; a visible chat already shows the reply.
  if (document.visibilityState === 'visible' && document.hasFocus()) return
  const values = await loadPreferences()
  if (!allowed(event, values)) return
  const body = BODY[event](title)
  // Counted only while the window is hidden, which is the only time the count is
  // news; the shell clears it when the window is focused again.
  finishedWhileHidden += 1
  void tellTray(false, finishedWhileHidden)
  if (await notifyFromShell(body)) return
  if (typeof Notification === 'undefined') return
  let permission = Notification.permission
  if (permission === 'default') permission = await Notification.requestPermission()
  if (permission !== 'granted') return
  const notification = new Notification('Aira', { body, tag: `aira-${event}` })
  notification.onclick = () => {
    window.focus()
    notification.close()
  }
}
