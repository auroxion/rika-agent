import type {
  AgentEvent, AgentTask, BotLog, BotMemory, Chat, Message, MemoryScope, Mode, NewChatInput,
  NewSkillInput, NewTelegramBotInput, Project, SearchHit, Skill, StreamOptions, SubAgent, TelegramBot,
  TelegramBotPreview,
} from './types'

export interface ImportSummary {
  chats: number
  messages: number
  projects: number
  skills: number
  bots: number
}

export interface ApiClient {
  chats: {
    list(): Promise<Chat[]>
    create(input?: NewChatInput): Promise<Chat>
    get(id: string): Promise<Chat | null>
    /** Tells the backend a ghost chat is open. Call the returned function when it closes. */
    keepAlive(id: string): () => void
    update(id: string, patch: Partial<Pick<Chat, 'title' | 'mode' | 'memoryScope'>>): Promise<Chat>
    delete(id: string): Promise<void>
    fork(id: string, uptoMessageId: string): Promise<Chat>
  }
  messages: {
    list(chatId: string): Promise<Message[]>
    stream(chatId: string, prompt: string, mode: Mode, options?: StreamOptions): ReadableStream<AgentEvent>
    /** Re-run a stored user message, for a reply that failed. */
    retry(chatId: string, userMessageId: string, options?: StreamOptions): ReadableStream<AgentEvent>
    truncateFrom(chatId: string, messageId: string): Promise<void>
  }
  agents: {
    run(task: AgentTask): AsyncIterable<AgentEvent>
    listForChat(chatId: string): Promise<SubAgent[]>
    cancel(messageId: string, agentId: string): void
    retry(messageId: string, agentId: string, options?: StreamOptions): ReadableStream<AgentEvent>
  }
  projects: {
    list(): Promise<Project[]>
    get(id: string): Promise<Project | null>
    create(name: string): Promise<Project>
    update(id: string, patch: Partial<Pick<Project, 'name' | 'instruction' | 'memory'>>): Promise<Project>
    delete(id: string): Promise<void>
    addChat(projectId: string, chatId: string, folderId?: string): Promise<void>
    removeChat(projectId: string, chatId: string): Promise<void>
    setChatMemory(chatId: string, scope: MemoryScope): Promise<void>
    addFolder(projectId: string, name: string, parentId: string | null): Promise<Project>
    renameFolder(projectId: string, folderId: string, name: string): Promise<Project>
    deleteFolder(projectId: string, folderId: string): Promise<Project>
  }
  skills: {
    list(): Promise<Skill[]>
    add(input: NewSkillInput): Promise<Skill>
    update(id: string, patch: Partial<Omit<Skill, 'id' | 'source'>>): Promise<Skill>
    remove(id: string): Promise<void>
  }
  bots: {
    list(): Promise<TelegramBot[]>
    get(id: string): Promise<TelegramBot | null>
    createTelegram(input: NewTelegramBotInput): Promise<TelegramBot>
    /** Read a token's own handle and name from Telegram, so the wizard never asks. */
    preview(token: string): Promise<TelegramBotPreview>
    /** What this bot remembers. A bot with its own memory shows only its own notes. */
    memory(id: string): Promise<BotMemory>
    update(
      id: string,
      patch: Partial<
        Pick<
          TelegramBot,
          | 'name'
          | 'username'
          | 'agentName'
          | 'prompt'
          | 'skillIds'
          | 'ownerIds'
          | 'groupReplyMode'
          | 'memoryMode'
          | 'enabled'
        >
      > & {
        token?: string
      },
    ): Promise<TelegramBot>
    /** Start polling for this bot, enabling it first if it was stopped. */
    start(id: string): Promise<TelegramBot>
    /** Stop polling without deleting the bot. */
    stop(id: string): Promise<TelegramBot>
    delete(id: string): Promise<void>
    sendTest(botId: string, text: string): Promise<BotLog[]>
    logs(botId: string): Promise<BotLog[]>
  }
  search: {
    query(q: string): Promise<SearchHit[]>
  }
  secrets: {
    put(id: string, value: string): Promise<void>
    get(id: string): Promise<string | null>
    remove(id: string): Promise<void>
    removeWithPrefix(prefix: string): Promise<void>
  }
  data: {
    exportAll(): Promise<string>
    /** Replaces all stored chats, projects, skills and bots with the contents of an export. Secrets are never part of an export. */
    importAll(json: string): Promise<ImportSummary>
    clearAll(): Promise<void>
  }
}

export type ApiErrorCode = 'validation' | 'not_found' | 'conflict' | 'network' | 'auth' | 'locked' | 'unsupported'

export class ApiError extends Error {
  readonly code: ApiErrorCode
  readonly fields?: Record<string, string>

  constructor(code: ApiErrorCode, message: string, fields?: Record<string, string>) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.fields = fields
  }
}
