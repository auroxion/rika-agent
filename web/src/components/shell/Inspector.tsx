import { useRef } from 'react'
import { Link } from 'react-router-dom'
import { downloadText } from '../../lib/clipboard'
import { useDialog } from '../../lib/hooks/useDialog'
import { useIsWide } from '../../lib/hooks/useMedia'
import { formatDate, formatDuration, formatTime } from '../../lib/format'
import { useProjects } from '../../lib/store/projects'
import { useThread } from '../../lib/store/thread'
import { useUi } from '../../lib/store/ui'
import type { Message } from '../../lib/api/types'
import type { RunView } from '../../lib/agent/reduce'
import { ToolCallView } from '../chat/ToolCallView'
import { Icon } from '../common/Icon'
import { ChatFiles } from './ChatFiles'
import { ChatPromptPicker } from '../chat/ChatPromptPicker'
import { ChatGoal } from '../chat/ChatGoal'
import { ChatHostAccess } from '../chat/ChatHostAccess'
import { ChatMachine } from '../chat/ChatMachine'
import { ChatMcpGrants } from '../chat/ChatMcpGrants'
import { ChatModel } from '../chat/ChatModel'
import { ChatPromptPreview } from '../chat/ChatPromptPreview'
import { ChatSources } from '../chat/ChatSources'
import { ChatBranches } from '../chat/ChatBranches'
import { ChatToolPolicy } from '../chat/ChatToolPolicy'
import { ChatSkills } from '../chat/ChatSkills'
import { CHAT_DENSITIES, DENSITY_LABEL, useChatDensity } from '../../lib/bridge/density'
import { bridgeConfig } from '../../lib/bridge/config'
import { exportChat, type ExportFormat } from '../../lib/bridge/chatTransfer'

function toMarkdown(title: string, messages: Message[], runs: Record<string, RunView>): string {
  const parts = [`# ${title}`, '']
  for (const m of messages) {
    const body = m.role === 'assistant' ? runs[m.id]?.content ?? m.content : m.content
    parts.push(`## ${m.role === 'user' ? 'You' : 'Assistant'} (${formatTime(m.createdAt)})`, '', body, '')
  }
  return parts.join('\n')
}

function modeLabel(mode: string): string {
  if (mode === 'agent') return 'Agent'
  if (mode === 'fast') return 'Fast'
  return 'Auto'
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="fact">
      <dt>{label}</dt>
      <dd>{children}</dd>
    </div>
  )
}

