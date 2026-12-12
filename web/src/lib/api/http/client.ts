import { ApiError, type ApiClient } from '../client'
import type {
  AgentEvent, BotLog, BotMemory, Chat, MemoryScope, Message, Mode, NewChatInput, NewSkillInput,
  NewTelegramBotInput, Project, SearchHit, Skill, SkillFormat, StreamOptions, TelegramBot,
} from '../types'
import { bridgeFetch } from '../../bridge/rest'
import { BridgeSocket } from '../../bridge/socket'
import { registerSocket } from '../../bridge/blocks'
import type { Block } from '../types'
import type { BridgeConfig } from '../../bridge/config'

interface BridgeConversation {
  id: string
  title: string
  pinned_model_id?: string | null
  created_at: string
  updated_at: string
  archived_at?: string | null
  project_id?: string | null
  folder_id?: string | null
  memory_scope?: string | null
  prompt_id?: string | null
  /** Set once the bot this conversation belonged to was deleted. */
  dead_bot_id?: string | null
}

interface BridgeSkill {
  id: string
  name: string
  description: string
  prompt: string
  trigger: string
  format: string
  source: string
  enabled: boolean
}

interface BridgeMessage {
  id: string
  role: string
  content: string
  sequence: number
  status: string
  failure_code?: string | null
  /** provider/model that answered, recorded by the bridge when the run completes */
  model?: string | null
  created_at: string
}

interface ConversationList {
  conversations: BridgeConversation[]
}

interface MessagePage {
  messages: BridgeMessage[]
  page: { after_sequence: number; next_sequence: number; has_more: boolean }
}

interface BridgeBot {
  id: string
  name: string
  username: string
  tokenMasked: string
  transport: string
  agentName: string
  prompt: string
  skillIds: string[]
  ownerIds: string[]
  groupReplyMode?: string
  memoryMode?: string
  enabled: boolean
  status: {
    state: string
    detail?: string | null
    startedAt?: string | null
    lastUpdateAt?: string | null
    lastError?: string | null
    activeRuns?: number
    messagesIn?: number
    messagesOut?: number
  }
  stats: { last24h: number; total: number }
  createdAt: string
  updatedAt: string
}

interface BridgeBotLog {
  id: string
  botId: string
  direction: 'in' | 'out'
  method: string
  payload: unknown
  at: number
}

function time(value: string | undefined): number {
  const parsed = value ? Date.parse(value) : NaN
  return Number.isFinite(parsed) ? parsed : Date.now()
}

interface BridgeProject {
  id: string
  name: string
  instruction: string
  memory: string
  created_at: string
  updated_at: string
  folders: Array<{ id: string; name: string; parent_id: string | null }>
  chat_ids: string[]
}

function toProject(record: BridgeProject): Project {
  return {
    id: record.id,
    name: record.name,
    instruction: record.instruction,
    memory: record.memory,
    folders: (record.folders ?? []).map((folder) => ({ id: folder.id, name: folder.name, parentId: folder.parent_id })),
    chatIds: record.chat_ids ?? [],
    createdAt: time(record.created_at),
    updatedAt: time(record.updated_at),
  }
}

const SKILL_FORMATS: SkillFormat[] = ['default', 'bullets', 'review', 'table', 'steps']

function toSkill(record: BridgeSkill): Skill {
  return {
    id: record.id,
    name: record.name,
    description: record.description,
    prompt: record.prompt,
    trigger: record.trigger,
    source: record.source === 'custom' ? 'custom' : 'built-in',
    enabled: record.enabled !== false,
    format: SKILL_FORMATS.includes(record.format as SkillFormat) ? (record.format as SkillFormat) : 'default',
  }
}

async function projectList(config: BridgeConfig): Promise<BridgeProject[]> {
  const body = await bridgeFetch<{ projects: BridgeProject[] }>(config, '/api/projects')
  return body.projects ?? []
}

