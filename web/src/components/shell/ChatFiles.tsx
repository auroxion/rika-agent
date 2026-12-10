import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { listStaged, removeStaged, type StagedAttachment } from '../../lib/bridge/attachments'
import { formatBytes } from '../../lib/format'
import { Icon } from '../common/Icon'

interface WorkspaceChange {
  id: string
  path: string
  state: string
  before_bytes: number | null
  after_bytes: number
  diff: string
  diff_truncated: boolean
  created_at: string
}

interface Artifact {
  id: string
  label: string
  media_type: string
  size_bytes: number
}

function downloadBase64(name: string, base64: string, mediaType: string): void {
  const binary = atob(base64)
  const bytes = new Uint8Array(binary.length)
  for (let index = 0; index < binary.length; index += 1) bytes[index] = binary.charCodeAt(index)
  const url = URL.createObjectURL(new Blob([bytes], { type: mediaType || 'application/octet-stream' }))
  const link = document.createElement('a')
  link.href = url
  link.download = name
  link.click()
  URL.revokeObjectURL(url)
}

function delta(change: WorkspaceChange): string {
  if (change.before_bytes === null) return `new · ${formatBytes(change.after_bytes)}`
  return `${formatBytes(change.before_bytes)} to ${formatBytes(change.after_bytes)}`
}

/**
 * What this chat changed on disk and what it produced, from the bridge. A run's
 * file edits and declared artifacts had no surface at all, so a user could not
 * see what the agent touched or undo one change.
 */
