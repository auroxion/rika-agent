import { useState, type FormEvent } from 'react'
import { api } from '../../lib/api'
import { newId } from '../../lib/id'
import { probeMcpServer, validateMcpUrl } from '../../lib/settings/mcp'
import { ProviderError } from '../../lib/settings/providers'
import type { McpServer } from '../../lib/settings/schema'
import { useSettings } from '../../lib/store/settings'
import { reportError, useUi } from '../../lib/store/ui'
import { ConfirmDialog } from '../common/ConfirmDialog'
import { EmptyState } from '../common/States'
import { Icon } from '../common/Icon'
import { Group, Notice, Panel, Switch } from './controls'
import { SecretField } from './SecretField'

const secretId = (serverId: string) => `mcp:${serverId}`
const MAX_SERVERS = 30

function ServerRow({ server }: { server: McpServer }) {
  const servers = useSettings((s) => s.tools.mcp.servers)
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const toast = useUi((s) => s.toast)
  const [open, setOpen] = useState(false)
  const [testing, setTesting] = useState(false)
  const [confirm, setConfirm] = useState(false)

  const update = (change: Partial<McpServer>) =>
    patch('tools', { ...tools, mcp: { servers: servers.map((s) => (s.id === server.id ? { ...s, ...change } : s)) } })

  const test = async () => {
    setTesting(true)
    try {
      const token = await api.secrets.get(secretId(server.id))
      const result = await probeMcpServer(server.url, server.authHeader, token)
      toast(`${result.name} ${result.version} answered${result.toolCount === null ? '.' : ` with ${result.toolCount} ${result.toolCount === 1 ? 'tool' : 'tools'}.`}`)
    } catch (error) {
      if (error instanceof ProviderError) toast(`${server.name}: ${error.message}`, 'error')
      else reportError(error)
    } finally {
      setTesting(false)
    }
  }

  const remove = async () => {
    await api.secrets.remove(secretId(server.id))
    patch('tools', { ...tools, mcp: { servers: servers.filter((s) => s.id !== server.id) } })
  }

  return (
    <li className="provider" data-open={open}>
      <div className="provider-head provider-head-row">
        <button type="button" className="provider-toggle" aria-expanded={open} onClick={() => setOpen((v) => !v)}>
          <span className="provider-name">{server.name}</span>
          <span className="muted provider-meta mono">{server.url}</span>
          <Icon name="chevronDown" size={16} className="provider-chevron" />
        </button>
        <Switch label={`Use ${server.name}`} checked={server.enabled} onChange={(v) => update({ enabled: v })} />
      </div>
      {open && (
        <div className="provider-body">
          <div className="field">
            <label htmlFor={`mcp-header-${server.id}`}>Token header</label>
            <input id={`mcp-header-${server.id}`} className="input mono" maxLength={60} value={server.authHeader} onChange={(e) => update({ authHeader: e.target.value })} />
            <p className="field-hint">A bearer prefix is added automatically for the Authorization header.</p>
          </div>
          <div className="field">
            <span className="field-label">Token</span>
            <SecretField secretId={secretId(server.id)} label="Token for this server" hint="Optional. Leave empty for servers that need no sign in." />
          </div>
          <div className="provider-foot">
            <button type="button" className="btn btn-sm" disabled={testing} onClick={() => void test()}>{testing ? 'Connecting' : 'Test connection'}</button>
            <button type="button" className="btn btn-sm btn-danger" onClick={() => setConfirm(true)}><Icon name="trash" size={14} /> Remove</button>
          </div>
        </div>
      )}
      <ConfirmDialog open={confirm} title={`Remove ${server.name}?`} body="Its token is deleted from this browser." confirmLabel="Remove server" onCancel={() => setConfirm(false)} onConfirm={() => { setConfirm(false); void remove().catch(reportError) }} />
    </li>
  )
}

function AddServer() {
  const servers = useSettings((s) => s.tools.mcp.servers)
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const [name, setName] = useState('')
  const [url, setUrl] = useState('')
  const [errors, setErrors] = useState<{ name?: string; url?: string }>({})

  const submit = (event: FormEvent) => {
    event.preventDefault()
    const next: { name?: string; url?: string } = {}
    if (!name.trim()) next.name = 'Give this server a name.'
    const urlError = validateMcpUrl(url)
    if (urlError) next.url = urlError
    if (servers.length >= MAX_SERVERS) next.name = `You can add up to ${MAX_SERVERS} servers.`
    if (servers.some((s) => s.url === url.trim())) next.url = 'This server is already in the list.'
    setErrors(next)
    if (next.name || next.url) return
    patch('tools', { ...tools, mcp: { servers: [...servers, { id: newId('mcp'), name: name.trim().slice(0, 60), url: url.trim(), enabled: true, authHeader: 'Authorization' }] } })
    setName('')
    setUrl('')
  }

  return (
    <form className="keyform keyform-inline" onSubmit={submit} noValidate>
      <div className="field">
        <label htmlFor="mcp-name">Name</label>
        <input id="mcp-name" className="input" maxLength={60} value={name} aria-invalid={errors.name ? 'true' : undefined} onChange={(e) => setName(e.target.value)} />
        {errors.name && <p className="field-error" role="alert">{errors.name}</p>}
      </div>
      <div className="field">
        <label htmlFor="mcp-url">Server URL</label>
        <input id="mcp-url" className="input mono" spellCheck={false} placeholder="https://mcp.example.com/mcp" value={url} aria-invalid={errors.url ? 'true' : undefined} onChange={(e) => setUrl(e.target.value)} />
        {errors.url && <p className="field-error" role="alert">{errors.url}</p>}
      </div>
      <button type="submit" className="btn" disabled={!name.trim() || !url.trim()}><Icon name="plus" size={16} /> Add server</button>
    </form>
  )
}

export function McpSection() {
  const servers = useSettings((s) => s.tools.mcp.servers)
  return (
    <Panel title="MCP servers" intro="Connect Model Context Protocol servers to give the assistant extra tools.">
      <Notice>A browser can only reach servers over HTTP. Servers that run as local commands need to be exposed through an HTTP bridge first. Tools from a server run with whatever access its token grants, so connect only servers you trust.</Notice>
      <Group title="Servers">
        {servers.length === 0
          ? <EmptyState icon="server" title="No servers connected" body="Add one below. You can test the connection before using it." />
          : <ul className="providers">{servers.map((s) => <ServerRow key={s.id} server={s} />)}</ul>}
      </Group>
      <Group title="Add a server"><AddServer /></Group>
    </Panel>
  )
}
