import type { SubAgent } from '../../lib/api/types'
import { formatDuration } from '../../lib/format'
import { Icon, type IconName } from '../common/Icon'
import { ThinkingBlock } from './ThinkingBlock'

const TOOL_ICON: Record<SubAgent['tool'], IconName> = { 'tavily.search': 'globe', 'code.exec': 'terminal', 'fs.read': 'file' }
const STATUS_LABEL: Record<SubAgent['status'], string> = {
  queued: 'Queued', running: 'Running', done: 'Done', error: 'Failed', cancelled: 'Cancelled',
}
const STATUS_GLYPH: Record<SubAgent['status'], IconName | null> = {
  queued: 'clock', running: null, done: 'check', error: 'alert', cancelled: 'close',
}

interface Props {
  agent: SubAgent
  index: number
  locked: boolean
  onCancel: () => void
  onRetry: () => void
  onInspect: () => void
}

export function SubAgentCard({ agent, index, locked, onCancel, onRetry, onInspect }: Props) {
  const thinking = agent.logs.filter((l) => l.kind === 'thinking')
  const lines = agent.logs.filter((l) => l.kind !== 'thinking' && l.kind !== 'tool_call').slice(-4)
  const glyph = STATUS_GLYPH[agent.status]
  const duration = agent.startedAt && agent.endedAt ? formatDuration(agent.endedAt - agent.startedAt) : null
  const active = agent.status === 'queued' || agent.status === 'running'

  return (
    <article className="subagent" data-status={agent.status} aria-label={`Subagent ${index + 1}: ${agent.task}`}>
      <header className="subagent-head">
        <span className="subagent-id mono">
          <Icon name={TOOL_ICON[agent.tool]} size={16} /> A{index + 1}
        </span>
        <span className="subagent-status">
          {glyph ? <Icon name={glyph} size={14} /> : <span className="braille" aria-hidden="true" />}
          {STATUS_LABEL[agent.status]}
          {agent.attempt > 1 && <span className="muted"> · attempt {agent.attempt}</span>}
        </span>
      </header>
      <p className="subagent-task">{agent.task}</p>

      <ThinkingBlock entries={thinking} live={agent.status === 'running'} />

      {lines.length > 0 && (
        <ul className="subagent-log mono" aria-label="Live log">
          {lines.map((l) => (
            <li key={l.id} data-kind={l.kind}>{l.text}</li>
          ))}
        </ul>
      )}

      {agent.status === 'done' && agent.result && <p className="subagent-result">{agent.result.split('\n')[0]?.replace(/\*\*/g, '')}</p>}

      <footer className="subagent-foot">
        <span className="muted mono">
          {agent.tokens.toLocaleString('en-US')} tokens{duration ? ` · ${duration}` : ''}
        </span>
        <span className="subagent-actions">
          <button type="button" className="btn btn-sm btn-quiet" onClick={onInspect}>Details</button>
          {active && <button type="button" className="btn btn-sm" onClick={onCancel}>Cancel</button>}
          {!active && (
            <button type="button" className="btn btn-sm" disabled={locked} onClick={onRetry}>
              <Icon name="refresh" size={14} /> Retry
            </button>
          )}
        </span>
      </footer>
    </article>
  )
}
