import { useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'

/**
 * The exact system prompt this chat would send, without sending it.
 *
 * The bridge assembles it from the goal, plan, memory, skills, machine state and
 * the model's context window, and answers POST /api/prompt-preview with the
 * finished text. Nothing in the app could show it, so the largest part of what
 * the model sees was invisible.
 */
interface Preview {
  system: string
  budget_chars: number
  context_window: number
}

export function ChatPromptPreview({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const [preview, setPreview] = useState<Preview | null>(null)
  const [busy, setBusy] = useState(false)
  const [open, setOpen] = useState(false)
  const [error, setError] = useState<string>()

  if (!config) return null

  const load = async () => {
    setBusy(true)
    setError(undefined)
    try {
      const body = await bridgeFetch<Preview>(config, '/api/prompt-preview', {
        method: 'POST',
        body: JSON.stringify({ chat_id: chatId }),
      })
      setPreview(body)
      setOpen(true)
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The prompt could not be assembled.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <h3 className="inspector-sub">Prompt preview</h3>
      {preview ? (
        <>
          <p className="muted desc">
            {preview.system.length.toLocaleString()} of {preview.budget_chars.toLocaleString()} characters for a{' '}
            {preview.context_window.toLocaleString()} token window.
          </p>
          <div className="inspector-actions">
            <button type="button" className="btn btn-sm" onClick={() => setOpen(!open)}>
              {open ? 'Hide' : 'Show'}
            </button>
            <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void load()}>
              {busy ? 'Reading…' : 'Read again'}
            </button>
          </div>
          {open && <pre className="prompt-preview mono">{preview.system}</pre>}
        </>
      ) : (
        <>
          <p className="muted desc">See what this chat sends before your message: the goal, plan, memory and skills it includes.</p>
          <div className="inspector-actions">
            <button type="button" className="btn btn-sm" disabled={busy} onClick={() => void load()}>
              {busy ? 'Assembling…' : 'Preview the prompt'}
            </button>
          </div>
        </>
      )}
      {error && <p className="muted desc" role="status">{error}</p>}
    </>
  )
}