/** Bridge bot records carry ISO timestamps; the UI works in epoch milliseconds. */
function toBot(record: BridgeBot): TelegramBot {
  return {
    id: record.id,
    name: record.name,
    username: record.username,
    tokenMasked: record.tokenMasked,
    transport: record.transport,
    agentName: record.agentName,
    prompt: record.prompt,
    skillIds: record.skillIds ?? [],
    ownerIds: record.ownerIds ?? [],
    // An older bridge does not know the field; addressed is what it did anyway.
    groupReplyMode: record.groupReplyMode === 'every-message' ? 'every-message' : 'addressed',
    // Same rule for memory: an older bridge shares Aira's memory, which is the default.
    memoryMode: record.memoryMode === 'independent' ? 'independent' : 'shared',
    enabled: record.enabled,
    status: { ...record.status, state: record.status?.state ?? 'stopped' },
    createdAt: time(record.createdAt),
    updatedAt: time(record.updatedAt),
    stats: record.stats ?? { last24h: 0, total: 0 },
  }
}

function toBotLog(record: BridgeBotLog): BotLog {
  return { id: record.id, botId: record.botId, direction: record.direction, method: record.method, payload: record.payload, at: record.at }
}

function toChat(record: BridgeConversation): Chat {
  return {
    id: record.id,
    title: record.title,
    // The bridge routes each message itself, so a chat has no fixed mode. Auto is
    // what it actually does; the transcript keeps the mode each message was sent in.
    mode: 'auto',
    // The bridge stores which project and folder a chat belongs to, and whether it
    // shares that project's memory, so those survive a reload and reach the run.
    projectId: record.project_id ?? undefined,
    folderId: record.folder_id ?? undefined,
    memoryScope: record.memory_scope === 'project' ? 'project' : 'none',
    promptId: record.prompt_id ?? undefined,
    deadBotId: record.dead_bot_id ?? undefined,
    createdAt: time(record.created_at),
    updatedAt: time(record.updated_at),
  }
}

/** Same rule the bridge uses when it creates a conversation from a first message. */
function titleFromFirstMessage(text: string): string {
  return text.replace(/\s+/g, ' ').trim().slice(0, 96)
}

function statusOf(record: BridgeMessage): Message['status'] {
  if (record.status === 'completed' || record.status === 'complete') return 'done'
  if (record.status === 'cancelled') return 'cancelled'
  if (record.status === 'failed' || record.failure_code) return 'error'
  // A row left at "streaming" is history, not a live run: the socket owns the
  // live state and the store refreshes from the bridge when a run ends.
  return 'done'
}

function toMessage(record: BridgeMessage, chatId: string): Message {
  return {
    id: record.id,
    chatId,
    role: record.role === 'user' ? 'user' : 'assistant',
    content: record.content,
    // The bridge does not store the mode a message was sent in; auto is what it did.
    mode: 'auto',
    status: statusOf(record),
    createdAt: time(record.created_at),
    error: record.failure_code ?? undefined,
  }
}

/** Chat turns only: tool and system rows are not part of the conversation view. */
function isChatRole(role: string): boolean {
  return role === 'user' || role === 'assistant'
}

/**
 * The bridge-backed client. Chat history, streaming and forks come from the
 * local Aira bridge; everything the bridge has no endpoint for yet (projects,
 * skills, bots, secrets, local data export) stays on the demo client so those
 * pages keep working instead of turning into errors.
 */
