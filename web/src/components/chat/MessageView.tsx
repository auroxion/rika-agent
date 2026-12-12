import { useEffect, useRef, useState } from 'react'
import type { RunView } from '../../lib/agent/reduce'
import type { Message, Skill } from '../../lib/api/types'
import { formatBytes } from '../../lib/format'
import { Icon } from '../common/Icon'
import { Markdown } from '../common/Markdown'
import { CitationList } from './CitationList'
import { MessageActions } from './MessageActions'
import { WorkingSteps } from './WorkingSteps'

interface CommonProps {
  busy: boolean
  onFork?: (messageId: string) => void
}

interface UserProps extends CommonProps {
  message: Message
  skills: Skill[]
  onEdit?: (messageId: string, content: string) => void
}

export function UserMessage({ message, skills, busy, onEdit, onFork }: UserProps) {
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(message.content)
  const ref = useRef<HTMLTextAreaElement>(null)
  const chips = (message.skillIds ?? []).map((id) => skills.find((s) => s.id === id)).filter((s): s is Skill => Boolean(s))
  const pending = message.id.startsWith('pending-')

  useEffect(() => {
    if (!editing) return
    const el = ref.current
    if (!el) return
    el.focus()
    el.setSelectionRange(el.value.length, el.value.length)
  }, [editing])

  useEffect(() => {
    const el = ref.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 320)}px`
  }, [draft, editing])

  const submit = () => {
    const text = draft.trim()
    if (!text) return
    setEditing(false)
    if (text !== message.content) onEdit?.(message.id, text)
  }

  return (
    <article className="msg msg-user" data-pending={pending} aria-label="Your message">
      {(chips.length > 0 || (message.attachments?.length ?? 0) > 0) && (
        <ul className="msg-chips" aria-label="Attachments and skills">
          {chips.map((s) => <li key={s.id} className="chip mono">@{s.trigger}</li>)}
          {message.attachments?.map((a) => (
            <li key={a.id} className="chip"><Icon name="file" size={14} /> {a.name} <span className="muted">{formatBytes(a.size)}</span></li>
          ))}
        </ul>
      )}
      {editing ? (
        <div className="msg-edit">
          <label className="sr-only" htmlFor={`edit-${message.id}`}>Edit your message</label>
          <textarea
            id={`edit-${message.id}`}
            ref={ref}
            className="textarea"
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Escape') { setEditing(false); setDraft(message.content) }
              if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); submit() }
            }}
          />
          <p className="field-hint">Saving removes everything after this message and asks again.</p>
          <div className="msg-edit-actions">
            <button type="button" className="btn btn-sm" onClick={() => { setEditing(false); setDraft(message.content) }}>Cancel</button>
            <button type="button" className="btn btn-sm btn-primary" disabled={!draft.trim()} onClick={submit}>Save and resend</button>
          </div>
        </div>
      ) : (
        <div className="bubble">{message.content}</div>
      )}
      {!editing && !pending && (
        <MessageActions
          role="user"
          text={message.content}
          createdAt={message.createdAt}
          disabled={busy}
          onEdit={onEdit ? () => { setDraft(message.content); setEditing(true) } : undefined}
          onFork={onFork ? () => onFork(message.id) : undefined}
        />
      )}
    </article>
  )
}

interface AssistantProps extends CommonProps {
  message: Message
  run?: RunView
  onRegenerate?: (messageId: string) => void
  onRetryReply?: (messageId: string) => void
  onRetryAgent: (messageId: string, agentId: string) => void
  onCancelAgent: (messageId: string, agentId: string) => void
  onInspect: (messageId: string, agentId: string) => void
}

export function AssistantMessage({ message, run, busy, onRegenerate, onRetryReply, onRetryAgent, onCancelAgent, onInspect, onFork }: AssistantProps) {
  const status = run?.status ?? (message.status === 'streaming' ? 'running' : message.status)
  const content = run ? run.content : message.content
  const citations = run ? run.citations : message.citations ?? []
  const agentic = (run?.order.length ?? 0) > 0 || (message.mode === 'agent' && status === 'running')
  const running = status === 'running'
  const pending = message.id.startsWith('pending-')

  return (
    <article className="msg msg-assistant" data-status={status} aria-label="Assistant reply" aria-busy={running}>
      {agentic && run && (
        <WorkingSteps
          run={run}
          locked={busy}
          onCancelAgent={(agentId) => onCancelAgent(message.id, agentId)}
          onRetryAgent={(agentId) => onRetryAgent(message.id, agentId)}
          onInspect={(agentId) => onInspect(message.id, agentId)}
        />
      )}

      {content ? <Markdown>{content}</Markdown> : running && !agentic && (
        <p className="msg-wait muted" role="status"><span className="braille" aria-hidden="true" /> Thinking</p>
      )}
      {running && agentic && !content && run?.phase !== 'summarize' && (
        <p className="msg-wait muted" role="status">Working through the steps. Open them above to watch, or wait for the answer.</p>
      )}

      {status === 'error' && (
        <div className="msg-note" data-tone="error" role="alert">
          <Icon name="alert" size={16} />
          <span>{run?.error ?? message.error ?? 'The reply failed.'}</span>
          {onRetryReply && (
            <button type="button" className="btn btn-sm" disabled={busy} onClick={() => onRetryReply(message.id)}>
              <Icon name="refresh" size={14} /> Try again
            </button>
          )}
        </div>
      )}
      {status === 'cancelled' && (
        <p className="msg-note" data-tone="muted">
          <Icon name="stop" size={14} /> Stopped. {content ? 'Showing what was written so far.' : 'Nothing was written.'}
        </p>
      )}

      <CitationList items={citations} />

      {!running && !pending && (
        <MessageActions
          role="assistant"
          text={content}
          createdAt={message.createdAt}
          disabled={busy}
          onRegenerate={onRegenerate ? () => onRegenerate(message.id) : undefined}
          onFork={onFork ? () => onFork(message.id) : undefined}
        />
      )}
    </article>
  )
}
