import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Group, Notice, Panel, Row } from './controls'

/**
 * The prompt library as the bridge stores it. A preset saved here is one a chat
 * can pin, and a pinned prompt is assembled into that chat's system prompt.
 */
interface Preset {
  id: string
  name: string
  body: string
  updated_at: string
}

export function BridgePromptsSection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [presets, setPresets] = useState<Preset[]>([])
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [error, setError] = useState<string | undefined>()
  const [editing, setEditing] = useState<Preset | null>(null)
  const [name, setName] = useState('')
  const [body, setBody] = useState('')
  const [fields, setFields] = useState<Record<string, string>>({})
  const [busy, setBusy] = useState(false)

  const load = async () => {
    if (!config) return
    try {
      const data = await bridgeFetch<{ prompts: Preset[] }>(config, '/api/prompts')
      setPresets(data.prompts ?? [])
      setStatus('ready')
      setError(undefined)
    } catch (failure) {
      setStatus('error')
      setError(failure instanceof ApiError ? failure.message : 'The saved prompts could not be read.')
    }
  }

  useEffect(() => {
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [config])

  const startNew = () => {
    setEditing({ id: '', name: '', body: '', updated_at: '' })
    setName('')
    setBody('')
    setFields({})
  }

  const startEdit = (preset: Preset) => {
    setEditing(preset)
    setName(preset.name)
    setBody(preset.body)
    setFields({})
  }

  const save = async () => {
    if (!config || !editing) return
    setBusy(true)
    setFields({})
    try {
      const payload = JSON.stringify({ name, body })
      if (editing.id) {
        await bridgeFetch<unknown>(config, `/api/prompts/${encodeURIComponent(editing.id)}`, { method: 'PUT', body: payload })
      } else {
        await bridgeFetch<unknown>(config, '/api/prompts', { method: 'POST', body: payload })
      }
      setEditing(null)
      await load()
    } catch (failure) {
      if (failure instanceof ApiError && failure.fields) setFields(failure.fields)
      else setError(failure instanceof ApiError ? failure.message : 'That prompt could not be saved.')
    } finally {
      setBusy(false)
    }
  }

  const remove = async (preset: Preset) => {
    if (!config) return
    try {
      await bridgeFetch<unknown>(config, `/api/prompts/${encodeURIComponent(preset.id)}`, { method: 'DELETE' })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'That prompt could not be deleted.')
    }
  }

  if (!config) {
    return (
      <Panel title="System prompts" intro="Saved prompts are stored by the Aira runtime.">
        <Notice>Connect this page to a running Aira bridge to manage saved prompts.</Notice>
      </Panel>
    )
  }

  return (
    <Panel
      title="System prompts"
      intro="A saved prompt is standing guidance you can pin to a chat. The bridge adds it to that chat's system prompt."
    >
      {status === 'error' && <Notice tone="warn">{error ?? 'The saved prompts could not be read.'}</Notice>}
      <Group>
        <Row title="Saved prompts" hint={presets.length ? `${presets.length} saved` : 'None yet'}>
          <button type="button" className="btn btn-sm" onClick={startNew}>
            New prompt
          </button>
        </Row>
        {presets.length > 0 && (
          <ul className="rows">
            {presets.map((preset) => (
              <li key={preset.id} className="row-main">
                <p className="row-title">{preset.name}</p>
                <p className="row-sub muted desc">{preset.body.slice(0, 160)}</p>
                <div className="row-actions">
                  <button type="button" className="btn btn-sm" onClick={() => startEdit(preset)}>
                    Edit
                  </button>
                  <button type="button" className="btn btn-sm" onClick={() => void remove(preset)}>
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
        {editing && (
          <div className="field">
            <label htmlFor="bridge-prompt-name">Name</label>
            <input
              id="bridge-prompt-name"
              className="input"
              maxLength={60}
              value={name}
              aria-invalid={Boolean(fields.name)}
              onChange={(e) => setName(e.target.value)}
            />
            {fields.name && <p className="field-error">{fields.name}</p>}
            <label htmlFor="bridge-prompt-body">Instructions</label>
            <textarea
              id="bridge-prompt-body"
              className="textarea mono"
              rows={6}
              maxLength={20000}
              value={body}
              aria-invalid={Boolean(fields.body)}
              onChange={(e) => setBody(e.target.value)}
            />
            {fields.body && <p className="field-error">{fields.body}</p>}
            <div className="form-actions">
              <button type="button" className="btn" onClick={() => setEditing(null)}>
                Cancel
              </button>
              <button type="button" className="btn btn-primary" disabled={busy} onClick={() => void save()}>
                {busy ? 'Saving' : 'Save prompt'}
              </button>
            </div>
          </div>
        )}
      </Group>
    </Panel>
  )
}
