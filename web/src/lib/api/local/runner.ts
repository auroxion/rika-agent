import { LIMITS } from '../../../config'
import type {
  RuntimeOptions,
  AgentEvent, Attachment, Citation, LogEntry, Phase, SimulationOptions, SkillFormat, SubAgent,
} from '../types'
import { composeAgentAnswer, composeFast } from './compose'
import type { Doc } from './corpus'
import { buildMemoryLine, isDuplicateMemory } from './memory'
import { planTask } from './planner'
import { docForUrl } from './search'
import type { WorkerFile, WorkerMessage } from './workerTypes'
import { AbortError, Channel, estimateTokens, jitter, sleep, uid } from './util'

export interface FlowContext {
  chatId: string
  chatTitle: string
  messageId: string
  prompt: string
  attachments: Attachment[]
  format: SkillFormat
  project: { memory: string; instruction: string } | null
  simulation: SimulationOptions
  runtime: RuntimeOptions
  signal: AbortSignal
}

interface RunControl {
  cancelAgent(agentId: string): void
}

const controls = new Map<string, RunControl>()

export function cancelAgent(messageId: string, agentId: string): void {
  controls.get(messageId)?.cancelAgent(agentId)
}

const phase = (name: Phase): AgentEvent => ({ type: 'phase', phase: name, at: Date.now() })

function tokenize(text: string): string[] {
  return text.match(/\s+|[^\s]+\s?/g) ?? []
}

async function* streamText(text: string, ctx: FlowContext): AsyncGenerator<AgentEvent> {
  for (const piece of tokenize(text)) {
    if (ctx.signal.aborted) throw new AbortError()
    yield { type: 'token', text: piece }
    if (/^\s+$/.test(piece)) continue
    await sleep(ctx.simulation.speed === 'fast' ? jitter(3, 8) : jitter(20, 45), ctx.signal)
  }
}

export async function* runFastFlow(ctx: FlowContext): AsyncGenerator<AgentEvent> {
  const started = Date.now()
  const composed = composeFast({ prompt: ctx.prompt, attachments: ctx.attachments, format: ctx.format })
  await sleep(jitter(250, 500), ctx.signal)
  yield* streamText(composed.markdown, ctx)
  if (composed.citations.length) yield { type: 'citations', items: composed.citations }
  yield { type: 'done', durationMs: Date.now() - started }
}

function projectFiles(ctx: FlowContext): WorkerFile[] {
  const files: WorkerFile[] = ctx.attachments.map((a) => ({ name: a.name, text: a.text }))
  if (ctx.project) {
    files.push({ name: 'PROJECT_MEMORY.md', text: ctx.project.memory || '(empty)' })
    files.push({ name: 'INSTRUCTIONS.md', text: ctx.project.instruction || '(empty)' })
  }
  return files
}

function snapshot(agent: SubAgent): SubAgent {
  return { ...agent, logs: [...agent.logs], toolCalls: [...agent.toolCalls], citations: [...agent.citations] }
}

