import { useCallback, useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { isDesktopShell, setDesktopEndpoint } from '../../lib/desktop'

interface RuntimeStatus {
  running: boolean
  error: string | null
}

/**
 * The runtime is a separate process, so it can die while the window lives. When
 * it does the window says so and offers to start it again, rather than leaving
 * every request failing against a socket that is not there.
 */
export function BridgeStatus() {
  const [down, setDown] = useState(false)
  const [reason, setReason] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)

  useEffect(() => {
    if (!isDesktopShell()) return
    let stop: (() => void) | undefined
    let live = true
    void (async () => {
      try {
        const { listen } = await import('@tauri-apps/api/event')
        const unlisten = await listen('aira:bridge-down', () => setDown(true))
        if (live) stop = unlisten
        else unlisten()
        const status = await invoke<RuntimeStatus>('bridge_status')
        if (live && !status.running) {
          setDown(true)
          setReason(status.error)
        }
      } catch {
        /* not in the shell, or the shell is too old to answer: stay out of the way */
      }
    })()
    return () => {
      live = false
      stop?.()
    }
  }, [])

  const restart = useCallback(async () => {
    setBusy(true)
    setFailed(null)
    try {
      const [baseUrl, token] = await invoke<[string, string]>('restart_bridge')
      setDesktopEndpoint({ baseUrl, token })
      // Every cached request in the page points at the old port, so reload with
      // the new one instead of half-refreshing.
      window.location.reload()
    } catch (error) {
      setFailed(error instanceof Error ? error.message : String(error))
      setBusy(false)
    }
  }, [])

  if (!isDesktopShell() || (!down && !failed)) return null

  return (
    <div className="bridge-down" role="status">
      <p className="bridge-down-text">
        <strong>The local runtime stopped.</strong>{' '}
        {reason ?? 'Your chats are still on disk. The window just lost the process that serves them.'}
        {failed ? ` Restart failed: ${failed}` : ''}
      </p>
      <button type="button" className="bridge-down-btn" onClick={() => void restart()} disabled={busy}>
        {busy ? 'Restarting' : 'Restart runtime'}
      </button>
    </div>
  )
}
