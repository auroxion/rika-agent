import { useCallback, useEffect, useMemo, useState } from 'react'
import { Link } from 'react-router-dom'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Icon } from '../common/Icon'
import { Group, Notice, NumberField, Panel, Row, Select } from './controls'

/**
 * The models a provider profile actually routes to. Before this panel the model
 * list was a demo table: the bridge's own profile is the thing that decides
 * which model answers, and it could only be edited by deleting the provider.
 *
 * Picking a model the provider reports is the primary action, because that is
 * the step a new provider leaves undone: the profile starts with the one model
 * you typed, and the rest of the account's models never arrive.
 */

const DEFAULT_CONTEXT_WINDOW = 128_000
const CAPABILITIES = ['chat', 'vision', 'tools', 'reasoning', 'embeddings'] as const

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
  profiles: Profile[]
}

interface RemoteModelsBody {
  provider_id: string
  models: string[]
  base_url: string
}

function profileBody(profile: Profile, models: ProfileModel[]) {
  return JSON.stringify({
    provider_id: profile.provider_id,
    display_name: profile.display_name,
    kind: profile.kind,
    credential_reference: profile.credential_reference,
    models,
    priority: profile.priority,
    enabled: profile.enabled,
    configuration: profile.configuration,
  })
}

function describe(model: ProfileModel): string {
  const parts = [...model.capabilities].sort()
  if (model.context_window > 0) parts.push(`${Math.round(model.context_window / 1000)}k window`)
  return parts.join(' · ')
}

