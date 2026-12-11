import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'

/**
 * Which configured model answers in this chat.
 *
 * The bridge has listed the chat's usable models and accepted a pinned choice
 * (GET .../provider-status, PUT .../selected-model) with nothing in the app to
 * reach either, so every chat ran on whatever the runtime picked first.
 */
interface ModelOption {
  provider_id: string
  provider_name: string
  model_id: string
  capabilities: string[]
  selected: boolean
}

interface ProviderStatus {
  selected: ModelOption | null
  models: ModelOption[]
}

export function ChatModel({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const [status, setStatus] = useState<ProviderStatus | null>(null)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string>()

  const load = useCallback(async () => {
    if (!config) return
    try {
      setStatus(await bridgeFetch<ProviderStatus>(config, `/api/conversations/${encodeURIComponent(chatId)}/provider-status`))
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The models could not be read.')
    }
  }, [config, chatId])

  useEffect(() => {
    void load()
  }, [load])

  if (!config) return null

  const choose = async (value: string) => {
    const [providerId, ...rest] = value.split('|')
    const modelId = rest.join('|')
    if (!providerId || !modelId) return
    setSaving(true)
    setError(undefined)
    try {
      setStatus(
        await bridgeFetch<ProviderStatus>(config, `/api/conversations/${encodeURIComponent(chatId)}/selected-model`, {
          method: 'PUT',
          body: JSON.stringify({ provider_id: providerId, model_id: modelId }),
        }),
      )
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'That model could not be selected.')
    } finally {
      setSaving(false)
    }
  }

  const models = status?.models ?? []
  const current = status?.selected

  return (
    <>
      <h3 className="inspector-sub">Model</h3>
      {!status && !error && <p className="muted desc">Reading the configured models.</p>}
      {status && models.length === 0 && (
        <p className="muted desc">No chat model is configured. Add a provider and enable a chat model, then it appears here.</p>
      )}
      {models.length > 0 && (
        <>
          <select
            className="input"
            aria-label="Model for this chat"
            value={current ? `${current.provider_id}|${current.model_id}` : ''}
            disabled={saving}
            onChange={(event) => void choose(event.target.value)}
          >
            {!current && <option value="">Runtime default</option>}
            {models.map((item) => (
              <option key={`${item.provider_id}|${item.model_id}`} value={`${item.provider_id}|${item.model_id}`}>
                {item.provider_name} · {item.model_id}
              </option>
            ))}
          </select>
          <p className="muted desc">
            {current
              ? `${current.provider_name} answers in this chat.`
              : 'No model is pinned, so the runtime picks one for each turn.'}
          </p>
        </>
      )}
      {error && <p className="muted desc" role="status">{error}</p>}
    </>
  )
}
