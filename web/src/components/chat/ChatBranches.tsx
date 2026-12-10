import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { formatTime } from '../../lib/format'
import { useThread } from '../../lib/store/thread'
import { useUi } from '../../lib/store/ui'
import { Icon } from '../common/Icon'

/**
 * Reply branches.
 *
 * Editing a message or regenerating a reply leaves the previous reply in the
 * conversation rather than deleting it, and the bridge can switch which one the
 * chat continues from, archive a subtree, and restore it. None of that had a
 * surface in the web, so the only way back to an earlier reply was to fork a new
 * chat and lose the context around it.
 */

interface Branch {
  message_id: string
  role: string
  sequence: number
  created_at: string
  archived: boolean
  is_active: boolean
}

interface BranchesBody {
  branches: Branch[]
  active_parent_message_id: string | null
}

type Action = 'select' | 'archive' | 'restore'

export function ChatBranches({ chatId }: { chatId: string }) {
  // Memoised: a fresh object every render would re-run the effect below forever.
  const config = useMemo(() => bridgeConfig(), [])
  const [branches, setBranches] = useState<Branch[] | null>(null)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const toast = useUi((s) => s.toast)

  const load = useCallback(async () => {
    if (!config) return
    try {
      const body = await bridgeFetch<BranchesBody>(config, `/api/conversations/${encodeURIComponent(chatId)}/branches`)
      setBranches(body.branches)
      setError('')
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge did not return this chat’s branches.')
      setBranches([])
    }
  }, [chatId, config])

  useEffect(() => {
    void load()
  }, [load])

  const act = useCallback(async (branch: Branch, action: Action) => {
    if (!config) return
    setBusy(branch.message_id)
    setError('')
    try {
      await bridgeFetch<unknown>(config, `/api/conversations/${encodeURIComponent(chatId)}/branches/${action}`, {
        method: 'POST',
        body: JSON.stringify({ message_id: branch.message_id }),
      })
      if (action === 'select') {
        await useThread.getState().reload()
        toast('Switched to that reply.')
      } else {
        toast(action === 'archive' ? 'Branch archived.' : 'Branch restored.')
      }
      await load()
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The bridge refused that change.')
    } finally {
      setBusy('')
    }
  }, [chatId, config, load, toast])

  if (!config) return null

  const alternatives = (branches ?? []).filter((branch) => !branch.archived && !branch.is_active)

  return (
    <>
      <h3 className="inspector-sub">Branches</h3>
      {branches === null && <p className="muted desc">Reading this chat’s branches…</p>}
      {branches !== null && branches.length === 0 && !error && (
        <p className="muted desc">This chat has no replies yet.</p>
      )}
      {branches !== null && branches.length > 0 && (
        <>
          <p className="muted desc">
            {alternatives.length === 0
              ? 'One path. Editing a message or regenerating a reply keeps the old one here.'
              : `${alternatives.length} other ${alternatives.length === 1 ? 'reply' : 'replies'} this chat can continue from.`}
          </p>
          <ul className="branch-list">
            {branches.map((branch) => (
              <li key={branch.message_id} className="branch-row" data-active={branch.is_active ? 'true' : undefined} data-archived={branch.archived ? 'true' : undefined}>
                <span className="branch-name">
                  {branch.role === 'user' ? 'Your message' : 'Reply'} #{branch.sequence}
                  <span className="branch-time muted">{formatTime(Date.parse(branch.created_at))}</span>
                </span>
                {branch.is_active ? (
                  <span className="branch-state">Active</span>
                ) : branch.archived ? (
                  <button type="button" className="btn btn-sm" disabled={busy === branch.message_id} onClick={() => void act(branch, 'restore')}>
                    <Icon name="refresh" size={14} /> Restore
                  </button>
                ) : (
                  <span className="branch-actions">
                    <button type="button" className="btn btn-sm primary" disabled={busy === branch.message_id} onClick={() => void act(branch, 'select')}>
                      Switch
                    </button>
                    <button type="button" className="btn btn-sm" disabled={busy === branch.message_id} onClick={() => void act(branch, 'archive')}>
                      Archive
                    </button>
                  </span>
                )}
              </li>
            ))}
          </ul>
        </>
      )}
      {error && <p className="field-error">{error}</p>}
    </>
  )
}