/** Runs one subagent in its own Web Worker and reports every step on the channel. */
function startAgent(
  agent: SubAgent,
  ctx: FlowContext,
  channel: Channel<AgentEvent>,
  onFirstTool: () => void,
  register: (cancel: () => void) => void,
): Promise<void> {
  return new Promise<void>((resolve) => {
    const worker = new Worker(new URL('./subagent.worker.ts', import.meta.url), { type: 'module' })
    let settled = false

    const push = (event: AgentEvent) => channel.push(event)
    const settle = (status: SubAgent['status']) => {
      if (settled) return
      settled = true
      worker.terminate()
      agent.status = status
      agent.endedAt = Date.now()
      push({ type: 'agent', agent: snapshot(agent) })
      resolve()
    }
    const addLog = (kind: LogEntry['kind'], text: string, callId?: string) => {
      const entry: LogEntry = { id: uid('log'), at: Date.now(), kind, text, callId }
      agent.logs.push(entry)
      agent.tokens += estimateTokens(text)
      push({ type: 'log', agentId: agent.id, entry })
      push({ type: 'tokens', agentId: agent.id, tokens: agent.tokens })
    }

    register(() => {
      if (settled) return
      addLog('status', 'Cancelled by you.')
      settle('cancelled')
    })
    ctx.signal.addEventListener('abort', () => settle('cancelled'), { once: true })

    agent.status = 'running'
    agent.startedAt = Date.now()
    agent.logs = []
    agent.toolCalls = []
    agent.result = ''
    agent.citations = []
    agent.tokens = 0
    push({ type: 'agent', agent: snapshot(agent) })

    worker.onmessage = (event: MessageEvent<WorkerMessage>) => {
      const message = event.data
      if (settled) return
      if (message.type === 'log') addLog(message.kind, message.text, message.callId)
      else if (message.type === 'tool') {
        const index = agent.toolCalls.findIndex((c) => c.id === message.call.id)
        if (index === -1) {
          agent.toolCalls.push(message.call)
          onFirstTool()
        } else agent.toolCalls[index] = message.call
        push({ type: 'tool', agentId: agent.id, call: message.call })
      } else if (message.type === 'result') {
        agent.result = message.result
        agent.citations = message.citations
        agent.tokens += message.tokens
        push({ type: 'tokens', agentId: agent.id, tokens: agent.tokens })
        settle('done')
      } else if (message.type === 'error') {
        addLog('error', message.message)
        settle('error')
      }
    }
    worker.onerror = (event) => {
      addLog('error', event.message || 'The worker crashed.')
      settle('error')
    }

    const failure = ctx.simulation.failures && agent.attempt === 1 && Math.random() < 0.35
    worker.postMessage({
      type: 'run',
      agentId: agent.id,
      tool: agent.tool,
      task: agent.task,
      args: agent.args,
      files: projectFiles(ctx),
      prompt: ctx.prompt,
      failure,
    })
  })
}

async function* executeAgents(
  agents: SubAgent[],
  ctx: FlowContext,
  announceTools: boolean,
): AsyncGenerator<AgentEvent> {
  const channel = new Channel<AgentEvent>()
  const cancels = new Map<string, () => void>()
  const queue = [...agents]
  let active = 0
  let remaining = agents.length
  let toolsAnnounced = !announceTools

  controls.set(ctx.messageId, {
    cancelAgent: (id) => {
      const cancel = cancels.get(id)
      if (cancel) return cancel()
      const queued = queue.findIndex((a) => a.id === id)
      if (queued !== -1) {
        const [agent] = queue.splice(queued, 1) as [SubAgent]
        agent.status = 'cancelled'
        agent.endedAt = Date.now()
        channel.push({ type: 'agent', agent: snapshot(agent) })
        if (--remaining === 0) channel.close()
      }
    },
  })

  const pump = () => {
    while (active < LIMITS.workerPool && queue.length > 0) {
      const agent = queue.shift() as SubAgent
      active++
      void startAgent(
        agent,
        ctx,
        channel,
        () => {
          if (toolsAnnounced) return
          toolsAnnounced = true
          channel.push(phase('tools'))
        },
        (cancel) => cancels.set(agent.id, cancel),
      ).then(() => {
        active--
        cancels.delete(agent.id)
        if (--remaining === 0) channel.close()
        else pump()
      })
    }
  }
  if (agents.length === 0) channel.close()
  pump()

  try {
    for await (const event of channel) yield event
  } finally {
    controls.delete(ctx.messageId)
  }
}

function collectDocs(agents: SubAgent[]): Doc[] {
  const seen = new Set<string>()
  const docs: Doc[] = []
  for (const agent of agents) {
    if (agent.tool !== 'tavily.search' || agent.status !== 'done') continue
    for (const citation of agent.citations) {
      const doc = docForUrl(citation.url)
      if (doc && !seen.has(doc.id)) {
        seen.add(doc.id)
        docs.push(doc)
      }
    }
  }
  return docs.slice(0, 4)
}

