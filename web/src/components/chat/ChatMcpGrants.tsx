import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'

/**
 * The MCP tool decisions in force for this chat, and the way to take one back.
 *
 * A destructive MCP tool is granted, denied or revoked per chat with an expiry.
 * Nothing listed what had been decided, and nothing could undo it: a grant made
 * in the moment stayed in force with no way to withdraw it from the app.
 *
 * The bridge keeps every decision as a row and reads the newest one per tool, so
 * this collapses the list the same way and shows only what is in force. Revoking
 * writes a revoke decision, which is what makes the tool refused again.
 */
interface Grant {
  approval_id: string
  capability: string
  tool: string
  decision: string
  expires_at: string | null
  created_at: string
}

export function ChatMcpGrants({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const [grants, setGrants] = useState<Grant[] | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string>()

  const load = useCallback(async () => {
    if (!config) return
    try {
      const body = await bridgeFetch<{ approvals: Grant[] }>(
        config,
        `/api/conversations/${encodeURIComponent(chatId)}/mcp-approvals`,
      )
      setGrants(body.approvals ?? [])
    } catch (failure) {
      setGrants([])
      setError(failure instanceof ApiError ? failure.message : 'The MCP decisions could not be read.')
    }
  }, [config, chatId])

  useEffect(() => {
    void load()
  }, [load])

  const inForce = useMemo(() => {
    const newest = new Map<string, Grant>()
    for (const grant of grants ?? []) newest.set(`${grant.capability}|${grant.tool}`, grant)
    return [...newest.values()].filter((grant) => grant.decision !== 'revoke')
  }, [grants])

  if (!config || inForce.length === 0) return null

  const revoke = async (grant: Grant) => {
    setBusy(grant.approval_id)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, '/api/mcp/approvals', {
        method: 'POST',
        body: JSON.stringify({
          chat_id: chatId,
          server_id: grant.capability.replace(/^mcp:/, ''),
          tool: grant.tool,
          decision: 'revoke',
        }),
      })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'That grant could not be revoked.')
    } finally {
      setBusy(null)
    }
  }

  return (
    <>
      <h3 className="inspector-sub">MCP tools</h3>
      <ul className="policy-list">
        {inForce.map((grant) => (
          <li key={grant.approval_id} className="policy-row">
            <span className="policy-name mono">{grant.tool}</span>
            <span className="tool-meta muted">
              {grant.capability.replace(/^mcp:/, '')} · {grant.decision}
              {grant.expires_at ? ` · until ${new Date(grant.expires_at).toLocaleString()}` : ' · no expiry'}
            </span>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy !== null}
              onClick={() => void revoke(grant)}
            >
              {busy === grant.approval_id ? 'Revoking…' : 'Revoke'}
            </button>
          </li>
        ))}
      </ul>
      {error && <p className="muted desc" role="status">{error}</p>}
    </>
  )
}
