import { useEffect, useMemo, useState } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'

/**
 * The MCP tool decisions recorded for this chat.
 *
 * A destructive MCP tool is granted, denied or revoked per chat with an expiry,
 * and nothing listed what had been decided, so a grant made in the moment was
 * invisible afterwards. Grants are written by POST /api/mcp/approvals; this
 * reads them back.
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

  useEffect(() => {
    if (!config) return
    let live = true
    bridgeFetch<{ approvals: Grant[] }>(config, `/api/conversations/${encodeURIComponent(chatId)}/mcp-approvals`)
      .then((body) => { if (live) setGrants(body.approvals ?? []) })
      .catch(() => { if (live) setGrants([]) })
    return () => { live = false }
  }, [config, chatId])

  if (!config || !grants || grants.length === 0) return null

  return (
    <>
      <h3 className="inspector-sub">MCP grants</h3>
      <ul className="policy-list">
        {grants.map((grant) => (
          <li key={grant.approval_id} className="policy-row">
            <span className="policy-name mono">{grant.tool}</span>
            <span className="tool-meta muted">
              {grant.capability.replace(/^mcp:/, '')} · {grant.decision}
              {grant.expires_at ? ` · until ${new Date(grant.expires_at).toLocaleString()}` : ' · no expiry'}
            </span>
          </li>
        ))}
      </ul>
    </>
  )
}
