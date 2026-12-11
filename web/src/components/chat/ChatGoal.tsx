import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'

/**
 * The chat's durable goal and plan draft.
 *
 * The runtime keeps both and puts them in the prompt of every turn, and the
 * bridge has had routes to set, pause and clear them with no surface to reach
 * them from: a goal set by a run could not be seen, paused or removed here. This
 * is that surface, in the inspector, where the rest of a chat's stored state is.
 */
interface ConversationState {
  goal: string | null
  goal_status: string
  plan: Record<string, unknown> | null
}

export function ChatGoal({ chatId }: { chatId: string }) {
  const config = bridgeConfig()
  const [state, setState] = useState<ConversationState | null>(null)
  const [draft, setDraft] = useState<string | null>(null)
  // The first read fills the box; a later read must not overwrite what is being typed.
  const touched = useRef(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | undefined>()

  const load = useCallback(async () => {
    if (!config) return
    try {
      const body = await bridgeFetch<{ state: ConversationState }>(
        config,
        `/api/conversations/${encodeURIComponent(chatId)}/state`,
      )
      setState(body.state)
      if (!touched.current) setDraft(body.state.goal ?? '')
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'The goal could not be read.')
    }
  }, [config, chatId])

  useEffect(() => {
    void load()
  }, [load])

  const act = async (label: string, path: string, init: RequestInit) => {
    if (!config) return
    setBusy(label)
    setError(undefined)
    try {
      const body = await bridgeFetch<{ state: ConversationState }>(config, path, init)
      setState(body.state)
      setDraft(body.state.goal ?? '')
      touched.current = false
    } catch (failure) {
      setError(failure instanceof ApiError ? failure.message : 'That change did not go through.')
    } finally {
      setBusy(null)
    }
  }

  if (!config) return null

  const goal = state?.goal ?? ''
  const paused = state?.goal_status === 'paused'
  const planState = typeof state?.plan?.state === 'string' ? (state.plan.state as string) : null

  return (
    <>
      <h3 className="inspector-sub">Goal</h3>
      {!state && <p className="muted desc">Reading the goal.</p>}
      {state && !goal && (
        <p className="muted desc">No goal is set. The runtime adds one to the prompt of every turn when you set it.</p>
      )}
      {state && goal && paused && <p className="muted desc">Paused: it is stored but left out of the prompt.</p>}
      <textarea
        className="input"
        rows={2}
        aria-label="Chat goal"
        placeholder="What this chat is for"
        value={draft ?? ''}
        disabled={busy !== null}
        onChange={(event) => {
          touched.current = true
          setDraft(event.target.value)
        }}
      />
      <div className="inspector-actions">
        <button
          type="button"
          className="btn btn-sm"
          disabled={busy !== null || !(draft ?? '').trim() || (draft ?? '').trim() === goal}
          onClick={() =>
            void act('save', `/api/conversations/${encodeURIComponent(chatId)}/goal`, {
              method: 'PUT',
              body: JSON.stringify({ goal: (draft ?? '').trim() }),
            })
          }
        >
          {busy === 'save' ? 'Saving…' : goal ? 'Save goal' : 'Set goal'}
        </button>
        {goal && (
          <button
            type="button"
            className="btn btn-sm"
            disabled={busy !== null}
            onClick={() =>
              void act('pause', `/api/conversations/${encodeURIComponent(chatId)}/goal`, {
                method: 'PUT',
                body: JSON.stringify({ status: paused ? 'active' : 'paused' }),
              })
            }
          >
            {paused ? 'Resume' : 'Pause'}
          </button>
        )}
        {goal && (
          <button
            type="button"
            className="btn btn-sm"
            disabled={busy !== null}
            onClick={() =>
              void act('clear', `/api/conversations/${encodeURIComponent(chatId)}/goal`, { method: 'DELETE' })
            }
          >
            Clear
          </button>
        )}
      </div>

      {planState && (
        <>
          <h3 className="inspector-sub">Plan</h3>
          <p className="muted desc">A plan draft is stored for this chat, {planState}.</p>
          <div className="inspector-actions">
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy !== null || planState === 'approved'}
              onClick={() =>
                void act('approve-plan', `/api/conversations/${encodeURIComponent(chatId)}/plan`, {
                  method: 'PUT',
                  body: JSON.stringify({ state: 'approved' }),
                })
              }
            >
              Approve
            </button>
            <button
              type="button"
              className="btn btn-sm"
              disabled={busy !== null || planState === 'dismissed'}
              onClick={() =>
                void act('dismiss-plan', `/api/conversations/${encodeURIComponent(chatId)}/plan`, {
                  method: 'PUT',
                  body: JSON.stringify({ state: 'dismissed' }),
                })
              }
            >
              Dismiss
            </button>
          </div>
        </>
      )}
      {error && <p className="muted desc" role="status">{error}</p>}
    </>
  )
}
