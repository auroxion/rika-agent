import { useCallback, useEffect, useRef, useState } from 'react'
import type { RunView } from '../../lib/agent/reduce'
import type { Message, Skill } from '../../lib/api/types'
import { Icon } from '../common/Icon'
import { AssistantMessage, UserMessage } from './MessageView'

interface Props {
  messages: Message[]
  runs: Record<string, RunView>
  skills: Skill[]
  busy: boolean
  onEdit?: (messageId: string, content: string) => void
  onRegenerate?: (messageId: string) => void
  onRetryReply?: (messageId: string) => void
  onFork?: (messageId: string) => void
  onRetryAgent: (messageId: string, agentId: string) => void
  onCancelAgent: (messageId: string, agentId: string) => void
  onInspect: (messageId: string, agentId: string) => void
}

const STICK_THRESHOLD = 80

export function MessageList(props: Props) {
  const { messages, runs, skills, busy } = props
  const scrollRef = useRef<HTMLDivElement>(null)
  const contentRef = useRef<HTMLDivElement>(null)
  const stuck = useRef(true)
  const [showJump, setShowJump] = useState(false)
  const lastUser = messages.filter((m) => m.role === 'user').at(-1)?.id

  const toBottom = useCallback((smooth = false) => {
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
  }, [])

  useEffect(() => {
    const el = scrollRef.current
    if (!el) return
    const onScroll = () => {
      const distance = el.scrollHeight - el.scrollTop - el.clientHeight
      stuck.current = distance < STICK_THRESHOLD
      setShowJump(!stuck.current)
    }
    el.addEventListener('scroll', onScroll, { passive: true })
    return () => el.removeEventListener('scroll', onScroll)
  }, [])

  useEffect(() => {
    const inner = contentRef.current
    if (!inner) return
    const observer = new ResizeObserver(() => {
      if (stuck.current) toBottom()
    })
    observer.observe(inner)
    return () => observer.disconnect()
  }, [toBottom])

  useEffect(() => {
    stuck.current = true
    toBottom()
  }, [lastUser, toBottom])

  return (
    <div className="thread-wrap">
    <div className="thread-scroll" ref={scrollRef} role="log" aria-label="Conversation" aria-live="off">
      <div className="thread-col" ref={contentRef}>
        {messages.map((m) =>
          m.role === 'user' ? (
            <UserMessage key={m.id} message={m} skills={skills} busy={busy} onEdit={props.onEdit} onFork={props.onFork} />
          ) : (
            <AssistantMessage
              key={m.id}
              message={m}
              run={runs[m.id]}
              busy={busy}
              onRegenerate={props.onRegenerate}
              onRetryReply={props.onRetryReply}
              onFork={props.onFork}
              onRetryAgent={props.onRetryAgent}
              onCancelAgent={props.onCancelAgent}
              onInspect={props.onInspect}
            />
          ),
        )}
      </div>
    </div>
      {showJump && (
        <button type="button" className="jump-btn btn" onClick={() => { stuck.current = true; toBottom(true); setShowJump(false) }}>
          <Icon name="down" size={16} /> Latest
        </button>
      )}
    </div>
  )
}
