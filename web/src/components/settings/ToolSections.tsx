import { useState } from 'react'
import { validateBaseUrl } from '../../lib/settings/providers'
import type { MachineAccess, SandboxMode, SearchProviderId } from '../../lib/settings/schema'
import { useSettings } from '../../lib/store/settings'
import { Group, Notice, NumberField, Panel, Row, Segmented, Select, Switch, TokenList } from './controls'
import { SecretField } from './SecretField'

export function ConversationSearchSection() {
  const c = useSettings((s) => s.tools.conversationSearch)
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof c>) => patch('tools', { ...tools, conversationSearch: { ...c, ...change } })
  return (
    <Panel title="Conversation search" intro="Lets the assistant look through your earlier chats when a question refers to them.">
      <Group>
        <Row title="Search past conversations" hint="Only text stored in this browser is searched.">
          <Switch label="Search past conversations" checked={c.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Where to look" disabled={!c.enabled}>
          <Segmented label="Search scope" disabled={!c.enabled} value={c.scope} options={[{ value: 'current', label: 'This chat' }, { value: 'project', label: 'This project' }, { value: 'all', label: 'Everything' }]} onChange={(v) => set({ scope: v })} />
        </Row>
        <Row title="Results per search" hint="More results give more context and use more tokens." disabled={!c.enabled}>
          <NumberField label="Results per search" min={1} max={20} disabled={!c.enabled} value={c.maxResults} onChange={(v) => set({ maxResults: v ?? 5 })} />
        </Row>
      </Group>
    </Panel>
  )
}

const MODES: Array<{ value: SandboxMode; label: string }> = [
  { value: 'off', label: 'Off' },
  { value: 'ask', label: 'Ask each time' },
  { value: 'allowlist', label: 'Allow listed commands' },
]

const ACCESS: Array<{ value: MachineAccess; label: string }> = [
  { value: 'none', label: 'None' },
  { value: 'read', label: 'Read only' },
  { value: 'readwrite', label: 'Read and write' },
]

export function SandboxSection() {
  const sb = useSettings((s) => s.tools.sandbox)
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof sb>) => patch('tools', { ...tools, sandbox: { ...sb, ...change } })
  const [endpoint, setEndpoint] = useState<string | null>(null)
  const [endpointError, setEndpointError] = useState<string | null>(null)
  const off = sb.mode === 'off'

  const commitEndpoint = () => {
    if (endpoint === null) return
    const value = endpoint.trim()
    const problem = value ? validateBaseUrl(value) : null
    setEndpointError(problem)
    if (!problem) { set({ endpoint: value.replace(/\/+$/, '') }); setEndpoint(null) }
  }

  return (
    <Panel title="Sandbox" intro="Controls whether the assistant can run shell commands and touch files, and how tightly that is fenced in.">
      <Notice tone="warn">Commands never run inside this web page. They run on the sandbox service at the endpoint below, so the limits here only protect you when that service enforces them.</Notice>
      <Group title="Command execution">
        <Row title="Shell commands" hint="Off means the assistant cannot run anything.">
          <Segmented label="Shell commands" value={sb.mode} options={MODES} onChange={(v) => set({ mode: v })} />
        </Row>
        {sb.mode === 'allowlist' && (
          <Row title="Allowed commands" hint="Only the program names listed here can run. Anything else is refused." stacked>
            <TokenList label="allowed commands" values={sb.allowlist} max={60} maxLength={40} pattern={/^[\w./+-]+$/} patternHint="Use a program name such as git or python3, with no spaces or options." placeholder="git" onChange={(v) => set({ allowlist: v })} />
          </Row>
        )}
        <Row title="Machine access" hint="Which files on the sandbox host the assistant can reach." disabled={off}>
          <Segmented label="Machine access" disabled={off} value={sb.machineAccess} options={ACCESS} onChange={(v) => set({ machineAccess: v })} />
        </Row>
        <Row title="Network access" hint="Lets commands reach the internet. Leave off unless a task needs it." disabled={off}>
          <Switch label="Network access" disabled={off} checked={sb.network} onChange={(v) => set({ network: v })} />
        </Row>
        {!off && (sb.machineAccess === 'readwrite' || sb.network) && (
          <Notice tone="warn">{sb.machineAccess === 'readwrite' && sb.network ? 'Write access together with network access lets a command change files and send them elsewhere.' : sb.machineAccess === 'readwrite' ? 'Commands can change or delete files in the working directory.' : 'Commands can send data to any address.'}</Notice>
        )}
      </Group>

      <Group title="Limits">
        <Row title="Time limit" hint="A command is stopped after this long." disabled={off}>
          <NumberField label="Time limit" min={1} max={600} suffix="seconds" disabled={off} value={sb.timeoutSec} onChange={(v) => set({ timeoutSec: v ?? 30 })} />
        </Row>
        <Row title="Memory limit" disabled={off}>
          <NumberField label="Memory limit" min={64} max={16384} step={64} suffix="MB" disabled={off} value={sb.memoryMb} onChange={(v) => set({ memoryMb: v ?? 512 })} />
        </Row>
        <Row title="Working directory" hint="Where commands start." htmlFor="sandbox-dir" disabled={off}>
          <input id="sandbox-dir" className="input mono" maxLength={200} disabled={off} value={sb.workdir} onChange={(e) => set({ workdir: e.target.value })} />
        </Row>
      </Group>

      <Group title="Service">
        <div className="field">
          <label htmlFor="sandbox-endpoint">Sandbox endpoint</label>
          <input id="sandbox-endpoint" className="input mono" spellCheck={false} placeholder="https://sandbox.example.com" disabled={off} aria-invalid={endpointError ? 'true' : undefined} value={endpoint ?? sb.endpoint} onChange={(e) => setEndpoint(e.target.value)} onBlur={commitEndpoint} onKeyDown={(e) => { if (e.key === 'Enter') commitEndpoint() }} />
          {endpointError ? <p className="field-error" role="alert">{endpointError}</p> : <p className="field-hint">https only, or http for localhost.</p>}
        </div>
        <div className="field">
          <span className="field-label">Access token</span>
          <SecretField secretId="sandbox:token" label="Sandbox access token" />
        </div>
      </Group>
    </Panel>
  )
}