export function createBridgeClient(config: BridgeConfig): ApiClient {
  async function conversations(): Promise<BridgeConversation[]> {
    const body = await bridgeFetch<ConversationList>(config, '/api/conversations')
    return body.conversations
  }

  /**
   * One conversation by id.
   *
   * This used to list every conversation and look for the id in the answer, and
   * the list is a sidebar view: it leaves out chats with no messages. A chat
   * created a second ago is exactly that, so opening it answered "not found" and
   * the first message of a new chat was never sent. The bridge answers for one
   * conversation directly now, drafts included.
   */
  async function find(id: string): Promise<BridgeConversation | null> {
    try {
      const body = await bridgeFetch<{ conversation: BridgeConversation }>(
        config,
        `/api/conversations/${encodeURIComponent(id)}`,
      )
      return body.conversation ?? null
    } catch (error) {
      if (error instanceof ApiError && error.code === 'not_found') return null
      throw error
    }
  }

  async function history(chatId: string): Promise<Message[]> {
    const collected: BridgeMessage[] = []
    let after = 0
    for (let guard = 0; guard < 40; guard += 1) {
      const page = await bridgeFetch<MessagePage>(
        config,
        `/api/conversations/${encodeURIComponent(chatId)}/messages?after_sequence=${after}&limit=250`,
      )
      // An older bridge can answer with no page body at all; treat that as the
      // end of the transcript instead of throwing over an empty array.
      collected.push(...(page.messages ?? []))
      if (!page.page?.has_more) break
      after = page.page.next_sequence
    }
    return collected.filter((item) => isChatRole(item.role)).map((item) => toMessage(item, chatId))
  }

  function stream(chatId: string, prompt: string, mode: Mode, options?: StreamOptions): ReadableStream<AgentEvent> {
    let socket: BridgeSocket | null = null
    let detach: () => void = () => {}
    let closed = false
    let assistantId = ''

    return new ReadableStream<AgentEvent>({
      start(controller) {
        const push = (event: AgentEvent) => {
          if (closed) return
          try {
            controller.enqueue(event)
          } catch {
            closed = true
          }
        }
        let release: () => void = () => {}
        const finish = () => {
          if (closed) return
          closed = true
          detach()
          release()
          socket?.close()
          try {
            controller.close()
          } catch {
            /* already closed */
          }
        }

        const bridge = new BridgeSocket(config)
        socket = bridge
        release = registerSocket(chatId, bridge, 'run')
        detach = bridge.onFrame((frame) => {
          switch (frame.type) {
            case 'message_started':
              assistantId = `pending-assistant-${Date.now()}`
              push({ type: 'start', userMessageId: String(frame.user_message_id ?? ''), assistantMessageId: assistantId })
              break
            case 'message_delta':
              push({ type: 'token', text: String(frame.content ?? '') })
              break
            case 'message_complete':
              push({ type: 'done', durationMs: 0 })
              finish()
              void maybeTitle(chatId, prompt)
              break
            case 'message_failed':
              push({ type: 'error', message: failureText(frame) })
              finish()
              break
            case 'message_cancelled':
              push({ type: 'cancelled' })
              finish()
              break
            case 'block':
              push({ type: 'block', block: frame.block as Block })
              break
            case 'message':
              // Slash-command replies arrive as one informational frame.
              if (frame.final) {
                push({ type: 'token', text: String(frame.content ?? '') })
                push({ type: 'done', durationMs: 0 })
                finish()
              } else {
                push({ type: 'token', text: String(frame.content ?? '') })
              }
              break
            case 'error':
              push({ type: 'error', message: String(frame.message ?? 'The bridge reported an error.') })
              finish()
              break
            default:
              // Activity, terminal, lens and plan frames carry the work trace the
              // UI does not render yet; they must not end the run.
              break
          }
        })

        options?.signal?.addEventListener(
          'abort',
          () => {
            socket?.send({ type: 'cancel', chat_id: chatId })
            push({ type: 'cancelled' })
            finish()
          },
          { once: true },
        )

        void (async () => {
          try {
            // The composer only keeps text, so the bytes it sends are the text it
            // read. The bridge stores them in the chat workspace and injects them
            // into this run, the same path a file picked on the host takes.
            const uploads = options?.skipUserMessage ? [] : options?.attachments ?? []
            for (const attachment of uploads) {
              await bridgeFetch<unknown>(config, '/api/attachments/upload', {
                method: 'POST',
                body: JSON.stringify({
                  chat_id: chatId,
                  filename: attachment.name,
                  media_type: attachment.mime || 'text/plain',
                  data_base64: attachment.base64 ?? toBase64(attachment.text),
                }),
              })
            }
            await bridge.connect()
            if (closed) return
            if (options?.retryUserMessageId) {
              // The bridge re-runs the stored user message and streams a new answer.
              // Nothing is truncated: the failed reply stays in the transcript.
              bridge.send({ type: 'retry_message', chat_id: chatId, user_message_id: options.retryUserMessageId })
              return
            }
            bridge.send({ type: 'message', chat_id: chatId, text: prompt, mode, skill_ids: options?.skillIds ?? [] })
          } catch (error) {
            push({ type: 'error', message: error instanceof Error ? error.message : 'The bridge is not reachable.' })
            finish()
          }
        })()
      },
      cancel() {
        closed = true
        detach()
        socket?.close()
      },
    })
  }

  /**
   * A chat created before its first message is titled "New chat" by the client,
   * because the prompt does not exist yet. Once the first reply lands, adopt the
   * bridge's own naming rule so both creation paths look the same in the sidebar.
   */
  async function maybeTitle(chatId: string, prompt: string): Promise<void> {
    try {
      const record = await find(chatId)
      if (!record || record.title !== 'New chat') return
      const title = titleFromFirstMessage(prompt)
      if (!title) return
      await bridgeFetch<unknown>(config, `/api/conversations/${encodeURIComponent(chatId)}`, {
        method: 'PUT',
        body: JSON.stringify({ title }),
      })
    } catch {
      /* naming is cosmetic: never surface a failure here */
    }
  }

  return {
    // Secrets live in the OS keyring, which is where the bridge's own provider
    // path reads them. They used to be kept in browser storage while the runtime
    // read the keyring, so a key typed here was never the key a call used.
    secrets: {
      put: async (id: string, value: string) => {
        if (!id || id.length > 120) throw new ApiError('validation', 'The secret name is not valid.')
        if (!value || value.length > 4096) throw new ApiError('validation', 'The secret value is empty or too long.')
        await bridgeFetch(config, `/api/secrets/${encodeURIComponent(id)}`, {
          method: 'PUT',
          body: JSON.stringify({ value }),
        })
      },
      get: async (id: string) => {
        const body = await bridgeFetch<{ value: string | null }>(config, `/api/secrets/${encodeURIComponent(id)}`)
        return body.value ?? null
      },
      remove: async (id: string) => {
        await bridgeFetch(config, `/api/secrets/${encodeURIComponent(id)}`, { method: 'DELETE' })
      },
      removeWithPrefix: async (prefix: string) => {
        if (!prefix) return
        await bridgeFetch(config, `/api/secrets?prefix=${encodeURIComponent(prefix)}`, { method: 'DELETE' })
      },
    },
    data: {
      exportAll: async () => {
        const body = await bridgeFetch<{ data: string }>(config, '/api/data/export')
        return body.data
      },
      // Restoring is the recovery workflow, which reads an archive from this
      // machine and asks for its own confirmation. The bridge answers 501 with
      // that sentence and the panel shows it rather than pretending to import.
      importAll: async () => {
        throw new ApiError(
          'unsupported',
          'Aira restores data from a recovery archive on this machine, not from a pasted bundle. Use the recovery import in the desktop app.',
        )
      },
      clearAll: async () => {
        throw new ApiError(
          'unsupported',
          'Aira does not erase its database from this panel. Delete the app data directory to start over.',
        )
      },
    },
    chats: {
      list: async () => (await conversations()).map(toChat),
      create: async (input?: NewChatInput) => {
        const title = input?.title?.trim() || 'New chat'
        const body = await bridgeFetch<{ conversation: BridgeConversation }>(config, '/api/conversations', {
          method: 'POST',
          body: JSON.stringify({
            title,
            project_id: input?.projectId ?? null,
            folder_id: input?.folderId ?? null,
          }),
        })
        return toChat(body.conversation)
      },
      get: async (id: string) => {
        const record = await find(id)
        return record ? toChat(record) : null
      },
      // Ghost chats are a local-only idea; the bridge has no equivalent, so the
      // chat simply behaves like a normal one.
      keepAlive: () => () => {},
      update: async (id: string, patch: Partial<Pick<Chat, 'title' | 'mode' | 'memoryScope'>>) => {
        const record = await find(id)
        if (!record) throw new ApiError('not_found', 'That chat is no longer in the bridge.')
        const title = patch.title ?? record.title
        const body = await bridgeFetch<{ conversation: BridgeConversation }>(config, `/api/conversations/${encodeURIComponent(id)}`, {
          method: 'PUT',
          body: JSON.stringify({ title }),
        })
        return { ...toChat(body.conversation), mode: patch.mode ?? 'auto', memoryScope: patch.memoryScope ?? 'none' }
      },
      delete: async (id: string) => {
        await bridgeFetch<unknown>(config, `/api/conversations/${encodeURIComponent(id)}`, { method: 'DELETE' })
      },
      fork: async (id: string, uptoMessageId: string) => {
        const body = await bridgeFetch<{ conversation: BridgeConversation }>(
          config,
          `/api/conversations/${encodeURIComponent(id)}/fork`,
          { method: 'POST', body: JSON.stringify({ message_id: uptoMessageId }) },
        )
        return toChat(body.conversation)
      },
    },
    messages: {
      list: history,
      stream,
      retry: (chatId: string, userMessageId: string, options?: StreamOptions) =>
        stream(chatId, '', 'auto', { ...options, retryUserMessageId: userMessageId }),
      truncateFrom: async () => {
        // Editing an earlier message needs a bridge endpoint that does not exist
        // yet (the bridge can retry the last user message, not cut history).
        throw new ApiError('unsupported', 'Editing earlier messages is not wired to the bridge yet.')
      },
    },
    agents: {
      run: () => {
        throw new ApiError('unsupported', 'Sub-agents are not exposed by the bridge yet.')
      },
      listForChat: async () => [],
      cancel: () => {},
      retry: () => {
        throw new ApiError('unsupported', 'Sub-agent retry is not exposed by the bridge yet.')
      },
    },
    projects: {
      // Projects live in the bridge now, so a project's instructions reach the run
      // that reads them instead of sitting in this tab.
      list: async () => (await projectList(config)).map(toProject),
      get: async (id: string) => {
        const body = await bridgeFetch<{ project: BridgeProject }>(config, `/api/projects/${encodeURIComponent(id)}`)
        return toProject(body.project)
      },
      create: async (name: string) => {
        const body = await bridgeFetch<{ project: BridgeProject }>(config, '/api/projects', {
          method: 'POST',
          body: JSON.stringify({ name }),
        })
        return toProject(body.project)
      },
      update: async (id: string, patch: Partial<Pick<Project, 'name' | 'instruction' | 'memory'>>) => {
        const body = await bridgeFetch<{ project: BridgeProject }>(config, `/api/projects/${encodeURIComponent(id)}`, {
          method: 'PUT',
          body: JSON.stringify(patch),
        })
        return toProject(body.project)
      },
      delete: async (id: string) => {
        await bridgeFetch<unknown>(config, `/api/projects/${encodeURIComponent(id)}`, { method: 'DELETE' })
      },
      addChat: async (projectId: string, chatId: string, folderId?: string) => {
        await bridgeFetch<unknown>(config, `/api/projects/${encodeURIComponent(projectId)}/conversations`, {
          method: 'POST',
          body: JSON.stringify({ conversation_id: chatId, folder_id: folderId ?? null }),
        })
      },
      removeChat: async (projectId: string, chatId: string) => {
        await bridgeFetch<unknown>(
          config,
          `/api/projects/${encodeURIComponent(projectId)}/conversations/${encodeURIComponent(chatId)}`,
          { method: 'DELETE' },
        )
      },
      setChatMemory: async (chatId: string, scope: MemoryScope) => {
        await bridgeFetch<unknown>(config, `/api/conversations/${encodeURIComponent(chatId)}/memory-scope`, {
          method: 'POST',
          body: JSON.stringify({ scope }),
        })
      },
      addFolder: async (projectId: string, name: string, parentId: string | null) => {
        await bridgeFetch<unknown>(config, `/api/projects/${encodeURIComponent(projectId)}/folders`, {
          method: 'POST',
          body: JSON.stringify({ name, parent_id: parentId }),
        })
        const body = await bridgeFetch<{ project: BridgeProject }>(config, `/api/projects/${encodeURIComponent(projectId)}`)
        return toProject(body.project)
      },
      renameFolder: async (projectId: string, folderId: string, name: string) => {
        await bridgeFetch<unknown>(
          config,
          `/api/projects/${encodeURIComponent(projectId)}/folders/${encodeURIComponent(folderId)}`,
          { method: 'PUT', body: JSON.stringify({ name }) },
        )
        const body = await bridgeFetch<{ project: BridgeProject }>(config, `/api/projects/${encodeURIComponent(projectId)}`)
        return toProject(body.project)
      },
      deleteFolder: async (projectId: string, folderId: string) => {
        await bridgeFetch<unknown>(
          config,
          `/api/projects/${encodeURIComponent(projectId)}/folders/${encodeURIComponent(folderId)}`,
          { method: 'DELETE' },
        )
        const body = await bridgeFetch<{ project: BridgeProject }>(config, `/api/projects/${encodeURIComponent(projectId)}`)
        return toProject(body.project)
      },
    },
    skills: {
      // Skills are SKILL.md files the bridge owns, so a trigger the composer offers
      // is one the run can actually activate.
      list: async () => {
        const body = await bridgeFetch<{ skills: BridgeSkill[] }>(config, '/api/skills')
        return (body.skills ?? []).map(toSkill)
      },
      add: async (input: NewSkillInput) => {
        const body = await bridgeFetch<{ skill: BridgeSkill }>(config, '/api/skills', {
          method: 'POST',
          body: JSON.stringify({
            name: input.name,
            trigger: input.trigger,
            description: input.description,
            prompt: input.prompt,
            format: input.format,
          }),
        })
        return toSkill(body.skill)
      },
      update: async (id: string, patch: Partial<Omit<Skill, 'id' | 'source'>>) => {
        const body = await bridgeFetch<{ skill: BridgeSkill }>(config, `/api/skills/${encodeURIComponent(id)}`, {
          method: 'PUT',
          body: JSON.stringify({
            name: patch.name,
            trigger: patch.trigger,
            description: patch.description,
            prompt: patch.prompt,
            format: patch.format,
            enabled: patch.enabled,
          }),
        })
        return toSkill(body.skill)
      },
      remove: async (id: string) => {
        await bridgeFetch<unknown>(config, `/api/skills/${encodeURIComponent(id)}`, { method: 'DELETE' })
      },
    },
    bots: {
      list: async () => {
        const body = await bridgeFetch<{ bots: BridgeBot[] }>(config, '/api/bots')
        return body.bots.map(toBot)
      },
      get: async (id: string) => {
        try {
          const body = await bridgeFetch<{ bot: BridgeBot }>(config, `/api/bots/${encodeURIComponent(id)}`)
          return toBot(body.bot)
        } catch (error) {
          if (error instanceof ApiError && error.code === 'not_found') return null
          throw error
        }
      },
      createTelegram: async (input: NewTelegramBotInput) => {
        const body = await bridgeFetch<{ bot: BridgeBot }>(config, '/api/bots', {
          method: 'POST',
          body: JSON.stringify({
            name: input.name,
            username: input.username,
            token: input.token,
            agentName: input.agentName,
            prompt: input.prompt,
            skillIds: input.skillIds,
            ownerIds: input.ownerIds ?? [],
            groupReplyMode: input.groupReplyMode ?? 'addressed',
            memoryMode: input.memoryMode ?? 'shared',
          }),
        })
        return toBot(body.bot)
      },
      preview: async (token: string) => {
        const body = await bridgeFetch<{ username: string; name: string }>(config, '/api/bots/telegram-preview', {
          method: 'POST',
          body: JSON.stringify({ token }),
        })
        return { username: body.username, name: body.name }
      },
      memory: async (id: string) => {
        const body = await bridgeFetch<BotMemory>(config, `/api/bots/${encodeURIComponent(id)}/memory`)
        return {
          mode: body.mode === 'independent' ? 'independent' : 'shared',
          total: body.total ?? 0,
          entries: body.entries ?? [],
        }
      },
      update: async (id: string, patch) => {
        const body = await bridgeFetch<{ bot: BridgeBot }>(config, `/api/bots/${encodeURIComponent(id)}`, {
          method: 'PUT',
          body: JSON.stringify(patch),
        })
        return toBot(body.bot)
      },
      start: async (id: string) => {
        const body = await bridgeFetch<{ bot: BridgeBot }>(config, `/api/bots/${encodeURIComponent(id)}/start`, {
          method: 'POST',
        })
        return toBot(body.bot)
      },
      stop: async (id: string) => {
        const body = await bridgeFetch<{ bot: BridgeBot }>(config, `/api/bots/${encodeURIComponent(id)}/stop`, {
          method: 'POST',
        })
        return toBot(body.bot)
      },
      delete: async (id: string) => {
        await bridgeFetch<unknown>(config, `/api/bots/${encodeURIComponent(id)}`, { method: 'DELETE' })
      },
      sendTest: async (botId: string, text: string) => {
        const body = await bridgeFetch<{ logs: BridgeBotLog[] }>(
          config,
          `/api/bots/${encodeURIComponent(botId)}/test`,
          { method: 'POST', body: JSON.stringify({ text }) },
        )
        return body.logs.map(toBotLog)
      },
      logs: async (botId: string) => {
        const body = await bridgeFetch<{ logs: BridgeBotLog[] }>(config, `/api/bots/${encodeURIComponent(botId)}/logs`)
        return body.logs.map(toBotLog)
      },
    },
    search: {
      // The bridge keeps an FTS index over every message, which is the only thing
      // that knows what was said in a chat this tab never loaded. Titles are
      // matched here because the bridge's search is message-only.
      query: async (q: string) => {
        const term = q.trim()
        if (!term) return []
        const [conversationsBody, messageBody] = await Promise.all([
          conversations(),
          bridgeFetch<{ hits: Array<{ message_id: string; conversation_id: string; conversation_title: string; snippet: string }> }>(
            config,
            `/api/search?q=${encodeURIComponent(term)}&limit=20`,
          ).catch(() => ({ hits: [] })),
        ])
        const hits: SearchHit[] = []
        const seen = new Set<string>()
        const lower = term.toLowerCase()
        for (const record of conversationsBody) {
          if (!record.title.toLowerCase().includes(lower)) continue
          seen.add(record.id)
          hits.push({ kind: 'chat', id: record.id, title: record.title, subtitle: 'Chat', score: 1 })
        }
        for (const hit of messageBody.hits) {
          hits.push({
            kind: 'chat',
            id: hit.conversation_id,
            title: hit.conversation_title || 'Chat',
            subtitle: hit.snippet,
            score: seen.has(hit.conversation_id) ? 0.5 : 0.75,
          })
        }
        return hits
      },
    },
  }
}

function toBase64(text: string): string {
  const bytes = new TextEncoder().encode(text)
  let binary = ''
  for (const byte of bytes) binary += String.fromCharCode(byte)
  return btoa(binary)
}

function failureText(frame: Record<string, unknown>): string {
  const error = frame.error
  if (error && typeof error === 'object' && 'message' in error) return String((error as { message?: unknown }).message ?? 'The reply failed.')
  if (typeof frame.message === 'string') return frame.message
  return 'The reply failed.'
}
