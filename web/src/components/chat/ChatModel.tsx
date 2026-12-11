import { useEffect } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { optionValue, splitOption, useChatModel } from '../../lib/bridge/chatModel'

/**
 * Which configured model answers in this chat.
 *
 * The bridge has listed the chat's usable models and accepted a pinned choice
 * (GET .../provider-status, PUT .../selected-model) with nothing in the app to
 * reach either, so every chat ran on whatever the runtime picked first.
 */
export function ChatModel({ chatId }: { chatId: string }) {
  const config = bridgeConfig()
  const load = useChatModel((s) => s.load)
  const choose = useChatModel((s) => s.choose)
  const status = useChatModel((s) => s.status)
  const saving = useChatModel((s) => s.saving)
  const error = useChatModel((s) => s.error)

  useEffect(() => {
    if (config) void load(chatId)
  }, [chatId, config, load])

  if (!config) return null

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
            value={current ? optionValue(current) : ''}
            disabled={saving}
            onChange={(event) => {
              const next = splitOption(event.target.value)
              if (next) void choose(chatId, next.providerId, next.modelId)
            }}
          >
            {!current && <option value="">Runtime default</option>}
            {models.map((item) => (
              <option key={optionValue(item)} value={optionValue(item)}>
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