export function Inspector() {
  const open = useUi((s) => s.inspectorOpen)
  const close = useUi((s) => s.closeInspector)
  const target = useUi((s) => s.inspectorTarget)
  const openInspector = useUi((s) => s.openInspector)
  const wide = useIsWide()
  const chat = useThread((s) => s.chat)
  const messages = useThread((s) => s.messages)
  const runs = useThread((s) => s.runs)
  const projects = useProjects((s) => s.projects)
  const toast = useUi((s) => s.toast)
  const density = useChatDensity((s) => s.density)
  const densitySaving = useChatDensity((s) => s.saving)
  const setDensity = useChatDensity((s) => s.set)
  const ref = useRef<HTMLElement>(null)
  useDialog(open && !wide, ref, close)

  if (!open || !chat) return null

  const run = target ? runs[target.messageId] : undefined
  const agent = target && run ? run.agents[target.agentId] : undefined
  const index = agent && run ? run.order.indexOf(agent.id) : -1
  const project = projects.find((p) => p.id === chat.projectId)

  return (
    <>
      {!wide && <div className="scrim" data-open="true" onClick={close} aria-hidden="true" />}
      <aside
        ref={ref}
        className="inspector"
        role={wide ? 'complementary' : 'dialog'}
        aria-modal={wide ? undefined : true}
        aria-label="Details"
        tabIndex={-1}
      >
        <header className="inspector-head">
          <h2 className="inspector-title">{agent ? `Subagent A${index + 1}` : 'Chat details'}</h2>
          <button type="button" className="icon-btn" aria-label="Close details" onClick={close}>
            <Icon name="close" />
          </button>
        </header>

        <div className="inspector-body">
          {agent ? (
            <>
              <button type="button" className="link-btn" onClick={() => openInspector(null)}>Back to chat details</button>
              <p className="inspector-task">{agent.task}</p>
              <dl className="facts">
                <Fact label="Status">{agent.status}</Fact>
                <Fact label="Tool"><span className="mono">{agent.tool}</span></Fact>
                <Fact label="Tokens">{agent.tokens.toLocaleString('en-US')}</Fact>
                <Fact label="Attempt">{agent.attempt}</Fact>
                {agent.startedAt && agent.endedAt && <Fact label="Duration">{formatDuration(agent.endedAt - agent.startedAt)}</Fact>}
              </dl>

              <h3 className="inspector-sub">Log</h3>
              {agent.logs.length === 0 ? (
                <p className="muted desc">Nothing logged yet.</p>
              ) : (
                <ol className="log-full mono">
                  {agent.logs.map((l) => (
                    <li key={l.id} data-kind={l.kind}>
                      <time className="muted">{formatTime(l.at)}</time> {l.text}
                    </li>
                  ))}
                </ol>
              )}

              {agent.toolCalls.length > 0 && <h3 className="inspector-sub">Tool calls</h3>}
              {agent.toolCalls.map((c) => <ToolCallView key={c.id} call={c} expanded />)}

              {agent.result && (
                <>
                  <h3 className="inspector-sub">Result</h3>
                  <p className="inspector-result">{agent.result}</p>
                </>
              )}
            </>
          ) : (
            <>
              <dl className="facts">
                <Fact label="Title">{chat.title}</Fact>
                <Fact label="Mode">{modeLabel(chat.mode)}</Fact>
                <Fact label="Project">{project ? <Link to={`/projects/${project.id}`}>{project.name}</Link> : 'None'}</Fact>
                <Fact label="System prompt"><ChatPromptPicker chat={chat} /></Fact>
                <Fact label="Project memory">{chat.projectId ? (chat.memoryScope === 'project' ? 'Shared with this chat' : 'Not shared') : 'Not applicable'}</Fact>
                <Fact label="Messages">{messages.length}</Fact>
                <Fact label="Created">{formatDate(chat.createdAt)}</Fact>
              </dl>
              <h3 className="inspector-sub">Chat size</h3>
              <div className="segmented" role="group" aria-label="Chat size">
                {CHAT_DENSITIES.map((option) => (
                  <button
                    key={option}
                    type="button"
                    aria-pressed={density === option}
                    disabled={densitySaving}
                    onClick={() => void setDensity(option)}
                    title={`Transcript at ${DENSITY_LABEL[option]}`}
                  >
                    {option === 'compact' ? 'Compact' : option === 'comfortable' ? 'Comfortable' : 'Spacious'}
                  </button>
                ))}
              </div>
              <p className="muted desc">{DENSITY_LABEL[density]} transcript size. The same setting as Appearance in Settings.</p>

              <ChatGoal chatId={chat.id} />
              <ChatPromptPreview chatId={chat.id} />
              <ChatModel chatId={chat.id} />
              <ChatSources chatId={chat.id} />
              <ChatMachine chatId={chat.id} />
              <ChatHostAccess chatId={chat.id} />
              <ChatBranches chatId={chat.id} />
              <ChatToolPolicy chatId={chat.id} />
              <ChatMcpGrants chatId={chat.id} />
              <ChatSkills chatId={chat.id} />
              <ChatFiles chatId={chat.id} />

              <h3 className="inspector-sub">Export</h3>
              <div className="inspector-actions">
                {(bridgeConfig() ? (['json', 'markdown', 'html'] as ExportFormat[]) : (['json', 'markdown'] as ExportFormat[])).map((format) => (
                  <button
                    key={format}
                    type="button"
                    className="btn btn-sm"
                    onClick={() => {
                      // The bridge's export leaves tool evidence and archived branches out and is
                      // the document it can import again; offline, the loaded messages are all there is.
                      if (bridgeConfig()) {
                        void exportChat(chat.id, chat.title, format).catch((error: unknown) => {
                          toast(error instanceof Error ? error.message : 'That export failed.')
                        })
                        return
                      }
                      if (format === 'json') downloadText(`${chat.id}.json`, JSON.stringify({ chat, messages }, null, 2), 'application/json')
                      else downloadText(`${chat.title.replace(/[^\w-]+/g, '-').toLowerCase() || 'chat'}.md`, toMarkdown(chat.title, messages, runs), 'text/markdown')
                    }}
                  >
                    <Icon name="download" size={16} /> {format === 'json' ? 'JSON' : format === 'markdown' ? 'Markdown' : 'HTML'}
                  </button>
                ))}
              </div>
            </>
          )}
        </div>
      </aside>
    </>
  )
}
