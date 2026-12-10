import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row, Select } from './controls'

const KEYRING_SERVICE = 'aira-desktop'
const DEFAULT_CONTEXT_WINDOW = 128_000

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

function modelLines(value: string): ProfileModel[] {
  return value
    .split('\n')
    .map((line) => line.trim())
    .filter(Boolean)
    .map((model_id) => ({ model_id, capabilities: ['chat'], context_window: DEFAULT_CONTEXT_WINDOW }))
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
  const [kind, setKind] = useState('openai')
  const [providerId, setProviderId] = useState('primary')
  const [displayName, setDisplayName] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [models, setModels] = useState('')
  const [remote, setRemote] = useState<string[]>([])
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

  const entry = useMemo(() => body?.catalog.find((item) => item.kind === kind), [body, kind])

  if (!config) return null

  const save = async (event: FormEvent) => {
    event.preventDefault()
    if (!config) return
    const parsed = modelLines(models)
    if (parsed.length === 0) {
      setError('Add at least one model id, one per line.')
      return
    }
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      const credentialReference = `keyring://${KEYRING_SERVICE}/${providerId}-api-key`
      if (apiKey.trim()) {
        await bridgeFetch<{ credential_reference: string }>(config, '/api/keyring/store', {
          method: 'PUT',
          body: JSON.stringify({ service: KEYRING_SERVICE, key_name: `${providerId}-api-key`, raw_key: apiKey.trim() }),
        })
      }
      const configuration: Record<string, unknown> = {}
      if (baseUrl.trim()) configuration.base_url = baseUrl.trim()
      await bridgeFetch<{ profile: Profile }>(config, `/api/providers/${encodeURIComponent(providerId)}`, {
        method: 'PUT',
        body: JSON.stringify({
          provider_id: providerId,
          display_name: displayName.trim() || entry?.display_name || providerId,
          kind,
          credential_reference: credentialReference,
          models: parsed,
          priority: 100,
          enabled: true,
          configuration,
        }),
      })
      setApiKey('')
      setNotice(`${displayName.trim() || entry?.display_name || providerId} saved.`)
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that provider.')
    } finally {
      setBusy(false)
    }
  }

  const fetchModels = async (profile: Profile) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      const result = await bridgeFetch<RemoteModelsBody>(config, `/api/providers/${encodeURIComponent(profile.provider_id)}/remote-models`)
      setRemote(result.models)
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
      </Panel>

      <Panel title="Add a provider" intro="The key is written to the OS keyring first; the profile only stores a reference to it.">
        <form className="stack" onSubmit={save}>
          <div className="grid-2">
            <div className="field">
              <label htmlFor="bridge-provider-kind">Provider</label>
              <Select
                id="bridge-provider-kind"
                label="Provider"
                value={kind}
                onChange={(value) => {
                  setKind(value)
                  const next = body?.catalog.find((item) => item.kind === value)
                  setDisplayName(next?.display_name ?? '')
                  setBaseUrl(next?.default_base_url ?? '')
                }}
                options={(body?.catalog ?? []).map((item) => ({ value: item.kind, label: item.display_name }))}
              />
            </div>
            <div className="field">
              <label htmlFor="bridge-provider-id">Profile id</label>
              <input id="bridge-provider-id" value={providerId} onChange={(event) => setProviderId(event.target.value.trim())} />
              <span className="field-hint">Lowercase, no spaces. Used in the keyring entry name.</span>
            </div>
          </div>
          <div className="field">
            <label htmlFor="bridge-provider-name">Display name</label>
            <input id="bridge-provider-name" value={displayName} onChange={(event) => setDisplayName(event.target.value)} placeholder={entry?.display_name ?? ''} />
          </div>
          <div className="field">
            <label htmlFor="bridge-provider-url">Base URL</label>
            <input id="bridge-provider-url" value={baseUrl} onChange={(event) => setBaseUrl(event.target.value)} placeholder={entry?.default_base_url ?? ''} />
          </div>
          <div className="field">
            <label htmlFor="bridge-provider-key">API key</label>
            <input
              id="bridge-provider-key"
              type="password"
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              autoComplete="off"
              placeholder={entry?.kind === 'ollama' || entry?.kind === 'local' ? 'Usually not needed for a local model' : 'Stored in the OS keyring'}
            />
          </div>
          <div className="field">
            <label htmlFor="bridge-provider-models">Models</label>
            <textarea
              id="bridge-provider-models"
              rows={4}
              value={models}
              onChange={(event) => setModels(event.target.value)}
              placeholder={'gpt-4o-mini\none model id per line'}
            />
            {remote.length > 0 && (
              <span className="field-hint">
                Reported by the provider: {remote.slice(0, 12).join(', ')}
                {remote.length > 12 ? `, +${remote.length - 12} more` : ''}
              </span>
            )}
          </div>
          <button type="submit" className="btn btn-primary" disabled={busy}>
            {busy ? 'Saving…' : 'Save provider'}
          </button>
        </form>
      </Panel>
    </div>
  )
}
