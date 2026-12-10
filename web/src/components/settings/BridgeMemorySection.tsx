import { useCallback, useEffect, useMemo, useState, type FormEvent } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row } from './controls'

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

export function BridgeMemorySection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [body, setBody] = useState<MemoryBody | null>(null)
  const [query, setQuery] = useState('')
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [error, setError] = useState<string | undefined>()
  const [busy, setBusy] = useState<string | null>(null)
  const [path, setPath] = useState('notes/')
  const [scope, setScope] = useState('global')
  const [note, setNote] = useState('')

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
    if (!config || !note.trim() || !path.trim()) return
    setBusy('capture')
    setError(undefined)
    try {
      await bridgeFetch<unknown>(config, '/api/memory', {
        method: 'POST',
        body: JSON.stringify({ path: path.trim(), scope, content: note.trim(), kind: 'note' }),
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
        <Notice>Connect this page to a running Aira bridge to read or change memory. Without one, this tab is showing the offline demo.</Notice>
      </Panel>
    )
  }

  const nodes = body ? flatten(body.tree) : []
  const results = body?.results ?? []
  const writeEnabled = body?.write_enabled ?? false

  return (
    <Panel
      title="Memory"
      intro="What Aira keeps between conversations. A proposed node stays unused until you approve it."
    >
      {error && <Notice tone="warn">{error}</Notice>}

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
                  {hit.consent_state !== 'approved' && (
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
                    {!node.deleted && node.consent_state !== 'approved' && (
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
                </li>
              ))}
            </ul>
          )}
        </Group>
      )}

      <Group title="Write a note">
        {!writeEnabled && <Notice tone="warn">Memory writes are switched off in the bridge's local preferences, so a new note cannot be saved.</Notice>}
        <form onSubmit={capture}>
          <Row title="Path" hint="Where the note lives, such as notes/project-setup." stacked>
            <input className="input mono" aria-label="Memory path" value={path} onChange={(event) => setPath(event.target.value)} />
          </Row>
          <Row title="Scope" hint="Global notes are available to every chat; a project scope keeps them to that project." stacked>
            <input className="input mono" aria-label="Memory scope" value={scope} onChange={(event) => setScope(event.target.value)} />
          </Row>
          <Row title="Note" stacked>
            <textarea className="input" rows={4} aria-label="Memory note" value={note} onChange={(event) => setNote(event.target.value)} />
          </Row>
          <div className="row-actions">
            <button type="submit" className="btn btn-sm btn-primary" disabled={!writeEnabled || busy === 'capture' || !note.trim() || !path.trim()}>
              Save note
            </button>
          </div>
        </form>
      </Group>
    </Panel>
  )
}
