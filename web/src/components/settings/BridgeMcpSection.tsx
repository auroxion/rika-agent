import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row } from './controls'

/**
 * MCP servers are registered with the bridge, which starts them, discovers their
 * tools and records the approvals a chat grants per tool. The web's MCP panel
 * wrote to this tab instead, so a server added there never reached the runtime and
 * the tools an agent could actually call were invisible.
 */
interface McpTool {
  name: string
  description?: string
  destructive?: boolean
}

interface McpServer {
  server_id: string
  display_name: string
  transport: string
  endpoint?: string
  state: string
  managed: boolean
  argv: string[]
  disabled_tools: string[]
  tools: McpTool[]
}

export function BridgeMcpSection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [servers, setServers] = useState<McpServer[]>([])
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [error, setError] = useState<string | undefined>()
  const [busy, setBusy] = useState<string | null>(null)
  const [serverId, setServerId] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [argv, setArgv] = useState('')

  const load = useCallback(async () => {
    if (!config) return
    setStatus('loading')
    setError(undefined)
    try {
      const body = await bridgeFetch<{ servers: McpServer[] }>(config, '/api/mcp/servers')
      setServers(body.servers ?? [])
      setStatus('ready')
    } catch (failure) {
      setStatus('error')
      setError(failure instanceof ApiError ? failure.message : 'The bridge did not answer.')
    }
  }, [config])

  useEffect(() => {
    void load()
  }, [load])

  const add = async (event: FormEvent) => {
    event.preventDefault()
    if (!config || !serverId.trim() || !argv.trim()) return
    setBusy('add')
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, '/api/mcp/servers', {
        method: 'POST',
        body: JSON.stringify({
          server_id: serverId.trim(),
          display_name: displayName.trim() || serverId.trim(),
          argv: argv.trim().split(/\s+/),
        }),
      })
      setServerId('')
      setDisplayName('')
      setArgv('')
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The server was not added.')
    } finally {
      setBusy(null)
    }
  }

  const remove = async (id: string) => {
    if (!config) return
    setBusy(id)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, `/api/mcp/servers/${encodeURIComponent(id)}`, { method: 'DELETE' })
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The server was not removed.')
    } finally {
      setBusy(null)
    }
  }

  if (!config) {
    return (
      <Panel title="MCP servers" intro="Model Context Protocol servers run inside the Aira runtime.">
        <Notice>Connect this page to a running Aira bridge to manage MCP servers. Without one, this tab is showing the offline demo.</Notice>
      </Panel>
    )
  }

  return (
    <Panel
      title="MCP servers"
      intro="Servers the runtime has started, with the tools each one exposes. A destructive tool still needs an approval in the chat that uses it."
    >
      {error && <Notice tone="warn">{error}</Notice>}

      <Group title={`Registered (${servers.length})`}>
        {status === 'loading' && <p className="muted desc">Reading the runtime's servers.</p>}
        {status === 'ready' && servers.length === 0 && (
          <EmptyState title="No servers yet" body="Add a stdio server below and its tools become available to a chat." />
        )}
        {servers.length > 0 && (
          <ul className="plainlist">
            {servers.map((server) => (
              <li key={server.server_id} className="setting-row">
                <div className="setting-text">
                  <p className="setting-title">
                    {server.display_name} <span className="mono muted">{server.server_id}</span>
                  </p>
                  <p className="setting-hint desc">
                    {server.transport}
                    {server.endpoint ? ` · ${server.endpoint}` : ''} · {server.state} ·{' '}
                    {server.tools.length === 1 ? '1 tool' : `${server.tools.length} tools`}
                  </p>
                  {server.tools.length > 0 && (
                    <p className="field-hint mono">
                      {server.tools
                        .map((tool) => (server.disabled_tools.includes(tool.name) ? `${tool.name} (off)` : tool.name))
                        .join(', ')}
                    </p>
                  )}
                  {server.argv.length > 0 && <p className="field-hint mono">{server.argv.join(' ')}</p>}
                </div>
                <div className="row-actions">
                  <button type="button" className="btn btn-sm" disabled={!server.managed || busy === server.server_id} onClick={() => void remove(server.server_id)}>
                    Remove
                  </button>
                </div>
              </li>
            ))}
          </ul>
        )}
      </Group>

      <Group title="Add a server">
        <form onSubmit={add}>
          <Row title="Server id" hint="Letters, digits, dot, dash, colon or underscore." stacked>
            <input className="input mono" aria-label="Server id" value={serverId} onChange={(event) => setServerId(event.target.value)} />
          </Row>
          <Row title="Display name" stacked>
            <input className="input" aria-label="Display name" value={displayName} onChange={(event) => setDisplayName(event.target.value)} />
          </Row>
          <Row title="Command" hint="The command that starts the server, such as npx -y @modelcontextprotocol/server-filesystem /tmp." stacked>
            <input className="input mono" aria-label="Command" value={argv} onChange={(event) => setArgv(event.target.value)} />
          </Row>
          <div className="row-actions">
            <button type="submit" className="btn btn-sm btn-primary" disabled={busy === 'add' || !serverId.trim() || !argv.trim()}>
              Add server
            </button>
          </div>
        </form>
      </Group>
    </Panel>
  )
}