function parseComputed(agents: SubAgent[]): Array<{ label: string; value: string }> {
  const rows: Array<{ label: string; value: string }> = []
  for (const agent of agents) {
    if (agent.tool !== 'code.exec' || agent.status !== 'done') continue
    for (const line of agent.result.split('\n')) {
      const cut = line.indexOf(': ')
      if (cut > 0) rows.push({ label: line.slice(0, cut), value: line.slice(cut + 2) })
    }
  }
  return rows
}

async function* summarize(agents: SubAgent[], ctx: FlowContext): AsyncGenerator<AgentEvent> {
  yield phase('summarize')
  if (!agents.some((a) => a.status === 'done')) {
    const reasons = agents.filter((a) => a.status === 'error').length
    throw new Error(reasons > 0 ? 'Every subagent failed, so there is nothing to summarize. Retry a step or run the task again.' : 'All subagents were cancelled.')
  }
  await sleep(jitter(250, 450), ctx.signal)
  const composed = composeAgentAnswer({
    prompt: ctx.prompt,
    format: ctx.format,
    attachments: ctx.attachments,
    searchDocs: collectDocs(agents),
    fileResults: agents.filter((a) => a.tool === 'fs.read' && a.status === 'done').map((a) => ({ name: String(a.args.path), summary: a.result })),
    computed: parseComputed(agents),
    failures: agents.filter((a) => a.status === 'error').map((a) => ({ task: a.task, message: a.logs.findLast((l) => l.kind === 'error')?.text ?? 'an unknown error' })),
  })
  yield* streamText(composed.markdown, ctx)
  const items: Citation[] = composed.citations
  if (items.length) yield { type: 'citations', items }

  if (ctx.project && ctx.runtime.memory) {
    const line = buildMemoryLine(composed.markdown, ctx.chatTitle)
    yield { type: 'memory', line: line && !isDuplicateMemory(ctx.project.memory, line, ctx.runtime.memoryDedupe) ? line : null }
  }
}

export async function* runAgentFlow(ctx: FlowContext): AsyncGenerator<AgentEvent> {
  const started = Date.now()
  yield phase('planning')
  await sleep(jitter(350, 650), ctx.signal)

  const tasks = planTask({
    prompt: ctx.prompt,
    attachments: ctx.attachments,
    hasMemory: Boolean(ctx.project && (ctx.project.memory.trim() || ctx.project.instruction.trim())),
    webSearch: ctx.runtime.webSearch,
  })
  yield { type: 'plan', steps: tasks.map((t) => t.sentence) }

  yield phase('decompose')
  await sleep(jitter(250, 450), ctx.signal)
  const agents: SubAgent[] = tasks.map((task) => ({
    id: uid('agent'),
    parentChatId: ctx.chatId,
    messageId: ctx.messageId,
    task: task.sentence,
    tool: task.tool,
    args: task.args,
    status: 'queued',
    logs: [],
    toolCalls: [],
    result: '',
    citations: [],
    tokens: 0,
    attempt: 1,
  }))
  for (const agent of agents) {
    yield { type: 'agent', agent: snapshot(agent) }
    await sleep(60, ctx.signal)
  }

  yield phase('subagents')
  yield* executeAgents(agents, ctx, true)
  if (ctx.signal.aborted) throw new AbortError()

  yield* summarize(agents, ctx)
  yield { type: 'done', durationMs: Date.now() - started }
}

export async function* retryAgentFlow(ctx: FlowContext, agents: SubAgent[], agentId: string): AsyncGenerator<AgentEvent> {
  const started = Date.now()
  const target = agents.find((a) => a.id === agentId)
  if (!target) throw new Error('That step no longer exists.')
  target.attempt += 1
  target.status = 'queued'
  target.logs = []
  target.toolCalls = []
  target.result = ''
  target.citations = []
  target.tokens = 0
  target.startedAt = undefined
  target.endedAt = undefined

  yield phase('subagents')
  yield { type: 'agent', agent: snapshot(target) }
  yield* executeAgents([target], ctx, true)
  if (ctx.signal.aborted) throw new AbortError()
  yield* summarize(agents, ctx)
  yield { type: 'done', durationMs: Date.now() - started }
}
