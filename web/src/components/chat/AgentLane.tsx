import { PHASE_LABEL, PHASE_ORDER, phaseState, type RunView } from '../../lib/agent/reduce'
import type { Phase, SubAgent } from '../../lib/api/types'
import { Icon, type IconName } from '../common/Icon'
import { SubAgentCard } from './SubAgentCard'
import { ToolCallView } from './ToolCallView'

interface Props {
  run: RunView
  locked: boolean
  onCancelAgent: (agentId: string) => void
  onRetryAgent: (agentId: string) => void
  onInspect: (agentId: string) => void
}

const TOOL_ICON: Record<SubAgent['tool'], IconName> = { 'tavily.search': 'globe', 'code.exec': 'terminal', 'fs.read': 'file' }

function meta(run: RunView, phase: Phase, agents: SubAgent[]): string {
  switch (phase) {
    case 'planning': return run.plan.length ? `${run.plan.length} subtasks planned` : 'Reading the request'
    case 'decompose': return agents.length ? `${agents.length} lanes` : ''
    case 'subagents': {
      const done = agents.filter((a) => a.status === 'done').length
      return agents.length ? `${done} of ${agents.length} done` : ''
    }
    case 'tools': {
      const calls = agents.reduce((n, a) => n + a.toolCalls.length, 0)
      return calls ? `${calls} ${calls === 1 ? 'call' : 'calls'}` : ''
    }
    case 'summarize': return run.status === 'running' && run.phase === 'summarize' ? 'Writing the answer' : ''
  }
}

export function AgentLane({ run, locked, onCancelAgent, onRetryAgent, onInspect }: Props) {
  const agents = run.order.map((id) => run.agents[id] as SubAgent)
  return (
    <ol className="lane" aria-label="Working steps">
      {PHASE_ORDER.map((phase, i) => {
        const state = phaseState(run, phase)
        const text = meta(run, phase, agents)
        return (
          <li key={phase} className="lane-node" data-state={state} style={{ animationDelay: `${i * 60}ms` }}>
            <span className="lane-dot" aria-hidden="true">
              {state === 'done' && <Icon name="check" size={12} />}
              {state === 'active' && <span className="lane-pulse" />}
            </span>
            <div className="lane-main">
              <p className="lane-title">
                {PHASE_LABEL[phase]}
                {text && <span className="muted"> · {text}</span>}
                <span className="sr-only"> ({state})</span>
              </p>

              {phase === 'planning' && run.plan.length > 0 && (
                <ol className="lane-plan">
                  {run.plan.map((step, n) => <li key={n}>{step}</li>)}
                </ol>
              )}

              {phase === 'decompose' && agents.length > 0 && (
                <ul className="lane-tasks">
                  {agents.map((a, n) => (
                    <li key={a.id}>
                      <Icon name={TOOL_ICON[a.tool]} size={14} />
                      <span className="mono">A{n + 1}</span>
                      <span className="mono muted">{a.tool}</span>
                    </li>
                  ))}
                </ul>
              )}

              {phase === 'subagents' && agents.length > 0 && (
                <div className="lane-agents">
                  {agents.map((a, n) => (
                    <SubAgentCard
                      key={a.id}
                      agent={a}
                      index={n}
                      locked={locked}
                      onCancel={() => onCancelAgent(a.id)}
                      onRetry={() => onRetryAgent(a.id)}
                      onInspect={() => onInspect(a.id)}
                    />
                  ))}
                </div>
              )}

              {phase === 'tools' && state !== 'pending' && (
                <div className="lane-tools">
                  {agents.flatMap((a, n) => a.toolCalls.map((c) => (
                    <div key={c.id} className="lane-tool">
                      <p className="lane-tool-label mono muted">A{n + 1}</p>
                      <ToolCallView call={c} />
                    </div>
                  )))}
                </div>
              )}

              {phase === 'summarize' && state !== 'pending' && run.memoryLine !== undefined && (
                <p className="lane-note desc">
                  {run.memoryLine ? 'Added one line to project memory.' : 'Project memory already holds this, so nothing was added.'}
                </p>
              )}
            </div>
          </li>
        )
      })}
    </ol>
  )
}