export function BridgeModelsSection() {
  // Memoised: a fresh object every render would re-run the effect below forever.
  const config = useMemo(() => bridgeConfig(), [])
  const [profiles, setProfiles] = useState<Profile[] | null>(null)
  const [selected, setSelected] = useState('')
  const [remote, setRemote] = useState<string[] | null>(null)
  const [remoteBase, setRemoteBase] = useState('')
  const [filter, setFilter] = useState('')
  const [picking, setPicking] = useState<string | null>(null)
  const [pickCapabilities, setPickCapabilities] = useState<string[]>(['chat'])
  const [pickWindow, setPickWindow] = useState<number>(DEFAULT_CONTEXT_WINDOW)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | undefined>()
  const [notice, setNotice] = useState<string | undefined>()

  const load = useCallback(async () => {
    if (!config) return
    setError(undefined)
    try {
      const body = await bridgeFetch<ProvidersBody>(config, '/api/providers')
      const next = body.profiles ?? []
      setProfiles(next)
      setSelected((current) => (current && next.some((p) => p.provider_id === current) ? current : next[0]?.provider_id ?? ''))
    } catch (failure) {
      setProfiles([])
      setError(failure instanceof ApiError ? failure.message : 'The bridge did not return its providers.')
    }
  }, [config])

  useEffect(() => {
    void load()
  }, [load])

  const profile = profiles?.find((item) => item.provider_id === selected) ?? null

  const fetchRemote = useCallback(async (providerId: string) => {
    if (!config || !providerId) return
    setBusy(true)
    setError(undefined)
    setRemote(null)
    try {
      const body = await bridgeFetch<RemoteModelsBody>(
        config,
        `/api/providers/${encodeURIComponent(providerId)}/remote-models`,
      )
      setRemote(body.models)
      setRemoteBase(body.base_url)
      setNotice(`${body.models.length} model${body.models.length === 1 ? '' : 's'} reported by the provider.`)
    } catch (failure) {
      setRemote([])
      setError(failure instanceof ApiError ? failure.message : 'The provider did not return a model list.')
    } finally {
      setBusy(false)
    }
  }, [config])

  useEffect(() => {
    setRemote(null)
    setRemoteBase('')
    setPicking(null)
    setFilter('')
    if (selected) void fetchRemote(selected)
  }, [selected, fetchRemote])

  const saveModels = async (models: ProfileModel[], message: string) => {
    if (!config || !profile) return
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      await bridgeFetch<{ profile: Profile }>(config, `/api/providers/${encodeURIComponent(profile.provider_id)}`, {
        method: 'PUT',
        body: profileBody(profile, models),
      })
      setNotice(message)
      setPicking(null)
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that change.')
    } finally {
      setBusy(false)
    }
  }

  const operate = async (modelId: string, action: 'remove' | 'move', direction?: 'up' | 'down') => {
    if (!config || !profile) return
    setBusy(true)
    setError(undefined)
    setNotice(undefined)
    try {
      await bridgeFetch<{ profile?: Profile; removed_model?: boolean; removed_provider?: boolean }>(
        config,
        `/api/providers/${encodeURIComponent(profile.provider_id)}/model-operations`,
        { method: 'POST', body: JSON.stringify({ model_id: modelId, action, direction }) },
      )
      setNotice(
        action === 'remove'
          ? `${modelId} removed from this profile.`
          : `${modelId} moved ${direction === 'up' ? 'up' : 'down'}.`,
      )
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that change.')
    } finally {
      setBusy(false)
    }
  }

  const addModel = async (modelId: string) => {
    if (!profile) return
    const capabilities = pickCapabilities.includes('chat') ? pickCapabilities : ['chat', ...pickCapabilities]
    const models = [...profile.models, { model_id: modelId, capabilities, context_window: pickWindow }]
    await saveModels(models, `${modelId} added to ${profile.display_name}.`)
  }

  if (!config) {
    return (
      <Panel title="Models" intro="Models come from your providers.">
        <Notice tone="warn">This page is not connected to a running Aira bridge.</Notice>
      </Panel>
    )
  }

  if (profiles !== null && profiles.length === 0) {
    return (
      <Panel title="Models" intro="Models come from your providers.">
        {error && <Notice tone="warn">{error}</Notice>}
        <EmptyState
          icon="key"
          title="No providers yet"
          body="Add a provider and its key, then its models can be picked into the profile here."
          action={<Link to="/settings/providers" className="btn btn-primary">Add a provider</Link>}
        />
      </Panel>
    )
  }

  const configured = profile?.models ?? []
  const configuredIds = new Set(configured.map((model) => model.model_id))
  const term = filter.trim().toLowerCase()
  const available = (remote ?? []).filter((id) => !configuredIds.has(id) && (!term || id.toLowerCase().includes(term)))

  return (
    <Panel
      title="Models"
      intro="The models this provider profile can route to. A model has to be in the profile before a chat can use it."
    >
      {error && <Notice tone="warn">{error}</Notice>}
      {notice && !error && <Notice>{notice}</Notice>}

      <Group title="Provider">
        <Row title="Provider" hint="Each provider keeps its own model list and priority." htmlFor="models-provider">
          <Select
            id="models-provider"
            label="Provider"
            value={selected}
            options={(profiles ?? []).map((item) => ({ value: item.provider_id, label: `${item.display_name} · ${item.provider_id}` }))}
            onChange={(value) => setSelected(value)}
          />
        </Row>
        {profile && (
          <p className="field-hint">
            {profile.models.length} model{profile.models.length === 1 ? '' : 's'} in this profile, priority {profile.priority}
            {profile.enabled ? '' : ', provider switched off'}.
          </p>
        )}
      </Group>

      {profile && (
        <Group title="In this profile" hint="Order is the fallback order: the first model that can answer is asked first.">
          {configured.length === 0 && <p className="muted desc">This profile has no models, so it cannot route anything.</p>}
          <ul className="modellist">
            {configured.map((model, index) => (
              <li key={model.model_id} className="modelrow">
                <span className="modelrow-label">
                  <span className="modelrow-name mono">{model.model_id}</span>
                  <span className="muted modelrow-id">{describe(model)}</span>
                </span>
                <span className="modelrow-actions">
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Move ${model.model_id} up`}
                    disabled={busy || index === 0}
                    onClick={() => void operate(model.model_id, 'move', 'up')}
                  >
                    <Icon name="chevronDown" size={14} style={{ transform: 'rotate(180deg)' }} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Move ${model.model_id} down`}
                    disabled={busy || index === configured.length - 1}
                    onClick={() => void operate(model.model_id, 'move', 'down')}
                  >
                    <Icon name="chevronDown" size={14} />
                  </button>
                  <button
                    type="button"
                    className="icon-btn"
                    aria-label={`Remove ${model.model_id}`}
                    disabled={busy}
                    onClick={() => void operate(model.model_id, 'remove')}
                  >
                    <Icon name="close" size={14} />
                  </button>
                </span>
              </li>
            ))}
          </ul>
        </Group>
      )}

      {profile && (
        <Group
          title="Reported by the provider"
          hint={remoteBase ? `Listed from ${remoteBase}. Adding one writes it into the profile.` : 'Ask the provider what models this key can use.'}
        >
          <div className="field">
            <label htmlFor="models-filter">Search the provider's list</label>
            <input
              id="models-filter"
              className="input"
              value={filter}
              placeholder="Filter by name"
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
          <div className="actions">
            <button type="button" className="btn btn-sm" disabled={busy || !selected} onClick={() => void fetchRemote(selected)}>
              <Icon name="refresh" size={14} /> Fetch the list
            </button>
          </div>
          {remote === null && <p className="muted desc">{busy ? 'Asking the provider for its models.' : 'No list fetched yet.'}</p>}
          {remote !== null && available.length === 0 && (
            <p className="muted desc">
              {remote.length === 0
                ? 'The provider returned no models.'
                : 'Every model the provider reported is already in this profile.'}
            </p>
          )}
          {available.length > 0 && (
            <ul className="modellist">
              {available.slice(0, 80).map((modelId) => (
                <li key={modelId} className="modelrow">
                  <span className="modelrow-label">
                    <span className="modelrow-name mono">{modelId}</span>
                  </span>
                  <span className="modelrow-actions">
                    {picking === modelId ? (
                      <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void addModel(modelId)}>
                        Add {modelId}
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy}
                        onClick={() => {
                          setPicking(modelId)
                          setPickCapabilities(['chat'])
                          setPickWindow(DEFAULT_CONTEXT_WINDOW)
                        }}
                      >
                        Add to profile
                      </button>
                    )}
                  </span>
                  {picking === modelId && (
                    <div className="modelrow-form">
                      <span className="muted">What it can do</span>
                      <span className="chips">
                        {CAPABILITIES.map((capability) => {
                          const on = pickCapabilities.includes(capability)
                          const locked = capability === 'chat'
                          return (
                            <button
                              key={capability}
                              type="button"
                              className="chip"
                              aria-pressed={on}
                              disabled={locked}
                              onClick={() =>
                                setPickCapabilities((current) =>
                                  on ? current.filter((item) => item !== capability) : [...current, capability],
                                )
                              }
                            >
                              {capability}
                            </button>
                          )
                        })}
                      </span>
                      <NumberField
                        label={`Context window for ${modelId}`}
                        min={1}
                        max={10_000_000}
                        step={1000}
                        value={pickWindow}
                        onChange={(value) => setPickWindow(value ?? DEFAULT_CONTEXT_WINDOW)}
                      />
                    </div>
                  )}
                </li>
              ))}
            </ul>
          )}
          {available.length > 80 && <p className="muted desc">{available.length - 80} more match this filter.</p>}
        </Group>
      )}
    </Panel>
  )
}