export function ChatFiles({ chatId }: { chatId: string }) {
  // Memoised: a fresh object every render would rebuild every callback below
  // and re-run its effect, which turned these panels into a request loop.
  const config = useMemo(() => bridgeConfig(), [])
  const [changes, setChanges] = useState<WorkspaceChange[] | null>(null)
  const [artifacts, setArtifacts] = useState<Artifact[] | null>(null)
  const [open, setOpen] = useState<string | null>(null)
  const [error, setError] = useState<string | undefined>()
  const [busy, setBusy] = useState(false)
  // Image artifacts get a thumbnail: a generated picture is the one artifact a
  // file name and a size cannot describe.
  const [previews, setPreviews] = useState<Record<string, string>>({})
  const [staged, setStaged] = useState<StagedAttachment[]>([])

  const load = useCallback(async () => {
    if (!config) return
    setError(undefined)
    try {
      const [changeBody, artifactBody, stagedItems] = await Promise.all([
        bridgeFetch<{ changes: WorkspaceChange[] }>(config, `/api/conversations/${encodeURIComponent(chatId)}/workspace-changes`),
        bridgeFetch<{ artifacts: Artifact[] }>(config, `/api/artifacts/${encodeURIComponent(chatId)}`),
        listStaged(chatId).catch(() => [] as StagedAttachment[]),
      ])
      setChanges(changeBody.changes)
      setArtifacts(artifactBody.artifacts)
      setStaged(stagedItems)
    } catch (failure) {
      setChanges([])
      setArtifacts([])
      setError(failure instanceof ApiError ? failure.message : 'Could not read this chat\u2019s files.')
    }
  }, [config, chatId])

  useEffect(() => {
    void load()
  }, [load])

  useEffect(() => {
    if (!config) return
    const pictures = (artifacts ?? []).filter((item) => item.media_type.startsWith('image/'))
    const missing = pictures.filter((item) => !previews[item.id])
    if (missing.length === 0) return
    let live = true
    void (async () => {
      for (const artifact of missing) {
        try {
          const body = await bridgeFetch<{ artifact: Artifact; data_base64: string }>(
            config,
            `/api/artifacts/${encodeURIComponent(chatId)}/${encodeURIComponent(artifact.id)}`,
          )
          if (!live) return
          setPreviews((current) => ({ ...current, [artifact.id]: `data:${body.artifact.media_type};base64,${body.data_base64}` }))
        } catch {
          // A thumbnail is a convenience; the download button still works.
        }
      }
    })()
    return () => {
      live = false
    }
  }, [artifacts, chatId, config, previews])

  if (!config) return null

  const revert = async (change: WorkspaceChange) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      await bridgeFetch<unknown>(
        config,
        `/api/conversations/${encodeURIComponent(chatId)}/workspace-changes/${encodeURIComponent(change.id)}/revert`,
        { method: 'POST' },
      )
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The change could not be reverted.')
    } finally {
      setBusy(false)
    }
  }

  const download = async (artifact: Artifact) => {
    if (!config) return
    setBusy(true)
    setError(undefined)
    try {
      const body = await bridgeFetch<{ artifact: Artifact; data_base64: string }>(
        config,
        `/api/artifacts/${encodeURIComponent(chatId)}/${encodeURIComponent(artifact.id)}`,
      )
      downloadBase64(body.artifact.label, body.data_base64, body.artifact.media_type)
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'That artifact could not be read.')
    } finally {
      setBusy(false)
    }
  }

  const empty = (changes?.length ?? 0) === 0 && (artifacts?.length ?? 0) === 0 && staged.length === 0

  return (
    <>
      <h3 className="inspector-sub">Files</h3>
      {error && <p className="field-error">{error}</p>}
      {empty && <p className="muted desc">This chat has not changed or produced any files yet.</p>}

      {staged.length > 0 && (
        <>
          <h4 className="inspector-sub">Attached to this chat</h4>
          <ul className="chat-files">
            {staged.map((item) => (
              <li key={item.id}>
                <div className="chat-file-row">
                  <span className="mono chat-file-name">
                    <Icon name={item.directory_entries.length ? 'folder' : 'file'} size={14} /> {item.label}
                  </span>
                  <span className="chat-file-meta muted">
                    {item.directory_entries.length ? `${item.directory_entries.length} entries` : formatBytes(item.size_bytes)}
                  </span>
                </div>
                <div className="chat-file-actions">
                  <span className="muted desc">Goes with your next message</span>
                  <button
                    type="button"
                    className="btn btn-sm"
                    disabled={busy}
                    onClick={() => {
                      setBusy(true)
                      void removeStaged(chatId, item.id)
                        .then(() => load())
                        .catch((failure: unknown) => setError(failure instanceof ApiError ? failure.message : 'That attachment could not be removed.'))
                        .finally(() => setBusy(false))
                    }}
                  >
                    Remove
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}

      {(changes?.length ?? 0) > 0 && (
        <ul className="chat-files">
          {changes?.map((change) => (
            <li key={change.id}>
              <div className="chat-file-row">
                <button
                  type="button"
                  className="link-btn mono chat-file-name"
                  onClick={() => setOpen(open === change.id ? null : change.id)}
                  aria-expanded={open === change.id}
                >
                  {change.path}
                </button>
                <span className="chat-file-meta muted">{delta(change)}</span>
              </div>
              <div className="chat-file-actions">
                <span className="muted desc">{change.state}</span>
                {change.state !== 'reverted' && (
                  <button type="button" className="btn btn-sm" onClick={() => void revert(change)} disabled={busy}>
                    Revert
                  </button>
                )}
              </div>
              {open === change.id && change.diff && (
                <pre className="chat-file-diff mono">
                  {change.diff}
                  {change.diff_truncated ? '\n… diff truncated' : ''}
                </pre>
              )}
            </li>
          ))}
        </ul>
      )}

      {(artifacts?.length ?? 0) > 0 && (
        <>
          <h3 className="inspector-sub">Artifacts</h3>
          <ul className="chat-files">
            {artifacts?.map((artifact) => (
              <li key={artifact.id}>
                {previews[artifact.id] && (
                  <img className="chat-file-preview" src={previews[artifact.id]} alt={artifact.label} />
                )}
                <div className="chat-file-row">
                  <span className="mono chat-file-name">{artifact.label}</span>
                  <span className="chat-file-meta muted">{formatBytes(artifact.size_bytes)}</span>
                </div>
                <div className="chat-file-actions">
                  <button type="button" className="btn btn-sm" onClick={() => void download(artifact)} disabled={busy}>
                    <Icon name="download" size={14} /> Download
                  </button>
                </div>
              </li>
            ))}
          </ul>
        </>
      )}
    </>
  )
}
