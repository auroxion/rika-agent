import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { useBridgeSettings } from '../../lib/bridge/settings'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row, Select, Switch } from './controls'

/**
 * The bridge keeps durable memory: nodes a run proposed and nodes the user wrote,
 * each with a consent state. Nothing in the web could list, approve, delete or
 * capture one, so a memory the model proposed could never be approved from this
 * interface and the model never got to use it.
 */
interface MemoryNode {
  node_id: string
  path: string
  name?: string
  scope: string
  kind: string
  revision: number
  deleted?: boolean
  consent_state: string
  children?: MemoryNode[]
}

interface MemoryRecall {
  node_id: string
  path: string
  scope: string
  kind: string
  content: string
  consent_state: string
  revision: number
  provenance?: string
  updated_at: string
}

interface MemoryBody {
  query: string
  write_enabled: boolean
  excerpt_enabled: boolean
  results: MemoryRecall[]
  tree: MemoryNode[]
}

function flatten(nodes: MemoryNode[], depth = 0): Array<MemoryNode & { depth: number }> {
  const out: Array<MemoryNode & { depth: number }> = []
  for (const node of nodes) {
    out.push({ ...node, depth })
    if (node.children?.length) out.push(...flatten(node.children, depth + 1))
  }
  return out
}

/**
 * The virtual root each scope writes into. The memory service refuses a scope it
 * does not know and a path outside its root, so the panel offers the scopes that
 * exist and resolves the path against the root instead of sending whatever was
 * typed. Before this, the scope field was free text defaulting to "global", which
 * the service rejects, so no note written here was ever saved.
 */
const SCOPE_ROOTS: Array<{ prefix: string; root: string }> = [
  { prefix: 'workspace:', root: '/workspaces/' },
  { prefix: 'chat:', root: '/chats/' },
  { prefix: 'skill:', root: '/skills/' },
  { prefix: 'connection:', root: '/connections/' },
  { prefix: 'task:', root: '/tasks/' },
]

function scopeRoot(scope: string): string {
  if (scope === 'profile') return '/profile'
  for (const entry of SCOPE_ROOTS) {
    if (scope.startsWith(entry.prefix)) return entry.root + scope.slice(entry.prefix.length)
  }
  return ''
}

function fullMemoryPath(scope: string, path: string): string {
  const root = scopeRoot(scope)
  const trimmed = path.trim().replace(/^\/+/, '').replace(/\/+$/, '')
  if (!root || !trimmed) return ''
  return `${root}/${trimmed}`
}

interface Revision {
  revision_id: string
  revision: number
  content: string
  author: string | null
  created_at: string
}

/** Every saved version of one note, since the panel could restore an archived
 *  node but never show what a note used to say. */
function NodeHistory({ nodeId }: { nodeId: string }) {
  const config = bridgeConfig()
  const [revisions, setRevisions] = useState<Revision[] | null>(null)
  const [error, setError] = useState('')

  useEffect(() => {
    if (!config) return
    let live = true
    bridgeFetch<{ revisions: Revision[] }>(config, `/api/memory/${encodeURIComponent(nodeId)}/history`)
      .then((body) => { if (live) setRevisions(body.revisions ?? []) })
      .catch((failure) => { if (live) setError(failure instanceof ApiError ? failure.message : 'The history could not be read.') })
    return () => { live = false }
  }, [config, nodeId])

  return (
    <div className="memory-history">
      {error && <p className="field-error">{error}</p>}
      {!error && !revisions && <p className="field-hint">Reading the saved versions.</p>}
      {revisions && revisions.length === 0 && <p className="field-hint">No saved versions yet.</p>}
      {revisions && revisions.length > 0 && (
        <ol className="plainlist">
          {revisions.map((revision) => (
            <li key={revision.revision_id} className="memory-revision">
              <p className="field-hint">
                v{revision.revision} · {new Date(revision.created_at).toLocaleString()}
                {revision.author ? ` · ${revision.author}` : ''}
              </p>
              <p className="memory-revision-text">{revision.content}</p>
            </li>
          ))}
        </ol>
      )}
    </div>
  )
}

