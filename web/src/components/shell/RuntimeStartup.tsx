import { useCallback, useEffect, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { setDesktopEndpoint } from '../../lib/desktop'

interface RuntimeStatus {
  running: boolean
  error: string | null
}

/**
 * The window opened but the runtime behind it did not. A new install hits this
 * when the sidecar is missing or will not start, so the window says what went
 * wrong and offers to try again rather than showing an app with nothing behind
 * it. The shell knows the reason it recorded at startup; this asks for it.
 */
export function RuntimeStartup() {
  const [reason, setReason] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    void (async () => {
      try {
        const status = await invoke<RuntimeStatus>('bridge_status')
        if (live) setReason(status.error)
      } catch {
        /* a shell too old to answer; the retry below is still worth offering */
      }
    })()
    return () => {
      live = false
    }
  }, [])

  const retry = useCallback(async () => {
    setBusy(true)
    setFailed(null)
    try {
      const [baseUrl, token] = await invoke<[string, string]>('restart_bridge')
      setDesktopEndpoint({ baseUrl, token })
      window.location.reload()
    } catch (error) {
      setFailed(error instanceof Error ? error.message : String(error))
      setBusy(false)
    }
  }, [])

  return (
    <div className="runtime-startup">
      <div className="runtime-startup-card">
        <h1 className="runtime-startup-title">Aira could not start its local runtime.</h1>
        <p className="runtime-startup-text">
          The window opened, but the Python process that serves your chats did not. Nothing was lost: your chats are on
          disk.
        </p>
        {reason ? <p className="runtime-startup-reason mono">{reason}</p> : null}
        <button type="button" className="btn btn-primary" onClick={() => void retry()} disabled={busy}>
          {busy ? 'Starting' : 'Try again'}
        </button>
        {failed ? <p className="field-error">That did not work: {failed}</p> : null}
      </div>
    </div>
  )
}
