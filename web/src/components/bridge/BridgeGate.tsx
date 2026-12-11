import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { invoke } from '@tauri-apps/api/core'
import { ApiError } from '../../lib/api'
import type { ApiErrorCode } from '../../lib/api/client'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { isDesktopShell, setDesktopEndpoint } from '../../lib/desktop'
import { Icon } from '../common/Icon'

interface ShellRuntime {
  running: boolean
  error: string | null
}

type GateState = 'checking' | 'ready' | 'locked' | 'unreachable'

interface SecurityStatus {
  encrypted: boolean
  locked: boolean
}

/**
 * The bridge can refuse every call while its encrypted store is sealed, and it
 * answers 423 for that. Nothing in the web app could unlock it, so a real
 * conversation died at the first request. This gate asks before the app mounts.
 */
export function BridgeGate({ children }: { children: ReactNode }) {
  // Read once per mount. bridgeConfig() builds a fresh object and consumes the
  // dev query parameters, so calling it during render gave `check` a new identity
  // every time: the effect re-ran, flipped the gate back to "checking" and tore
  // down the unlock form mid-keystroke.
  const [config] = useState(() => bridgeConfig())
  const [state, setState] = useState<GateState>(config ? 'checking' : 'ready')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | undefined>()
  // The kind of failure the page hit, so the heading can name it instead of
  // calling a refusal a dead socket.
  const [errorCode, setErrorCode] = useState<ApiErrorCode | undefined>()
  const [busy, setBusy] = useState(false)
  // In the desktop shell there is no bridge to start by hand: the window starts
  // it, so a refusal here means the window's own start failed and its reason is
  // the only useful thing to show.
  const shell = isDesktopShell()
  const [shellReason, setShellReason] = useState<string | null>(null)
  const [shellFailed, setShellFailed] = useState<string | null>(null)

  const check = useCallback(async () => {
    if (!config) return
    setState('checking')
    setError(undefined)
    setErrorCode(undefined)
    try {
      const status = await bridgeFetch<SecurityStatus>(config, '/api/security/status')
      setState(status.locked ? 'locked' : 'ready')
    } catch (failure) {
      setState('unreachable')
      setError(failure instanceof ApiError ? failure.message : 'The bridge did not answer.')
      setErrorCode(failure instanceof ApiError ? failure.code : undefined)
      if (isDesktopShell()) {
        try {
          const status = await invoke<ShellRuntime>('bridge_status')
          setShellReason(status.error?.trim() ? status.error.trim() : null)
        } catch {
          setShellReason(null)
        }
      }
    }
  }, [config])

  useEffect(() => {
    void check()
  }, [check])

  if (!config) return <>{children}</>
  if (state === 'ready') return <>{children}</>

  const startRuntime = async () => {
    setBusy(true)
    setShellFailed(null)
    try {
      const [baseUrl, token] = await invoke<[string, string]>('restart_bridge')
      setDesktopEndpoint({ baseUrl, token })
      window.location.reload()
    } catch (failure) {
      setShellFailed(failure instanceof Error ? failure.message : String(failure))
      setBusy(false)
    }
  }

  const unlock = async (event: FormEvent) => {
    event.preventDefault()
    if (!password.trim()) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<SecurityStatus>(config, '/api/security/unlock', {
        method: 'POST',
        body: JSON.stringify({ password }),
      })
      setPassword('')
      setState('ready')
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'Aira could not open the local data.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="bridge-gate">
      <div className="bridge-gate-card">
        <span className="bridge-gate-mark" aria-hidden="true">
          <Icon name={state === 'locked' ? 'lock' : 'server'} size={18} />
        </span>
        <h1 className="bridge-gate-title">
          {state === 'checking'
            ? 'Connecting to Aira'
            : state === 'locked'
              ? 'Unlock Aira'
              : shell && shellReason
                ? 'Aira’s local runtime did not start.'
                : errorCode === 'auth'
                  ? 'The runtime refused this window.'
                  : 'Bridge not reachable'}
        </h1>
        {state === 'checking' && <p className="bridge-gate-text">Checking the local bridge at {config.baseUrl}.</p>}
        {state === 'locked' && (
          <form className="bridge-gate-form" onSubmit={unlock}>
            <p className="bridge-gate-text">This machine keeps its data encrypted. Enter the local password or PIN to continue.</p>
            <div className="field">
              <label htmlFor="bridge-unlock">Password or PIN</label>
              <input
                id="bridge-unlock"
                type="password"
                autoFocus
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </div>
            {error && <p className="field-error">{error}</p>}
            <button type="submit" className="btn btn-primary" disabled={busy || !password.trim()}>
              {busy ? 'Unlocking…' : 'Unlock'}
            </button>
          </form>
        )}
        {state === 'unreachable' && (
          <div className="bridge-gate-form">
            {shell ? (
              <>
                <p className="bridge-gate-text">
                  {shellReason
                    ? 'The window tried to start the process that serves your chats and it did not come up. Nothing is lost: your chats are on disk.'
                    : errorCode === 'auth'
                      ? 'Something is answering on the runtime’s address, but it will not serve this window until it is authenticated.'
                      : 'The process that serves your chats is not running, and the window cannot reach it.'}
                </p>
                {shellReason && (
                  <div className="bridge-gate-detail">
                    <span className="bridge-gate-label">The shell reported</span>
                    <pre className="bridge-gate-reason mono">{shellReason}</pre>
                  </div>
                )}
                {shellFailed && (
                  <div className="bridge-gate-detail">
                    <span className="bridge-gate-label">Starting it again failed with</span>
                    <pre className="bridge-gate-reason mono">{shellFailed}</pre>
                  </div>
                )}
                {/* Two different facts: the shell says whether the runtime started,
                    this says what came back when the page tried to use it. A 401 and
                    a dead socket look the same without it. */}
                {error && (
                  <div className="bridge-gate-detail">
                    <span className="bridge-gate-label">The page’s request to it failed with</span>
                    <pre className="bridge-gate-reason mono">{error}</pre>
                  </div>
                )}
                <div className="bridge-gate-actions">
                  <button type="button" className="btn btn-primary" onClick={() => void startRuntime()} disabled={busy}>
                    {busy ? 'Starting…' : 'Start the runtime'}
                  </button>
                  <button type="button" className="btn" onClick={() => void check()} disabled={busy}>
                    Try again
                  </button>
                </div>
              </>
            ) : (
              <>
                <p className="bridge-gate-text">
                  {errorCode === 'auth'
                    ? `The bridge at ${config.baseUrl} answered, but refused this page.`
                    : `Nothing answered at ${config.baseUrl}. Start the Aira bridge, then try again.`}
                </p>
                {error && <p className="field-error">{error}</p>}
                <button type="button" className="btn" onClick={() => void check()}>
                  Try again
                </button>
              </>
            )}
          </div>
        )}
      </div>
    </div>
  )
}
