export type Mode = 'auto' | 'fast' | 'agent'
export type MemoryScope = 'none' | 'project'
export type AgentStatus = 'queued' | 'running' | 'done' | 'error' | 'cancelled'
export type MessageStatus = 'streaming' | 'done' | 'error' | 'cancelled'
export type Phase = 'planning' | 'decompose' | 'subagents' | 'tools' | 'summarize'
export type ToolName = 'tavily.search' | 'code.exec' | 'fs.read'
export type SkillFormat = 'default' | 'bullets' | 'review' | 'table' | 'steps'

export interface Attachment {
  id: string
  name: string
  size: number
  mime: string
  /** Text and code files are read; images and PDFs arrive as base64 bytes. */
  text: string
  base64?: string
}

export interface Citation {
  id: number
  title: string
  url: string
  domain: string
  snippet: string
}

export interface ToolCall {
  id: string
  name: ToolName
  args: Record<string, unknown>
  display: string
  status: 'running' | 'done' | 'error'
  output?: unknown
  error?: string
  startedAt: number
  durationMs?: number
}

export interface LogEntry {
  id: string
  at: number
  kind: 'thinking' | 'tool_call' | 'observation' | 'status' | 'error'
  text: string
  callId?: string
}

export interface SubAgent {
  id: string
  parentChatId: string
  messageId: string
  task: string
  tool: ToolName
  args: Record<string, unknown>
  status: AgentStatus
  logs: LogEntry[]
  toolCalls: ToolCall[]
  result: string
  citations: Citation[]
  tokens: number
  attempt: number
  startedAt?: number
  endedAt?: number
}

export interface Trace {
  plan: string[]
  phases: Partial<Record<Phase, number>>
  agentIds: string[]
  startedAt: number
  endedAt?: number
  memoryLine?: string | null
}

export interface Message {
  id: string
  chatId: string
  role: 'user' | 'assistant'
  content: string
  mode: Mode
  status: MessageStatus
  createdAt: number
  editedAt?: number
  attachments?: Attachment[]
  citations?: Citation[]
  skillIds?: string[]
  trace?: Trace
  error?: string
}

export interface Chat {
  id: string
  title: string
  projectId?: string
  folderId?: string
  mode: Mode
  memoryScope: MemoryScope
  /** The saved system prompt pinned to this chat, if the bridge has one. */
  promptId?: string
  /** A ghost chat is never listed, searched, exported or remembered, and is deleted when it is closed. */
  ghost?: boolean
  /** The bot this chat belonged to, once it was deleted: readable, but nothing can answer. */
  deadBotId?: string
  createdAt: number
  updatedAt: number
}

export interface Folder {
  id: string
  name: string
  parentId: string | null
}

export interface Project {
  id: string
  name: string
  folders: Folder[]
  instruction: string
  memory: string
  chatIds: string[]
  createdAt: number
  updatedAt: number
}

export interface Skill {
  id: string
  name: string
  description: string
  prompt: string
  trigger: string
  source: 'built-in' | 'custom'
  enabled: boolean
  format: SkillFormat
}

/** Live state of the host that is polling Telegram for one bot. */
export interface BotStatus {
  state: 'stopped' | 'polling' | 'error' | string
  detail?: string | null
  startedAt?: string | null
  lastUpdateAt?: string | null
  lastError?: string | null
  activeRuns?: number
  messagesIn?: number
  messagesOut?: number
}

/** Whether a bot reads the memory of the Aira the user chats with, or its own. */
export type BotMemoryMode = 'shared' | 'independent'

/** What a bot remembers, read from the memory it actually writes to. */
export interface BotMemory {
  mode: BotMemoryMode
  total: number
  entries: Array<{
    node_id: string
    path: string
    name: string
    scope: string
    kind: string
    revision: number
    deleted: boolean
    consent_state: string
  }>
}

/** A token's own bot, as Telegram describes it. */
export interface TelegramBotPreview {
  username: string
  name: string
}