export function BridgeMemorySection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [body, setBody] = useState<MemoryBody | null>(null)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [error, setError] = useState<string | undefined>()
  const [busy, setBusy] = useState<string | null>(null)
  const [path, setPath] = useState('notes/setup.md')
  const [scope, setScope] = useState('profile')
  const [note, setNote] = useState('')
  const [historyFor, setHistoryFor] = useState<string | null>(null)
  const prefs = useBridgeSettings(['memory.write_enabled', 'memory.excerpt_enabled'])

  const load = useCallback(
    async (term = '') => {
      if (!config) return
      setStatus('loading')
      setError(undefined)
      try {
        const suffix = term.trim() ? `?q=${encodeURIComponent(term.trim())}` : ''
        const next = await bridgeFetch<MemoryBody>(config, `/api/memory${suffix}`)
        setBody(next)
        setStatus('ready')
      } catch (failure) {
        setStatus('error')
        setError(failure instanceof ApiError ? failure.message : 'The bridge did not answer.')
      }
    },
    [config],
  )

  useEffect(() => {
    void load()
  }, [load])

  const act = useCallback(
    async (label: string, path: string, init: RequestInit, refresh = '') => {
      if (!config) return
      setBusy(label)
      setError(undefined)
      try {
        await bridgeFetch<unknown>(config, path, init)
        await load(refresh)
      } catch (failure) {
        setError(failure instanceof ApiError ? failure.message : 'That change did not go through.')
      } finally {
        setBusy(null)
      }
    },
    [config, load],
  )

  const capture = async (event: FormEvent) => {
    event.preventDefault()
    const resolved = fullMemoryPath(scope, path)
    if (!config || !note.trim() || !resolved) return
    setBusy('capture')
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, '/api/memory', {
        method: 'POST',
        body: JSON.stringify({ path: resolved, scope, content: note.trim(), kind: 'note' }),
      })
      setNote('')
      await load(query)
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The note was not saved.')
    } finally {
      setBusy(null)
    }
  }

  if (!config) {
    return (
      <Panel title="Memory" intro="Durable memory belongs to the Aira runtime.">
        <Notice>Memory is kept by the Aira runtime, which is not connected. Nothing can be read or written here until it is.</Notice>
      </Panel>
    )
  }

  const nodes = body ? flatten(body.tree) : []
  const results = body?.results ?? []
  // The scopes that can be written are the profile plus whatever this bridge
  // already keeps, so the picker never offers a scope the service would refuse.
  const scopeOptions = useMemo(() => {
    const seen: string[] = ['profile']
    for (const node of nodes) {
      if (node.scope && !seen.includes(node.scope)) seen.push(node.scope)
    }
    return seen.map((value) => ({
      value,
      label: value === 'profile' ? 'Profile (every chat)' : value.replace(':', ' ').replace(/^./, (c) => c.toUpperCase()),
    }))
  }, [nodes])
  // Both switches are runtime preferences the memory API reads back on every
  // call. Reading them from the settings snapshot as well means the panel turns
  // its own write controls on the moment the switch moves, instead of asking the
  // reader to reload the page to find out whether it worked.
  const writeEnabled = prefs.status === 'ready' ? prefs.values['memory.write_enabled'] === true : (body?.write_enabled ?? false)
  const excerptEnabled =
    prefs.status === 'ready' ? prefs.values['memory.excerpt_enabled'] === true : (body?.excerpt_enabled ?? false)

  return (
    <Panel
      title="Memory"
      intro="What Aira keeps between conversations. A proposed node stays unused until you approve it."
    >
      {error && <Notice tone="warn">{error}</Notice>}

      <Group title="What Aira may keep">
        <Row
          title="Let Aira save memories"
          hint="Off by default. While it is off the model cannot store anything, and a note written here is refused."
        >
          <Switch
            label="Let Aira save memories"
            checked={writeEnabled}
            disabled={prefs.status !== 'ready'}
            onChange={(v) => void prefs.save({ 'memory.write_enabled': v })}
          />
        </Row>
        <Row
          title="Include memories in new chats"
          hint="A short, size-limited excerpt of saved memories at the start of a chat. Separate from saving, so a stored memory stays out of prompts until you allow it here."
        >
          <Switch
            label="Include memories in new chats"
            checked={excerptEnabled}
            disabled={prefs.status !== 'ready'}
            onChange={(v) => void prefs.save({ 'memory.excerpt_enabled': v })}
          />
        </Row>
        {prefs.error && <Notice tone="warn">{prefs.error}</Notice>}
      </Group>

      <Group title="Search">
        <Row title="Find a memory" hint="Search the full text of every node, or leave it empty to list them all.">
          <input
            className="input"
            type="search"
            aria-label="Search memory"
            placeholder="Search memory"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === 'Enter') void load(query)
            }}
          />
        </Row>
        <div className="row-actions">
          <button type="button" className="btn btn-sm" onClick={() => void load(query)} disabled={status === 'loading'}>
            Search
          </button>
          {query && (
            <button
              type="button"
              className="btn btn-sm"
              onClick={() => {
                setQuery('')
                void load('')
              }}
            >
              Clear
            </button>
          )}
        </div>
      </Group>

      {status === 'error' && <Notice tone="warn">{error ?? 'Memory could not be read.'}</Notice>}

      {results.length > 0 && (
        <Group title={`Matches (${results.length})`}>
          <ul className="plainlist">
            {results.map((hit) => (
              <li key={hit.node_id} className="setting-row">
                <div className="setting-text">
                  <p className="setting-title mono">{hit.path}</p>
                  <p className="setting-hint desc">{hit.content}</p>
                  <p className="field-hint">
                    {hit.scope} · {hit.kind} · {hit.consent_state}
                    {hit.provenance ? ` · ${hit.provenance}` : ''}
                  </p>
                </div>
                <div className="row-actions">
                  {hit.consent_state === 'proposed' && (
                    <button
                      type="button"
                      className="btn btn-sm btn-primary"
                      disabled={busy === hit.node_id}
                      onClick={() => void act(hit.node_id, `/api/memory/${encodeURIComponent(hit.node_id)}/approve`, { method: 'POST' }, query)}
                    >
                      Approve
                    </button>
                  )}
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={!writeEnabled || busy === hit.node_id}
                    onClick={() => void act(hit.node_id, `/api/memory/${encodeURIComponent(hit.node_id)}`, { method: 'DELETE' }, query)}
                  >
                    Delete
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </Group>
      )}

      {!query.trim() && (
        <Group title={`Stored (${nodes.length})`}>
          {nodes.length === 0 ? (
            <EmptyState title="Nothing stored yet" body="Memory fills up as you use Aira, or you can write a note below." />
          ) : (
            <ul className="plainlist">
              {nodes.map((node) => (
                <li key={node.node_id} className="setting-row" style={{ paddingLeft: `${node.depth * 16}px` }}>
                  <div className="setting-text">
                    <p className="setting-title mono">{node.path}</p>
                    <p className="field-hint">
                      {node.scope} · {node.kind} · {node.deleted ? 'archived' : node.consent_state}
                    </p>
                  </div>
                  <div className="row-actions">
                    {!node.deleted && (
                      <button
                        type="button"
                        className="btn btn-sm"
                        onClick={() => setHistoryFor(historyFor === node.node_id ? null : node.node_id)}
                      >
                        {historyFor === node.node_id ? 'Hide history' : 'History'}
                      </button>
                    )}
                    {!node.deleted && node.consent_state === 'proposed' && (
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={busy === node.node_id}
                        onClick={() => void act(node.node_id, `/api/memory/${encodeURIComponent(node.node_id)}/approve`, { method: 'POST' })}
                      >
                        Approve
                      </button>
                    )}
                    {node.deleted ? (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy === node.node_id}
                        onClick={() => void act(node.node_id, `/api/memory/${encodeURIComponent(node.node_id)}/restore`, { method: 'POST' })}
                      >
                        Restore
                      </button>
                    ) : (
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={!writeEnabled || busy === node.node_id}
                        onClick={() => void act(node.node_id, `/api/memory/${encodeURIComponent(node.node_id)}`, { method: 'DELETE' })}
                      >
                        Delete
                      </button>
                    )}
                  </div>
                  {historyFor === node.node_id && <NodeHistory nodeId={node.node_id} />}
                </li>
              ))}
            </ul>
          )}
        </Group>
      )}

      <Group title="Write a note">
        {!writeEnabled && (
          <Notice tone="warn">
            Memory writes are off, so a new note cannot be saved. Turn on "Let Aira save memories" above to write one.
          </Notice>
        )}
        <form onSubmit={capture}>
          <Row
            title="Scope"
            hint="Profile memory is available to every chat. The other scopes keep a note with one workspace, chat, skill, connection or task."
          >
            <Select
              label="Memory scope"
              value={scope}
              options={scopeOptions}
              onChange={(next) => setScope(next)}
            />
          </Row>
          <Row title="Path" hint="Where the note lives inside that scope, such as notes/project-setup." stacked>
            <input className="input mono" aria-label="Memory path" value={path} onChange={(event) => setPath(event.target.value)} />
          </Row>
          <Row title="Saved as" stacked>
            <p className="field-hint mono">{fullMemoryPath(scope, path) || 'Enter a path to see where it will be saved.'}</p>
          </Row>
          <Row title="Note" stacked>
            <textarea className="input" rows={4} aria-label="Memory note" value={note} onChange={(event) => setNote(event.target.value)} />
          </Row>
          <div className="row-actions">
            <button
              type="submit"
              className="btn btn-sm btn-primary"
              disabled={!writeEnabled || busy === 'capture' || !note.trim() || !fullMemoryPath(scope, path)}
            >
              Save note
            </button>
          </div>
        </form>
      </Group>
    </Panel>
  )
}
