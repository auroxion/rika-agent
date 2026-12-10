import { useEffect, useMemo, useState } from 'react'
import type { Chat } from '../../lib/api/types'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { useChats } from '../../lib/store/chats'
import { reportError } from '../../lib/store/ui'

interface Preset {
  id: string
  name: string
}

/**
 * Pins one saved system prompt to this chat. The bridge stores the choice on the
 * conversation and assembles it into the system prompt, so picking one here
 * changes the next run rather than only this panel.
 */
export function ChatPromptPicker({ chat }: { chat: Chat }) {
  const config = useMemo(() => bridgeConfig(), [])
  const patchLocal = useChats((s) => s.patchLocal)
  const [presets, setPresets] = useState<Preset[]>([])
  const [value, setValue] = useState(chat.promptId ?? '')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    setValue(chat.promptId ?? '')
  }, [chat.promptId])

  useEffect(() => {
    if (!config) return
    let live = true
    void (async () => {
      try {
        const body = await bridgeFetch<{ prompts: Preset[] }>(config, '/api/prompts')
        if (live) setPresets(body.prompts ?? [])
      } catch {
        if (live) setPresets([])
      }
    })()
    return () => {
      live = false
    }
  }, [config])

  if (!config) return <span className="muted">Not connected</span>

  const change = async (next: string) => {
    const previous = value
    setValue(next)
    setSaving(true)
    try {
      await bridgeFetch<unknown>(config, `/api/conversations/${encodeURIComponent(chat.id)}/prompt`, {
        method: 'POST',
        body: JSON.stringify({ prompt_id: next || null }),
      })
      patchLocal(chat.id, { promptId: next || undefined })
    } catch (failure) {
      setValue(previous)
      reportError(failure instanceof ApiError ? failure : failure)
    } finally {
      setSaving(false)
    }
  }

  return (
    <select
      className="input input-sm"
      aria-label="System prompt for this chat"
      value={value}
      disabled={saving}
      onChange={(e) => void change(e.target.value)}
    >
      <option value="">Default prompt</option>
      {presets.map((preset) => (
        <option key={preset.id} value={preset.id}>
          {preset.name}
        </option>
      ))}
    </select>
  )
}
