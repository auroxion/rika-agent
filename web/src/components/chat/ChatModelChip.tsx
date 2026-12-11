import { useEffect } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { optionValue, splitOption, useChatModel } from '../../lib/bridge/chatModel'

/**
 * The same pinned model, next to the send button.
 *
 * It reads and writes the shared chat-model store, so choosing here or in chat
 * details is one change, not two copies of the setting.
 */
export function ChatModelChip({ chatId }: { chatId: string }) {
  const config = bridgeConfig()
  const load = useChatModel((s) => s.load)
  const choose = useChatModel((s) => s.choose)
  const status = useChatModel((s) => s.status)
  const saving = useChatModel((s) => s.saving)

  useEffect(() => {
    if (config) void load(chatId)
  }, [chatId, config, load])

  if (!config) return null
  const models = status?.models ?? []
  if (models.length === 0) return null

  const current = status?.selected
  return (
    <select
      className="model-chip"
      aria-label="Model for this chat"
      title={current ? `${current.provider_name} · ${current.model_id}` : 'The runtime picks a model for each turn'}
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
          {item.model_id}
        </option>
      ))}
    </select>
  )
}
