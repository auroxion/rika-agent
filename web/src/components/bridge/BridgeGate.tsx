import { useCallback, useEffect, useState, type FormEvent, type ReactNode } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Icon } from '../common/Icon'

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
  const [busy, setBusy] = useState(false)

  const check = useCallback(async () => {
    if (!config) return
    setState('checking')
    setError(undefined)
    try {
      const status = await bridgeFetch<SecurityStatus>(config, '/api/security/status')
      setState(status.locked ? 'locked' : 'ready')
    } catch (failure) {
      setState('unreachable')
      setError(failure instanceof ApiError ? failure.message : 'The bridge did not answer.')
    }
  }, [config])

  useEffect(() => {
    void check()
  }, [check])

  if (!config) return <>{children}</>
  if (state === 'ready') return <>{children}</>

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
      setError(failure instanceof ApiError ? failure.message : 'Aira could not unlock the local data.')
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
          {state === 'checking' ? 'Connecting to Aira' : state === 'locked' ? 'Unlock Aira' : 'Bridge not reachable'}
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
            <p className="bridge-gate-text">
              Nothing answered at {config.baseUrl}. Start the Aira bridge, then try again.
            </p>
            {error && <p className="field-error">{error}</p>}
            <button type="button" className="btn" onClick={() => void check()}>
              Try again
            </button>
          </div>
        )}
      </div>
    </div>
  )
}
