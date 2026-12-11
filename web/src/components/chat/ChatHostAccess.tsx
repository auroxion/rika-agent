import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Switch } from '../settings/controls'

/**
 * Whether this chat may use host tools on this computer.
 *
 * Host tools stay unavailable until the user allows them for the chat session
 * (the bridge keeps that consent in memory, so it ends with the session), and
 * nothing in the app could grant it, which left the host tool category dead.
 * Allowing it never widens the allowlist: the bridge still bounds every path,
 * command and byte limit, and it asks before each action.
 */
interface Tool {
  name: string
  category: string
}

export function ChatHostAccess({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const [enabled, setEnabled] = useState<boolean | null>(null)
  const [hostTools, setHostTools] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string>()

  useEffect(() => {
    if (!config) return
    let live = true
    const path = `/api/host-access/${encodeURIComponent(chatId)}`
    Promise.all([
      bridgeFetch<{ host_access_enabled: boolean }>(config, path),
      bridgeFetch<{ tools: Tool[] }>(config, '/api/agent-tools').catch(() => ({ tools: [] as Tool[] })),
    ])
      .then(([access, registry]) => {
        if (!live) return
        setEnabled(access.host_access_enabled)
        setHostTools((registry.tools ?? []).filter((tool) => tool.category === 'host').map((tool) => tool.name))
      })
      .catch((failure) => {
        if (!live) return
        setEnabled(false)
        setError(failure instanceof ApiError ? failure.message : 'Host access could not be read.')
      })
    return () => {
      live = false
    }
  }, [config, chatId])

  if (!config) return null

  const flip = async (next: boolean) => {
    setSaving(true)
    setError(undefined)
    try {
      const body = await bridgeFetch<{ host_access_enabled: boolean }>(config, `/api/host-access/${encodeURIComponent(chatId)}`, {
        method: 'POST',
        body: JSON.stringify({ enabled: next }),
      })
      setEnabled(body.host_access_enabled)
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'That change did not go through.')
    } finally {
      setSaving(false)
    }
  }

  return (
    <>
      <h3 className="inspector-sub">This computer</h3>
      <p className="muted desc">
        {hostTools.length > 0
          ? `${hostTools.length} host tools can read files, write files and run commands here, only after you allow it.`
          : 'Host tools read files, write files and run commands on this computer, only after you allow it.'}
      </p>
      <div className="setting-row">
        <div className="setting-label">
          <span>Allow host access in this chat</span>
        </div>
        <div className="setting-control">
          <Switch
            checked={enabled === true}
            disabled={saving || enabled === null}
            onChange={(next) => void flip(next)}
            label="Allow host access in this chat"
          />
        </div>
      </div>
      <p className="muted desc">
        {enabled
          ? 'Allowed for this session. Aira still asks before each action, and the allowlist bounds every path, command and size. Turning it off ends it now.'
          : 'Off. It ends when the bridge restarts, and turning it on never widens what host tools may touch.'}
      </p>
      {error && <p className="muted desc" role="status">{error}</p>}
    </>
  )
}
