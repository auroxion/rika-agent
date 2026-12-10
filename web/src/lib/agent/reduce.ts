import type { AgentEvent, Citation, LogEntry, Message, Phase, SubAgent, ToolCall } from '../api/types'

export interface RunView {
  messageId: string
  status: 'running' | 'done' | 'error' | 'cancelled'
  phase: Phase | null
  phases: Partial<Record<Phase, number>>
  plan: string[]
  agents: Record<string, SubAgent>
  order: string[]
  content: string
  citations: Citation[]
  startedAt: number
  endedAt?: number
  error?: string
  memoryLine?: string | null
  title?: string
}

export function emptyRun(messageId: string, startedAt = Date.now()): RunView {
  return {
    messageId,
    status: 'running',
    phase: null,
    phases: {},
    plan: [],
    agents: {},
    order: [],
    content: '',
    citations: [],
    startedAt,
  }
}

function upsertById<T extends { id: string }>(list: T[], item: T): T[] {
  const index = list.findIndex((x) => x.id === item.id)
  if (index === -1) return [...list, item]
  const next = list.slice()
  next[index] = item
  return next
}

function withAgent(run: RunView, id: string, update: (agent: SubAgent) => SubAgent): RunView {
  const agent = run.agents[id]
  if (!agent) return run
  return { ...run, agents: { ...run.agents, [id]: update(agent) } }
}

export function reduceRun(run: RunView, event: AgentEvent): RunView {
  switch (event.type) {
    case 'title':
      return { ...run, title: event.title }
    case 'phase': {
      const phases = { ...run.phases }
      const index = PHASE_ORDER.indexOf(event.phase)
      for (const later of PHASE_ORDER.slice(index + 1)) delete phases[later]
      if (phases[event.phase] === undefined) phases[event.phase] = event.at
      const reset = event.phase === 'summarize' ? { content: '', citations: [] as Citation[] } : {}
      return { ...run, ...reset, phase: event.phase, phases, status: 'running', endedAt: undefined, error: undefined }
    }
    case 'plan':
      return { ...run, plan: event.steps }
    case 'agent': {
      const exists = run.order.includes(event.agent.id)
      return {
        ...run,
        agents: { ...run.agents, [event.agent.id]: event.agent },
        order: exists ? run.order : [...run.order, event.agent.id],
      }
    }
    case 'log':
      return withAgent(run, event.agentId, (a) => ({ ...a, logs: upsertById<LogEntry>(a.logs, event.entry) }))
    case 'tool':
      return withAgent(run, event.agentId, (a) => ({ ...a, toolCalls: upsertById<ToolCall>(a.toolCalls, event.call) }))
    case 'tokens':
      return withAgent(run, event.agentId, (a) => ({ ...a, tokens: event.tokens }))
    case 'token':
      return { ...run, content: run.content + event.text }
    case 'citations':
      return { ...run, citations: event.items }
    case 'memory':
      return { ...run, memoryLine: event.line }
    case 'done':
      return { ...run, status: 'done', endedAt: run.startedAt + event.durationMs }
    case 'block':
      return run
    case 'cancelled':
      return { ...run, status: 'cancelled', endedAt: Date.now() }
    case 'error':
      return { ...run, status: 'error', error: event.message, endedAt: Date.now() }
    case 'start':
      return run
  }
}

export function runFromMessage(message: Message, agents: SubAgent[]): RunView {
  const trace = message.trace
  const byId = new Map(agents.map((a) => [a.id, a]))
  const order = (trace?.agentIds ?? []).filter((id) => byId.has(id))
  const statusMap = { streaming: 'running', done: 'done', error: 'error', cancelled: 'cancelled' } as const
  return {
    messageId: message.id,
    status: statusMap[message.status],
    phase: null,
    phases: trace?.phases ?? {},
    plan: trace?.plan ?? [],
    agents: Object.fromEntries(order.map((id) => [id, byId.get(id) as SubAgent])),
    order,
    content: message.content,
    citations: message.citations ?? [],
    startedAt: trace?.startedAt ?? message.createdAt,
    endedAt: trace?.endedAt,
    error: message.error,
    memoryLine: trace?.memoryLine,
  }
}

export const PHASE_ORDER: Phase[] = ['planning', 'decompose', 'subagents', 'tools', 'summarize']
export const PHASE_LABEL: Record<Phase, string> = {
  planning: 'Planning',
  decompose: 'Decompose',
  subagents: 'Subagents',
  tools: 'Tool execution',
  summarize: 'Summarize',
}

export type NodeState = 'pending' | 'active' | 'done'

export function phaseState(run: RunView, phase: Phase): NodeState {
  const entered = run.phases[phase] !== undefined
  if (!entered) return 'pending'
  if (run.status !== 'running') return 'done'
  const index = PHASE_ORDER.indexOf(phase)
  const current = run.phase ? PHASE_ORDER.indexOf(run.phase) : -1
  if (phase === 'tools' || phase === 'subagents') {
    const agents = run.order.map((id) => run.agents[id] as SubAgent)
    const allSettled = agents.length > 0 && agents.every((a) => a.status !== 'running' && a.status !== 'queued')
    return allSettled ? 'done' : 'active'
  }
  return current > index ? 'done' : 'active'
}

export function countToolCalls(run: RunView): number {
  return run.order.reduce((n, id) => n + (run.agents[id]?.toolCalls.length ?? 0), 0)
}
