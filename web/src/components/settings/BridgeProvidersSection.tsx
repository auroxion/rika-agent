import { useCallback, useEffect, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row } from './controls'
import { AddProviderDialog } from './AddProviderDialog'


interface CatalogEntry {
  kind: string
  display_name: string
  protocol: string
  default_base_url: string | null
}

interface ProfileModel {
  model_id: string
  capabilities: string[]
  context_window: number
}

interface Profile {
  provider_id: string
  display_name: string
  kind: string
  credential_reference: string
  models: ProfileModel[]
  priority: number
  enabled: boolean
  configuration: Record<string, unknown>
}

interface ProvidersBody {
  catalog: CatalogEntry[]
  profiles: Profile[]
}

interface RemoteModelsBody {
  provider_id: string
  models: string[]
  base_url: string
}

/**
 * Providers as the bridge actually stores them: the profile lives in the bridge
 * store and the key lives in the OS keyring, never in the page. This replaces the
 * local settings form whenever a bridge connection exists, because a key kept in
 * IndexedDB can never reach the process that calls the model.
 */
export function BridgeProvidersSection() {
  // Memoised: a fresh object every render would rebuild every callback below
  // and re-run its effect, which turned these panels into a request loop.
  const config = useMemo(() => bridgeConfig(), [])
  const [body, setBody] = useState<ProvidersBody | null>(null)
  const [error, setError] = useState<string | undefined>()
  const [busy, setBusy] = useState(false)
  const [adding, setAdding] = useState(false)
  // The chat's model switcher sends a provider whose key is missing here, with
  // ?add=provider, so the fix is the dialog rather than a hunt through settings.
  const [params, setParams] = useSearchParams()
  const [notice, setNotice] = useState<string | undefined>()

  const load = useCallback(async () => {
    if (!config) return
    setError(undefined)
    try {
      setBody(await bridgeFetch<ProvidersBody>(config, '/api/providers'))
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'Could not read providers from the bridge.')
    }
  }, [config])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (params.get('add') !== 'provider') return
    setAdding(true)
    const next = new URLSearchParams(params)
    next.delete('add')
    setParams(next, { replace: true })
  }, [params, setParams])

  const fetchModels = async (profile: Profile) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      const result = await bridgeFetch<RemoteModelsBody>(config, `/api/providers/${encodeURIComponent(profile.provider_id)}/remote-models`)
      setNotice(`${result.models.length} models reported by ${result.base_url}.`)
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The provider did not return a model list.')
    } finally {
      setBusy(false)
    }
  }

  const toggle = async (profile: Profile) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<{ profile: Profile }>(config, `/api/providers/${encodeURIComponent(profile.provider_id)}`, {
        method: 'PUT',
        body: JSON.stringify({
          provider_id: profile.provider_id,
          display_name: profile.display_name,
          kind: profile.kind,
          credential_reference: profile.credential_reference,
          models: profile.models,
          priority: profile.priority,
          enabled: !profile.enabled,
          configuration: profile.configuration,
        }),
      })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that change.')
    } finally {
      setBusy(false)
    }
  }

  const remove = async (profile: Profile) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, `/api/providers/${encodeURIComponent(profile.provider_id)}`, { method: 'DELETE' })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused to remove that provider.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="stack">
      {error && <Notice tone="warn">{error}</Notice>}
      {notice && <Notice>{notice}</Notice>}

      <Panel title="Configured in the bridge" intro="These are the profiles the bridge will actually call. Keys stay in the OS keyring.">
        {body === null ? (
          <p className="field-hint">Loading providers…</p>
        ) : body.profiles.length === 0 ? (
          <EmptyState title="No provider yet" body="Aira cannot answer until one provider profile is saved." />
        ) : (
          <div className="stack">
            {body.profiles.map((profile) => (
              <Group key={profile.provider_id}>
                <Row
                  title={profile.display_name}
                  hint={`${profile.kind} · ${profile.models.length} model${profile.models.length === 1 ? '' : 's'} · ${profile.credential_reference}`}
                >
                  <button type="button" className="btn btn-sm" onClick={() => void toggle(profile)} disabled={busy}>
                    {profile.enabled ? 'Disable' : 'Enable'}
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => void fetchModels(profile)} disabled={busy}>
                    Fetch models
                  </button>
                  <button type="button" className="btn btn-sm btn-danger" onClick={() => void remove(profile)} disabled={busy}>
                    Remove
                  </button>
                </Row>
              </Group>
            ))}
          </div>
        )}
        <button type="button" className="btn btn-primary provider-add" onClick={() => setAdding(true)} disabled={body === null}>
          Add provider
        </button>
      </Panel>

      {adding && (
        <AddProviderDialog
          catalog={body?.catalog ?? []}
          takenIds={(body?.profiles ?? []).map((profile) => profile.provider_id)}
          onClose={() => setAdding(false)}
          onAdded={async (name) => {
            setNotice(`${name} added.`)
            await load()
          }}
        />
      )}
    </div>
  )
}