export interface TelegramBot {
  id: string
  name: string
  username: string
  tokenMasked: string
  /** How updates arrive. Aira ships Telegram long polling. */
  transport: string
  /** The agent the bot speaks as inside its conversations. */
  agentName: string
  prompt: string
  skillIds: string[]
  /** Telegram user ids allowed to talk to the bot. Empty means setup mode. */
  ownerIds: string[]
  /**
   * How the bot behaves in a group: `addressed` answers only when it is named,
   * replied to or commanded, `every-message` follows the whole group.
   */
  groupReplyMode: BotGroupReplyMode
  /**
   * `shared` remembers what Aira remembers; `independent` keeps a memory of its
   * own, sealed in both directions from the chats here.
   */
  memoryMode: BotMemoryMode
  enabled: boolean
  status: BotStatus
  createdAt: number
  updatedAt: number
  stats: { last24h: number; total: number }
}

export interface BotLog {
  id: string
  botId: string
  direction: 'in' | 'out'
  method: string
  payload: unknown
  at: number
}

export interface SearchHit {
  kind: 'chat' | 'project' | 'skill' | 'bot'
  id: string
  title: string
  subtitle?: string
  score: number
}

/** A question, confirm, choice, form or progress card the bridge is waiting on. */
export interface Block {
  id: string
  type: 'question' | 'form' | 'confirm' | 'choice' | 'progress' | string
  payload: Record<string, unknown>
}

export type AgentEvent =
  | { type: 'start'; userMessageId: string; assistantMessageId: string }
  | { type: 'title'; title: string }
  | { type: 'phase'; phase: Phase; at: number }
  | { type: 'plan'; steps: string[] }
  | { type: 'agent'; agent: SubAgent }
  | { type: 'log'; agentId: string; entry: LogEntry }
  | { type: 'tool'; agentId: string; call: ToolCall }
  | { type: 'tokens'; agentId: string; tokens: number }
  | { type: 'token'; text: string }
  | { type: 'citations'; items: Citation[] }
  | { type: 'memory'; line: string | null }
  | { type: 'done'; durationMs: number }
  | { type: 'block'; block: Block }
  | { type: 'cancelled' }
  | { type: 'error'; message: string }

export interface SimulationOptions {
  failures: boolean
  speed: 'natural' | 'fast'
}

/** Settings that change what a run does. Everything else about a run is fixed by the request. */
export interface RuntimeOptions {
  titles: boolean
  memory: boolean
  webSearch: boolean
  /** Share of matching words above which a new memory line counts as a duplicate. */
  memoryDedupe: number
}

export const DEFAULT_RUNTIME: RuntimeOptions = { titles: true, memory: true, webSearch: true, memoryDedupe: 0.8 }

export interface StreamOptions {
  runtime?: RuntimeOptions
  signal?: AbortSignal
  skillIds?: string[]
  attachments?: Attachment[]
  skipUserMessage?: boolean
  simulation?: SimulationOptions
  /** Re-run this stored user message instead of sending a new one (the bridge's retry_message frame). */
  retryUserMessageId?: string
}

export interface AgentTask {
  chatId: string
  messageId: string
  prompt: string
  attachments?: Attachment[]
  skillIds?: string[]
  signal?: AbortSignal
  simulation?: SimulationOptions
  persist?: boolean
}

export interface NewChatInput {
  title?: string
  mode?: Mode
  projectId?: string
  folderId?: string
  ghost?: boolean
}

export interface NewSkillInput {
  name: string
  description: string
  prompt: string
  trigger: string
  format: SkillFormat
}

export type BotGroupReplyMode = 'addressed' | 'every-message'

export interface NewTelegramBotInput {
  name: string
  username: string
  token: string
  agentName?: string
  prompt: string
  skillIds: string[]
  ownerIds?: string[]
  groupReplyMode?: BotGroupReplyMode
  memoryMode?: BotMemoryMode
}
