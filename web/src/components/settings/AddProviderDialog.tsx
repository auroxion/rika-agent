import { useMemo, useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Dialog } from '../common/Dialog'

const KEYRING_SERVICE = 'aira-desktop'
const DEFAULT_CONTEXT_WINDOW = 128_000

interface CatalogEntry {
  kind: string
  display_name: string
  default_base_url: string | null
}

interface ProfileModel {
  model_id: string
  capabilities: string[]
  context_window: number
}

/** A stable profile id from the name the user typed, unique among the profiles
 *  that already exist. It used to be a text input; nothing about it was the
 *  user's to choose, and getting it wrong only made the keyring entry name odd. */
export function profileIdFor(name: string, taken: string[]): string {
  const base =
    name
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '-')
      .replace(/^-+|-+$/g, '')
      .slice(0, 40) || 'provider'
  if (!taken.includes(base)) return base
  for (let n = 2; n < 100; n++) {
    const candidate = `${base}-${n}`
    if (!taken.includes(candidate)) return candidate
  }
  return `${base}-${taken.length + 1}`
}

/**
 * Add a provider: pick the kind, name it, give it a key, then choose from the
 * models the provider itself reports.
 *
 * Typing model ids into a textarea asked the user to know something only the
 * server knows. The list here comes from `POST /api/providers/models-preview`,
 * which asks the provider with the key from this form and stores nothing.
 */
export function AddProviderDialog({
  catalog,
  takenIds,
  onClose,
  onAdded,
}: {
  catalog: CatalogEntry[]
  takenIds: string[]
  onClose: () => void
  onAdded: (name: string) => Promise<void> | void
}) {
  const config = useMemo(() => bridgeConfig(), [])
  const [kind, setKind] = useState(catalog[0]?.kind ?? 'openai')
  const [displayName, setDisplayName] = useState(catalog[0]?.display_name ?? '')
  const [baseUrl, setBaseUrl] = useState(catalog[0]?.default_base_url ?? '')
  const [apiKey, setApiKey] = useState('')
  const [models, setModels] = useState<string[] | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [busy, setBusy] = useState<'fetch' | 'save' | null>(null)
  const [error, setError] = useState<string>()

  const entry = catalog.find((item) => item.kind === kind)
  const profileId = profileIdFor(displayName || entry?.display_name || kind, takenIds)
  const needsKey = kind !== 'ollama' && kind !== 'local'

  const pickKind = (value: string) => {
    setKind(value)
    const next = catalog.find((item) => item.kind === value)
    setDisplayName(next?.display_name ?? '')
    setBaseUrl(next?.default_base_url ?? '')
    setModels(null)
    setPicked([])
  }

  const fetchModels = async () => {
    if (!config) return
    setBusy('fetch')
    setError(undefined)
    try {
      const body = await bridgeFetch<{ models: string[] }>(config, '/api/providers/models-preview', {
        method: 'POST',
        body: JSON.stringify({ kind, base_url: baseUrl.trim() || undefined, api_key: apiKey.trim() || undefined }),
      })
      setModels(body.models)
      setPicked([])
      if (body.models.length === 0) setError('The provider answered with no models.')
    } catch (failure) {
      setModels(null)
      setError(failure instanceof ApiError ? failure.message : 'The provider did not return a model list.')
    } finally {
      setBusy(null)
    }
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!config || picked.length === 0) return
    setBusy('save')
    setError(undefined)
    try {
      if (apiKey.trim()) {
        await bridgeFetch<{ credential_reference: string }>(config, '/api/keyring/store', {
          method: 'PUT',
          body: JSON.stringify({ service: KEYRING_SERVICE, key_name: `${profileId}-api-key`, raw_key: apiKey.trim() }),
        })
      }
      const configuration: Record<string, unknown> = {}
      if (baseUrl.trim()) configuration.base_url = baseUrl.trim()
      const chosen: ProfileModel[] = picked.map((model_id) => ({
        model_id,
        capabilities: ['chat'],
        context_window: DEFAULT_CONTEXT_WINDOW,
      }))
      await bridgeFetch<unknown>(config, `/api/providers/${encodeURIComponent(profileId)}`, {
        method: 'PUT',
        body: JSON.stringify({
          provider_id: profileId,
          display_name: displayName.trim() || entry?.display_name || profileId,
          kind,
          credential_reference: `keyring://${KEYRING_SERVICE}/${profileId}-api-key`,
          models: chosen,
          priority: 100,
          enabled: true,
          configuration,
        }),
      })
      await onAdded(displayName.trim() || entry?.display_name || profileId)
      onClose()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that provider.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <Dialog
      title="Add a provider"
      description="The key goes to the OS keyring; the profile stores only a reference to it. Models come from the provider itself."
      onSubmit={(event) => void submit(event)}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn" onClick={onClose} disabled={busy !== null}>
            Cancel
          </button>
          <button type="submit" className="btn btn-primary" disabled={busy !== null || picked.length === 0}>
            {busy === 'save' ? 'Adding…' : picked.length > 0 ? `Add provider with ${picked.length} model${picked.length === 1 ? '' : 's'}` : 'Add provider'}
          </button>
        </>
      }
    >
      <div className="stack">
        <div className="grid-2">
          <div className="field">
            <label htmlFor="add-provider-kind">Provider</label>
            <select id="add-provider-kind" className="input" value={kind} onChange={(event) => pickKind(event.target.value)}>
              {catalog.map((item) => (
                <option key={item.kind} value={item.kind}>{item.display_name}</option>
              ))}
            </select>
          </div>
          <div className="field">
            <label htmlFor="add-provider-name">Name</label>
            <input
              id="add-provider-name"
              className="input"
              value={displayName}
              onChange={(event) => setDisplayName(event.target.value)}
              placeholder={entry?.display_name ?? ''}
            />
            <p className="field-hint">Saved as <span className="mono">{profileId}</span>.</p>
          </div>
        </div>
        <div className="field">
          <label htmlFor="add-provider-url">Base URL</label>
          <input
            id="add-provider-url"
            className="input mono"
            value={baseUrl}
            onChange={(event) => setBaseUrl(event.target.value)}
            placeholder={entry?.default_base_url ?? 'https://…/v1'}
          />
        </div>
        <div className="field">
          <label htmlFor="add-provider-key">API key</label>
          <input
            id="add-provider-key"
            className="input"
            type="password"
            autoComplete="off"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder={needsKey ? 'Stored in the OS keyring' : 'Usually not needed for a local model'}
          />
        </div>

        <div className="field">
          <div className="dialog-row">
            <label>Models</label>
            <button type="button" className="btn btn-sm" onClick={() => void fetchModels()} disabled={busy !== null}>
              {busy === 'fetch' ? 'Asking…' : models ? 'Ask again' : 'Fetch models'}
            </button>
          </div>
          {!models && <p className="field-hint">Fetch the list from the provider, then tick the ones Aira may use.</p>}
          {models && models.length > 0 && (
            <>
              <p className="field-hint">
                {models.length} reported by the provider, {picked.length} selected.
              </p>
              <div className="model-picks">
                {models.map((model) => (
                  <label key={model} className="checkrow">
                    <input
                      type="checkbox"
                      className="check"
                      checked={picked.includes(model)}
                      onChange={(event) =>
                        setPicked((current) => (event.target.checked ? [...current, model] : current.filter((item) => item !== model)))
                      }
                    />
                    <span className="mono">{model}</span>
                  </label>
                ))}
              </div>
            </>
          )}
        </div>
        {error && <p className="field-error">{error}</p>}
      </div>
    </Dialog>
  )
}
