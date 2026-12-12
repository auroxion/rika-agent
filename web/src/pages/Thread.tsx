import { useCallback, useEffect, useRef } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { Composer } from '../components/chat/Composer'
import { AgentLens } from '../components/chat/AgentLens'
import { BlockList } from '../components/chat/BlockList'
import { ChatTerminal } from '../components/chat/ChatTerminal'
import { MessageList } from '../components/chat/MessageList'
import { ErrorState, NotFoundState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { useProjects } from '../lib/store/projects'
import { hasPending, takePending } from '../lib/store/pending'
import { useSkills } from '../lib/store/skills'
import { useTerminal } from '../lib/bridge/terminal'
import { useThread } from '../lib/store/thread'
import { useUi } from '../lib/store/ui'

export function ThreadPage() {
  const { chatId } = useParams()
  const navigate = useNavigate()
  const status = useThread((s) => s.status)
  const error = useThread((s) => s.error)
  const chat = useThread((s) => s.chat)
  const messages = useThread((s) => s.messages)
  const runs = useThread((s) => s.runs)
  const busy = useThread((s) => s.busy)
  const open = useThread((s) => s.open)
  const reset = useThread((s) => s.reset)
  const send = useThread((s) => s.send)
  const skills = useSkills((s) => s.skills)
  const loadSkills = useSkills((s) => s.load)
  const projects = useProjects((s) => s.projects)
  const loadProjects = useProjects((s) => s.load)
  const toast = useUi((s) => s.toast)
  const inspectorOpen = useUi((s) => s.inspectorOpen)
  const toggleInspector = useUi((s) => s.toggleInspector)
  const openInspector = useUi((s) => s.openInspector)
  const started = useRef<string | null>(null)

  useEffect(() => {
    void loadSkills()
    void loadProjects()
  }, [loadSkills, loadProjects])

  useEffect(() => {
    if (!chatId) return
    void open(chatId)
    return () => reset()
  }, [chatId, open, reset])

  useEffect(() => {
    if (!chatId || status !== 'ready' || started.current === chatId) return
    started.current = chatId
    const first = takePending(chatId)
    if (first) void send(first)
  }, [chatId, status, send])

  const fork = useCallback(async (messageId: string) => {
    const created = await useThread.getState().fork(messageId)
    if (created) {
      toast('Forked into a new chat.')
      navigate(`/c/${created.id}`)
    }
  }, [navigate, toast])

  const retryReply = useCallback((id: string) => void useThread.getState().retryReply(id), [])
  const retryAgent = useCallback((m: string, a: string) => void useThread.getState().retryAgent(m, a), [])
  const cancelAgent = useCallback((m: string, a: string) => useThread.getState().cancelAgent(m, a), [])
  const inspect = useCallback((messageId: string, agentId: string) => openInspector({ messageId, agentId }), [openInspector])

  if (status === 'notfound') {
    return (
      <div className="page">
        <TopBar title="Not found" />
        <div className="page-scroll"><NotFoundState what="chat" /></div>
      </div>
    )
  }

  const project = projects.find((p) => p.id === chat?.projectId)
  const lastUser = messages.filter((m) => m.role === 'user').at(-1)
  const initialMode = lastUser?.mode ?? chat?.mode ?? 'fast'

  return (
    <div className="page thread" data-ghost={chat?.ghost ? 'true' : undefined}>
      <TopBar
        title={
          <div className="thread-heading">
            <h1 className="thread-title">{chat?.ghost ? 'Ghost chat' : (chat?.title ?? ' ')}</h1>
            {chat?.ghost && <span className="ghost-badge"><Icon name="ghost" size={14} /> Not saved</span>}
            {chat?.deadBotId && (
              <span className="ghost-badge" title="The bot this chat belonged to was deleted">
                <Icon name="alert" size={14} /> Bot deleted
              </span>
            )}
            {project && <Link to={`/projects/${project.id}`} className="thread-project muted"><Icon name="folder" size={14} /> {project.name}</Link>}
          </div>
        }
      >
        <button type="button" className="icon-btn" aria-label="Chat terminal" onClick={() => chatId && void useTerminal.getState().openFor(chatId)}>
          <Icon name="terminal" />
        </button>
        <button type="button" className="icon-btn" aria-label="Chat details" aria-pressed={inspectorOpen} onClick={toggleInspector}>
          <Icon name="panel" />
        </button>
      </TopBar>

      {status === 'loading' && (
        <div className="thread-scroll"><div className="thread-col"><SkeletonRows rows={5} widths={['40%', '92%', '86%', '70%', '54%']} /></div></div>
      )}
      {status === 'error' && (
        <div className="thread-scroll"><ErrorState message={error ?? 'Could not load this chat.'} onRetry={() => chatId && void open(chatId)} /></div>
      )}
      {status === 'ready' && messages.length === 0 && !busy && !(chatId && hasPending(chatId)) && (
        <div className="thread-scroll"><p className="thread-empty muted">This chat is empty. Send a message to begin.</p></div>
      )}
      {status === 'ready' && messages.length > 0 && (
        <MessageList
          messages={messages}
          runs={runs}
          skills={skills}
          busy={busy}
          // Edit and Regenerate are not offered: both need the bridge to cut a
          // conversation's history at a message, and it has no route for that.
          // api.messages.truncateFrom in lib/api/http/client.ts is the call that
          // would do it and it throws 'unsupported' today, so the buttons only
          // produced an error toast. Put onEdit and onRegenerate back here when the
          // bridge can truncate (POST a message id, drop everything after it).
          onEdit={undefined}
          onRegenerate={undefined}
          // A failed reply is re-run through the bridge's retry_message frame, so
          // that button works today. Edit and Regenerate still need truncation.
          onRetryReply={retryReply}
          onFork={chat?.ghost || chat?.deadBotId ? undefined : fork}
          onRetryAgent={retryAgent}
          onCancelAgent={cancelAgent}
          onInspect={inspect}
        />
      )}

      <AgentLens chatId={chatId ?? ''} enabled={busy && initialMode === 'agent'} />

      {chatId && <BlockList chatId={chatId} />}

      {chatId && <ChatTerminal chatId={chatId} />}

      <div className="composer-dock">
        <Composer
          key={chatId}
          initialMode={initialMode}
          busy={busy}
          // A chat whose bot was deleted is kept to read. Nothing can answer in it,
          // so the input is closed rather than offering a send that the bridge refuses.
          disabled={status !== 'ready' || Boolean(chat?.deadBotId)}
          placeholder={chat?.deadBotId ? 'This chat belonged to a bot that was deleted. It is here to read.' : undefined}
          // Every control in the footer is dead in this chat, so the footer is inert
          // and dimmed as a whole rather than leaving live-looking buttons around a
          // disabled send button.
          inertFooter={Boolean(chat?.deadBotId)}
          onSend={(input) => {
            // /shell is the bridge's own command; the terminal it names has to be
            // on screen, and asking for it is idempotent.
            if (/^\/shell\b/.test(input.prompt.trim()) && chatId) void useTerminal.getState().openFor(chatId)
            void send(input)
          }}
          onStop={() => useThread.getState().stop()}
          modelChatId={chatId ?? undefined}
          autoFocus
        />
      </div>
    </div>
  )
}
