import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * One panel's view of the bridge's own settings. A setting the runtime declares is
 * the only kind that changes anything, so the panels that used to write this tab's
 * storage read and write these keys instead.
 */
interface Snapshot {
  key: string
  value: unknown
  revision: number
  applies: string
}

export interface BridgeSettingsState {
  values: Record<string, unknown>
  status: 'loading' | 'ready' | 'error'
  error?: string
  save: (patch: Record<string, unknown>) => Promise<void>
  saving: boolean
}

export function useBridgeSettings(keys: string[]): BridgeSettingsState {
  const config = useMemo(() => bridgeConfig(), [])
  const [values, setValues] = useState<Record<string, unknown>>({})
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [error, setError] = useState<string | undefined>()
  const [saving, setSaving] = useState(false)
  const wanted = useRef(keys)
  wanted.current = keys
  const signature = keys.join(',')

  useEffect(() => {
    let live = true
    if (!config) {
      setStatus('error')
      setError('This page is not connected to a running Aira bridge.')
      return () => {
        live = false
      }
    }
    void (async () => {
      try {
        const body = await bridgeFetch<{ settings: Snapshot[] }>(config, '/api/settings')
        if (!live) return
        const next: Record<string, unknown> = {}
        for (const snapshot of body.settings ?? []) {
          if (wanted.current.includes(snapshot.key)) next[snapshot.key] = snapshot.value
        }
        setValues(next)
        setStatus('ready')
        setError(undefined)
      } catch (failure) {
        if (!live) return
        setStatus('error')
        setError(failure instanceof ApiError ? failure.message : 'The bridge settings could not be read.')
      }
    })()
    return () => {
      live = false
    }
  }, [config, signature])

  const save = useCallback(
    async (patch: Record<string, unknown>) => {
      if (!config) return
      setSaving(true)
      setError(undefined)
      try {
        const body = await bridgeFetch<{ settings: Snapshot[] }>(config, '/api/settings', {
          method: 'PUT',
          body: JSON.stringify({ values: patch }),
        })
        setValues((current) => {
          const next = { ...current }
          for (const snapshot of body.settings ?? []) next[snapshot.key] = snapshot.value
          return next
        })
      } catch (failure) {
        setError(failure instanceof ApiError ? failure.message : 'That setting could not be saved.')
      } finally {
        setSaving(false)
      }
    },
    [config],
  )

  return { values, status, error, save, saving }
}
