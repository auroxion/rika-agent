import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Dialog } from '../common/Dialog'

const KEYRING_SERVICE = 'aira-desktop'
const DEFAULT_CONTEXT_WINDOW = 128_000
/** How long typing a key has to stop before the list is asked for. Long enough
 *  that a key is not one request per character, short enough that a pasted key
 *  is answered while the person is still looking at the field. */
const KEY_SETTLE_MS = 600
/** Past this many models the list gets a filter of its own: Gemini reports dozens. */
const MODEL_FILTER_THRESHOLD = 10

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
 * Add a provider in two steps, in one dialog.
 *
 * The single long form asked a person to find their service in a select of every
 * kind Aira knows, then press a button to learn whether the key they pasted even
 * works. Step one is the searchable list, and step two asks the provider for its
 * models as soon as there is a key to ask with, so the list is usually already
 * there by the time the key has been pasted. A refresh beside the list is the
 * retry for a key that was wrong or a provider that was busy.
 *
 * The list itself comes from `POST /api/providers/models-preview`, which asks the
 * provider with the key from this form and stores nothing.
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
  const [step, setStep] = useState<'pick' | 'setup'>('pick')
  const [query, setQuery] = useState('')
  const [kind, setKind] = useState<string>()
  const [displayName, setDisplayName] = useState('')
  const [baseUrl, setBaseUrl] = useState('')
  const [apiKey, setApiKey] = useState('')
  const [models, setModels] = useState<string[] | null>(null)
  const [picked, setPicked] = useState<string[]>([])
  const [modelFilter, setModelFilter] = useState('')
  const [busy, setBusy] = useState<'fetch' | 'save' | null>(null)
  const [fetchError, setFetchError] = useState<string>()
  const [saveError, setSaveError] = useState<string>()
  // The base URL and key already asked about, so the automatic ask happens once
  // per key rather than on every render, and a failure waits for the button.
  const asked = useRef('')
  // Every ask takes a ticket; an answer that is no longer the newest is dropped,
  // so a slow reply for an old key cannot overwrite the list for the new one.
  const ticket = useRef(0)
  const searchField = useRef<HTMLInputElement | null>(null)
  const nameField = useRef<HTMLInputElement | null>(null)
  const keyField = useRef<HTMLInputElement | null>(null)

  const entry = catalog.find((item) => item.kind === kind)
  const profileId = profileIdFor(displayName || entry?.display_name || kind || 'provider', takenIds)
  const needsKey = kind !== 'ollama' && kind !== 'local'
  const hasKey = apiKey.trim().length > 0

  const matches = useMemo(() => {
    const needle = query.trim().toLowerCase()
    if (!needle) return catalog
    return catalog.filter(
      (item) => item.display_name.toLowerCase().includes(needle) || item.kind.toLowerCase().includes(needle),
    )
  }, [catalog, query])

  const shown = useMemo(() => {
    if (!models) return []
    const needle = modelFilter.trim().toLowerCase()
    return needle ? models.filter((model) => model.toLowerCase().includes(needle)) : models
  }, [models, modelFilter])

  useEffect(() => {
    if (step === 'pick') searchField.current?.focus()
    else (needsKey ? keyField : nameField).current?.focus()
  }, [step, needsKey])

  const choose = (item: CatalogEntry) => {
    ticket.current += 1
    setKind(item.kind)
    setDisplayName(item.display_name)
    setBaseUrl(item.default_base_url ?? '')
    setApiKey('')
    setModels(null)
    setPicked([])
    setModelFilter('')
    setFetchError(undefined)
    setSaveError(undefined)
    asked.current = ''
    setStep('setup')
  }

  const back = () => {
    ticket.current += 1
    asked.current = ''
    setModels(null)
    setPicked([])
    setModelFilter('')
    setFetchError(undefined)
    setBusy(null)
    setStep('pick')
  }

  const ask = useCallback(async () => {
    if (!config || !kind) return
    const mine = ++ticket.current
    setBusy('fetch')
    setFetchError(undefined)
    try {
      const body = await bridgeFetch<{ models: string[] }>(config, '/api/providers/models-preview', {
        method: 'POST',
        body: JSON.stringify({ kind, base_url: baseUrl.trim() || undefined, api_key: apiKey.trim() || undefined }),
      })
      if (mine !== ticket.current) return
      setModels(body.models)
      setPicked([])
      setModelFilter('')
    } catch (failure) {
      if (mine !== ticket.current) return
      setModels(null)
      setFetchError(failure instanceof ApiError ? failure.message : 'The provider did not return a model list.')
    } finally {
      if (mine === ticket.current) setBusy(null)
    }
  }, [config, kind, baseUrl, apiKey])

  // The list asks for itself: on arrival for a provider that needs no key, and
  // once a key has been typed or pasted for the ones that do.
  const askKey = `${baseUrl.trim()}|${apiKey.trim()}`
  useEffect(() => {
    if (step !== 'setup' || !kind || busy === 'save') return
    if (needsKey && !hasKey) return
    if (asked.current === askKey) return
    const timer = setTimeout(() => {
      asked.current = askKey
      void ask()
    }, KEY_SETTLE_MS)
    return () => clearTimeout(timer)
  }, [step, kind, needsKey, hasKey, askKey, ask, busy])

  const toggle = (model: string, on: boolean) => {
    setPicked((current) => (on ? [...current, model] : current.filter((item) => item !== model)))
  }

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    if (!config || !kind || picked.length === 0) return
    setBusy('save')
    setSaveError(undefined)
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
      setSaveError(failure instanceof ApiError ? failure.message : 'The bridge refused that provider.')
    } finally {
      setBusy(null)
    }
  }

  const picking = step === 'pick'
  const retryLabel = busy === 'fetch' ? 'Asking…' : fetchError ? 'Try again' : models ? 'Refresh' : 'Fetch models'

  return (
    <Dialog
      title={picking ? 'Add a provider' : `Add ${entry?.display_name ?? 'a provider'}`}
      description={
        picking
          ? 'Pick the service Aira will call. The key goes to the OS keyring, and the profile keeps only a reference to it.'
          : 'Models come from the provider itself. The key is used for this request and then stored in the OS keyring.'
      }
      onSubmit={picking ? undefined : (event) => void submit(event)}
      onClose={onClose}
      footer={
        picking ? (
          <button type="button" className="btn" onClick={onClose}>
            Cancel
          </button>
        ) : (
          <>
            <button type="button" className="btn" onClick={back} disabled={busy === 'save'}>
              Back
            </button>
            <button type="button" className="btn" onClick={onClose} disabled={busy === 'save'}>
              Cancel
            </button>
            <button type="submit" className="btn btn-primary" disabled={busy !== null || picked.length === 0}>
              {busy === 'save'
                ? 'Adding…'
                : picked.length > 0
                  ? `Add provider with ${picked.length} model${picked.length === 1 ? '' : 's'}`
                  : 'Add provider'}
            </button>
          </>
        )
      }
    >
      {picking ? (
        <div className="stack">
          <div className="field">
            <label htmlFor="provider-search">Search</label>
            <input
              id="provider-search"
              ref={searchField}
              className="input"
              type="search"
              value={query}
              autoComplete="off"
              placeholder="Search providers"
              onChange={(event) => setQuery(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' && matches.length > 0) {
                  event.preventDefault()
                  choose(matches[0])
                }
              }}
            />
          </div>
          {matches.length === 0 ? (
            <p className="field-hint">No provider matches “{query.trim()}”.</p>
          ) : (
            <div className="provider-picks">
              {matches.map((item) => (
                <button key={item.kind} type="button" className="provider-pick" onClick={() => choose(item)}>
                  <span className="provider-pick-name">{item.display_name}</span>
                  <span className="provider-pick-kind mono">{item.kind}</span>
                </button>
              ))}
            </div>
          )}
        </div>
      ) : (
        <div className="stack">
          <div className="field">
            <label htmlFor="add-provider-name">Name</label>
            <input
              id="add-provider-name"
              ref={nameField}
              className="input"
              value={displayName}
              spellCheck={false}
              autoComplete="off"
              onChange={(event) => setDisplayName(event.target.value)}
              placeholder={entry?.display_name ?? ''}
            />
            <p className="field-hint">Saved as <span className="mono">{profileId}</span>.</p>
          </div>
          <div className="field">
            <label htmlFor="add-provider-url">Base URL</label>
            <input
              id="add-provider-url"
              className="input mono"
              value={baseUrl}
              spellCheck={false}
              autoComplete="off"
              onChange={(event) => setBaseUrl(event.target.value)}
              placeholder={entry?.default_base_url ?? 'https://…/v1'}
            />
          </div>
          <div className="field">
            <label htmlFor="add-provider-key">API key</label>
            <input
              id="add-provider-key"
              ref={keyField}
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
              <button
                type="button"
                className="btn btn-sm"
                onClick={() => void ask()}
                disabled={busy !== null || (needsKey && !hasKey)}
              >
                {retryLabel}
              </button>
            </div>
            {busy === 'fetch' && (
              <p className="field-hint" role="status">
                Asking {entry?.display_name ?? 'the provider'} for its models…
              </p>
            )}
            {needsKey && !hasKey && busy === null && (
              <p className="field-hint">Paste the key and the list loads on its own.</p>
            )}
            {fetchError && <p className="field-error">{fetchError}</p>}
            {models && models.length === 0 && !fetchError && (
              <p className="field-hint">The provider answered with an empty list.</p>
            )}
            {models && models.length > 0 && (
              <>
                <p className="field-hint">
                  {models.length} reported by the provider, {picked.length} selected.
                </p>
                {models.length > MODEL_FILTER_THRESHOLD && (
                  <input
                    className="input"
                    type="search"
                    value={modelFilter}
                    spellCheck={false}
                    autoComplete="off"
                    aria-label="Filter models"
                    placeholder="Filter models"
                    onChange={(event) => setModelFilter(event.target.value)}
                  />
                )}
                <div className="model-picks">
                  {shown.map((model) => (
                    <label key={model} className="checkrow">
                      <input
                        type="checkbox"
                        className="check"
                        checked={picked.includes(model)}
                        onChange={(event) => toggle(model, event.target.checked)}
                      />
                      <span className="mono">{model}</span>
                    </label>
                  ))}
                  {shown.length === 0 && <p className="field-hint">No model matches “{modelFilter.trim()}”.</p>}
                </div>
              </>
            )}
          </div>
          {saveError && <p className="field-error">{saveError}</p>}
        </div>
      )}
    </Dialog>
  )
}
