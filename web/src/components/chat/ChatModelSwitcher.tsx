import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { optionValue, useChatModel, type ModelOption } from '../../lib/bridge/chatModel'
import { useClickOutside } from '../../lib/hooks/useClickOutside'
import { Icon } from '../common/Icon'

interface Readiness {
  provider_id: string
  ready: boolean
}

/** A context window in the few characters a row can spare. */
function contextLabel(tokens: number | undefined): string {
  if (!tokens || tokens <= 0) return ''
  if (tokens >= 1_000_000) return `${Math.round(tokens / 100_000) / 10}M`
  return `${Math.round(tokens / 1000)}k`
}

/**
 * The model this chat talks to, and the switch for it.
 *
 * It reads and writes the shared chat-model store, so choosing here or in chat
 * details is one change, not two copies of the setting. The choice is per
 * conversation: the bridge pins it to the chat, and the model that actually
 * answered is recorded on each message, so switching mid-chat leaves a trail
 * rather than rewriting history.
 *
 * A native select could only show an id. Two providers can offer the same id, so
 * the list is grouped by provider, searchable, and says what each model can do
 * and how much context it has. A provider whose key is missing is shown and
 * marked instead of quietly failing on the next turn.
 */
export function ChatModelSwitcher({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const navigate = useNavigate()
  const load = useChatModel((s) => s.load)
  const choose = useChatModel((s) => s.choose)
  const status = useChatModel((s) => s.status)
  const saving = useChatModel((s) => s.saving)
  const [open, setOpen] = useState(false)
  const [query, setQuery] = useState('')
  const [readiness, setReadiness] = useState<Record<string, boolean>>({})
  const [active, setActive] = useState(0)
  const box = useRef<HTMLDivElement | null>(null)
  const search = useRef<HTMLInputElement | null>(null)
  const close = useCallback(() => setOpen(false), [])
  useClickOutside(box, open, close)

  useEffect(() => {
    if (config) void load(chatId)
  }, [chatId, config, load])

  // Whether each provider can authenticate is only asked for when the list is
  // opened: the chip itself should stay one request.
  useEffect(() => {
    if (!open || !config) return
    let live = true
    void bridgeFetch<{ providers: Readiness[] }>(config, '/api/providers/credential-status')
      .then((body) => {
        if (!live) return
        setReadiness(Object.fromEntries(body.providers.map((item) => [item.provider_id, item.ready])))
      })
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [open, config])

  useEffect(() => {
    if (!open) return
    setQuery('')
    setActive(0)
    const frame = requestAnimationFrame(() => search.current?.focus())
    return () => cancelAnimationFrame(frame)
  }, [open])

  const models = status?.models ?? []
  const current = status?.selected ?? null

  const groups = useMemo(() => {
    const needle = query.trim().toLowerCase()
    const matching = needle
      ? models.filter(
          (item) =>
            item.model_id.toLowerCase().includes(needle) || item.provider_name.toLowerCase().includes(needle),
        )
      : models
    const byProvider = new Map<string, ModelOption[]>()
    for (const item of matching) {
      byProvider.set(item.provider_name, [...(byProvider.get(item.provider_name) ?? []), item])
    }
    return [...byProvider.entries()]
  }, [models, query])

  const flat = useMemo(() => groups.flatMap(([, items]) => items), [groups])

  if (!config) return null

  const label = current ? `${current.provider_name} · ${current.model_id}` : models.length ? 'Runtime default' : 'No model'

  const pick = (item: ModelOption) => {
    // A provider whose key was never stored cannot answer, so the row leads to
    // where the key goes instead of pinning a model that will fail a turn later.
    if (readiness[item.provider_id] === false) {
      setOpen(false)
      navigate('/settings/providers?add=provider')
      return
    }
    setOpen(false)
    if (current && optionValue(current) === optionValue(item)) return
    void choose(chatId, item.provider_id, item.model_id)
  }

  const onKeyDown = (event: React.KeyboardEvent) => {
    if (event.key === 'Escape') {
      event.stopPropagation()
      setOpen(false)
      return
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      if (flat.length === 0) return
      const step = event.key === 'ArrowDown' ? 1 : -1
      setActive((index) => (index + step + flat.length) % flat.length)
      return
    }
    if (event.key === 'Enter' && flat[active]) {
      event.preventDefault()
      pick(flat[active])
    }
  }

  return (
    <div className="model-switch" ref={box}>
      <button
        type="button"
        className="model-chip"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={current ? `Model for this chat: ${label}` : 'Choose a model for this chat'}
        title={current ? `${current.provider_name} · ${current.model_id}` : 'The runtime picks a model for each turn'}
        disabled={saving}
        onClick={() => setOpen((value) => !value)}
      >
        <span className="model-chip-label">{label}</span>
        <Icon name="down" size={12} />
      </button>

      {open && (
        <div className="model-menu" role="listbox" aria-label="Models" onKeyDown={onKeyDown}>
          <div className="model-menu-head">
            <input
              ref={search}
              className="input model-menu-search"
              type="search"
              value={query}
              spellCheck={false}
              autoComplete="off"
              placeholder="Search models"
              aria-label="Search models"
              onChange={(event) => {
                setQuery(event.target.value)
                setActive(0)
              }}
            />
          </div>
          <div className="model-menu-list">
            {models.length === 0 && <p className="field-hint model-menu-empty">No models are configured yet.</p>}
            {models.length > 0 && flat.length === 0 && (
              <p className="field-hint model-menu-empty">No model matches “{query.trim()}”.</p>
            )}
            {groups.map(([provider, items]) => (
              <div key={provider} className="model-group">
                <p className="model-group-name">{provider}</p>
                {items.map((item) => {
                  const index = flat.indexOf(item)
                  const selected = current ? optionValue(current) === optionValue(item) : false
                  const ready = readiness[item.provider_id] !== false
                  const context = contextLabel((item as ModelOption & { context_window?: number }).context_window)
                  return (
                    <button
                      key={optionValue(item)}
                      type="button"
                      role="option"
                      aria-selected={selected}
                      className="model-option"
                      data-active={index === active ? 'true' : undefined}
                      onMouseEnter={() => setActive(index)}
                      onClick={() => pick(item)}
                    >
                      <span className="model-option-id mono">{item.model_id}</span>
                      <span className="model-option-meta">
                        {!ready && <span className="model-option-warn">no key</span>}
                        {context && <span className="model-option-tag">{context}</span>}
                        {item.capabilities.filter((cap) => cap !== 'chat').map((cap) => (
                          <span key={cap} className="model-option-tag">{cap}</span>
                        ))}
                        {selected && <Icon name="check" size={14} />}
                      </span>
                    </button>
                  )
                })}
              </div>
            ))}
          </div>
          <p className="model-menu-foot field-hint">
            {current ? 'Applies to this chat from the next message.' : 'The runtime picks per turn until one is chosen.'}
          </p>
        </div>
      )}
    </div>
  )
}
