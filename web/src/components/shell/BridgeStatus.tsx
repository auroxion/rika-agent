import { useCallback, useEffect, useRef, useState } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { isDesktopShell, setDesktopEndpoint } from '../../lib/desktop'

interface RuntimeStatus {
  running: boolean
  error: string | null
}

/**
 * The runtime is a separate process, so the window can outlive it. When it is not
 * there the window says so and offers to start it again, rather than leaving
 * every request failing against a socket that is not there.
 *
 * Which sentence is true depends on what the shell can tell us. The shell keeps a
 * reason only when starting the runtime failed, so a reason means a failed start.
 * Without one the window has either watched it stop or never seen it run, and it
 * says exactly that instead of calling a start that never happened a crash.
 */
type DownKind = 'failed' | 'stopped' | 'unreachable'

export function BridgeStatus() {
  const [kind, setKind] = useState<DownKind | null>(null)
  const [reason, setReason] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)
  const sawRunning = useRef(false)

  const read = useCallback(async (): Promise<RuntimeStatus | null> => {
    try {
      return await invoke<RuntimeStatus>('bridge_status')
    } catch {
      return null
    }
  }, [])

  const mark = useCallback((status: RuntimeStatus | null) => {
    if (status?.running) {
      sawRunning.current = true
      setKind(null)
      setReason(null)
      return
    }
    const reported = status?.error?.trim() ? status.error.trim() : null
    setReason(reported)
    setKind(reported ? 'failed' : sawRunning.current ? 'stopped' : 'unreachable')
  }, [])

  useEffect(() => {
    if (!isDesktopShell()) return
    let stop: (() => void) | undefined
    let live = true
    void (async () => {
      try {
        const { listen } = await import('@tauri-apps/api/event')
        // The down event carries no reason, so ask the shell again for the one it
        // stored rather than showing a guess.
        const unlisten = await listen('aira:bridge-down', () => {
          void read().then(mark)
        })
        if (live) stop = unlisten
        else unlisten()
        mark(await read())
      } catch {
        /* not in the shell, or the shell is too old to answer: stay out of the way */
      }
    })()
    return () => {
      live = false
      stop?.()
    }
  }, [read, mark])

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

  if (!isDesktopShell() || (kind === null && !failed)) return null

  const heading =
    kind === 'failed'
      ? 'Aira’s local runtime did not start.'
      : kind === 'stopped'
        ? 'The local runtime stopped.'
        : 'The local runtime is not running.'
  const hint =
    kind === 'stopped'
      ? 'Your chats are still on disk. The window lost the process that serves them.'
      : kind === 'failed'
        ? 'Nothing is lost: your chats are on disk. Start it again, and if it keeps failing, the line below is what the shell reported.'
        : 'Your chats are on disk. The window cannot reach the process that serves them, and it has not seen one running in this session.'
  const detail = failed ?? reason

  return (
    <div className="bridge-down" role="status">
      <div className="bridge-down-body">
        <p className="bridge-down-text">
          <strong>{heading}</strong> {hint}
        </p>
        {detail && (
          <div className="bridge-down-detail">
            <span className="bridge-down-label">{failed ? 'Starting it again failed with' : 'The shell reported'}</span>
            <pre className="bridge-down-reason mono">{detail}</pre>
          </div>
        )}
      </div>
      <button type="button" className="bridge-down-btn" onClick={() => void restart()} disabled={busy}>
        {busy ? 'Starting' : 'Start the runtime'}
      </button>
    </div>
  )
}