const SEARCH_PROVIDERS: Array<{ value: SearchProviderId; label: string }> = [
  { value: 'tavily', label: 'Tavily' },
  { value: 'brave', label: 'Brave Search' },
  { value: 'serper', label: 'Serper (Google)' },
  { value: 'exa', label: 'Exa' },
  { value: 'searxng', label: 'SearXNG (self hosted)' },
]

export function WebSearchSection() {
  const w = useSettings((s) => s.tools.webSearch)
  const tools = useSettings((s) => s.tools)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof w>) => patch('tools', { ...tools, webSearch: { ...w, ...change } })
  const [baseError, setBaseError] = useState<string | null>(null)
  const [base, setBase] = useState<string | null>(null)

  const commitBase = () => {
    if (base === null) return
    const value = base.trim()
    const problem = value ? validateBaseUrl(value) : null
    setBaseError(problem)
    if (!problem) { set({ baseUrl: value.replace(/\/+$/, '') }); setBase(null) }
  }

  return (
    <Panel title="Web search" intro="Lets the assistant look things up and cite what it finds.">
      <Group>
        <Row title="Search the web" hint="When off, answers come only from the model, your files and project memory.">
          <Switch label="Search the web" checked={w.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Search service" htmlFor="search-provider" disabled={!w.enabled}>
          <Select id="search-provider" label="Search service" disabled={!w.enabled} value={w.provider} options={SEARCH_PROVIDERS} onChange={(v) => set({ provider: v })} />
        </Row>
        {w.provider === 'searxng' ? (
          <div className="field">
            <label htmlFor="searx-url">Instance address</label>
            <input id="searx-url" className="input mono" spellCheck={false} placeholder="https://search.example.org" disabled={!w.enabled} aria-invalid={baseError ? 'true' : undefined} value={base ?? w.baseUrl} onChange={(e) => setBase(e.target.value)} onBlur={commitBase} onKeyDown={(e) => { if (e.key === 'Enter') commitBase() }} />
            {baseError && <p className="field-error" role="alert">{baseError}</p>}
          </div>
        ) : (
          <div className="field">
            <span className="field-label">API key for {SEARCH_PROVIDERS.find((p) => p.value === w.provider)?.label}</span>
            <SecretField key={w.provider} secretId={`websearch:${w.provider}`} label={`${w.provider} API key`} />
          </div>
        )}
        <Row title="Results per search" disabled={!w.enabled}>
          <NumberField label="Results per search" min={1} max={10} disabled={!w.enabled} value={w.maxResults} onChange={(v) => set({ maxResults: v ?? 5 })} />
        </Row>
        <Row title="Depth" hint="Advanced reads more of each page where the service supports it." disabled={!w.enabled}>
          <Segmented label="Search depth" disabled={!w.enabled} value={w.depth} options={[{ value: 'basic', label: 'Basic' }, { value: 'advanced', label: 'Advanced' }]} onChange={(v) => set({ depth: v })} />
        </Row>
      </Group>
    </Panel>
  )
}
