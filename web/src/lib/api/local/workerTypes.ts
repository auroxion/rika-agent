import type { Citation, LogEntry, ToolCall, ToolName } from '../types'

export interface WorkerFile {
  name: string
  text: string
}

export interface WorkerJob {
  type: 'run'
  agentId: string
  tool: ToolName
  task: string
  args: Record<string, unknown>
  files: WorkerFile[]
  prompt: string
  failure: boolean
}

export type WorkerMessage =
  | { type: 'log'; kind: LogEntry['kind']; text: string; callId?: string }
  | { type: 'tool'; call: ToolCall }
  | { type: 'result'; result: string; tokens: number; citations: Citation[] }
  | { type: 'error'; message: string }
