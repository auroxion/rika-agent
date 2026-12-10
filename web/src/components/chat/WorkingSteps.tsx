import { useId, useState } from 'react'
import { countToolCalls, PHASE_LABEL, type RunView } from '../../lib/agent/reduce'
import { formatDuration, plural } from '../../lib/format'
import { Icon } from '../common/Icon'
import { AgentLane } from './AgentLane'

interface Props {
  run: RunView
  locked: boolean
  onCancelAgent: (agentId: string) => void
  onRetryAgent: (agentId: string) => void
  onInspect: (agentId: string) => void
}

function summary(run: RunView): string {
  const total = run.order.length
  const done = run.order.filter((id) => run.agents[id]?.status === 'done').length
  const duration = run.endedAt ? formatDuration(run.endedAt - run.startedAt) : null
  switch (run.status) {
    case 'running': {
      const phase = run.phase ? PHASE_LABEL[run.phase] : 'Starting'
      return total ? `Working: ${phase.toLowerCase()}, ${done} of ${total} subagents done` : `Working: ${phase.toLowerCase()}`
    }
    case 'done':
      return `Worked for ${duration ?? 'a moment'} · ${plural(total, 'subagent')} · ${plural(countToolCalls(run), 'tool call')}`
    case 'cancelled':
      return `Stopped after ${duration ?? 'a moment'} · ${done} of ${total} subagents finished`
    case 'error':
      return 'Stopped with an error'
  }
}

/** Collapsed by default. The reader decides whether to watch the work or wait for the answer. */
export function WorkingSteps({ run, locked, onCancelAgent, onRetryAgent, onInspect }: Props) {
  const [open, setOpen] = useState(false)
  const id = useId()
  return (
    <section className="working" data-status={run.status} aria-label="Working steps">
      <button type="button" className="working-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen((v) => !v)}>
        {run.status === 'running' ? <span className="braille" aria-hidden="true" /> : <Icon name={open ? 'chevronDown' : 'chevronRight'} size={16} />}
        <span className="working-summary">{summary(run)}</span>
        {run.status === 'running' && <Icon name={open ? 'chevronDown' : 'chevronRight'} size={16} />}
      </button>
      {open && (
        <div id={id} className="working-body">
          <AgentLane run={run} locked={locked} onCancelAgent={onCancelAgent} onRetryAgent={onRetryAgent} onInspect={onInspect} />
        </div>
      )}
    </section>
  )
}
