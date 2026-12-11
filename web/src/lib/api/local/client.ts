import Fuse from 'fuse.js'
import { ApiError, type ApiClient, type ImportSummary } from '../client'
import { emptyRun, reduceRun, type RunView } from '../../agent/reduce'
import type {
  AgentEvent, Attachment, BotLog, Chat, Message, MessageStatus, Mode, Project, SearchHit, Skill, SkillFormat,
  RuntimeOptions, SimulationOptions, StreamOptions, SubAgent, TelegramBot,
} from '../types'
import { DEFAULT_RUNTIME } from '../types'
import { composeFast } from './compose'
import { builtInSkills, db } from './db'
import { abandoned, holdGhost, openGhosts } from './ghostLock'
import { looksAgentic } from '../../chat/autoRoute'
import { appendMemory } from './memory'
import { retryAgentFlow, runAgentFlow, runFastFlow, cancelAgent, type FlowContext } from './runner'
import {
  assertValidBot, clampTelegramText, markdownToPlain, maskToken,
} from './telegram'
import { AbortError, latency, now, titleFromPrompt, truncate, uid } from './util'

const DEFAULT_SIMULATION: SimulationOptions = { failures: false, speed: 'natural' }
const FLUSH_INTERVAL_MS = 700

async function net<T>(fn: () => Promise<T>): Promise<T> {
  await latency()
  return fn()
}

function toStream(gen: AsyncGenerator<AgentEvent>, abort: AbortController): ReadableStream<AgentEvent> {
  return new ReadableStream<AgentEvent>({
    async pull(controller) {
      try {
        const { value, done } = await gen.next()
        if (done) controller.close()
        else controller.enqueue(value)
      } catch (error) {
        controller.error(error)
      }
    },
    async cancel() {
      abort.abort()
      await gen.return(undefined)
    },
  })
}

function linkSignal(external: AbortSignal | undefined, abort: AbortController): void {
  if (!external) return
  if (external.aborted) abort.abort()
  else external.addEventListener('abort', () => abort.abort(), { once: true })
}

/** Ghost chats only live while they are open, so any left behind by a closed tab are removed. */
async function purgeGhosts(): Promise<void> {
  const open = await openGhosts()
  const ghosts = (await db.chats.toArray())
    .filter((c) => c.ghost && (open ? !open.has(c.id) : abandoned(c.updatedAt, Date.now())))
    .map((c) => c.id)
  for (const id of ghosts) {
    await deleteMessages(await db.messages.where('chatId').equals(id).primaryKeys())
    await db.chats.delete(id)
  }
}

async function recoverStale(): Promise<void> {
  await purgeGhosts()
  await db.transaction('rw', db.messages, db.agents, async () => {
    for (const m of await db.messages.toArray()) {
      if (m.status === 'streaming') await db.messages.update(m.id, { status: 'cancelled' })
    }
    for (const a of await db.agents.toArray()) {
      if (a.status === 'running' || a.status === 'queued') await db.agents.update(a.id, { status: 'cancelled' })
    }
  })
}

const ready = recoverStale().catch(() => undefined)

async function persistRun(
  messageId: string,
  chatId: string,
  run: RunView,
  status: MessageStatus,
): Promise<void> {
  await db.transaction('rw', db.messages, db.agents, db.chats, async () => {
    const hasTrace = run.order.length > 0
    await db.messages.update(messageId, {
      content: run.content,
      citations: run.citations,
      status,
      error: run.error,
      trace: hasTrace
        ? {
            plan: run.plan,
            phases: run.phases,
            agentIds: run.order,
            startedAt: run.startedAt,
            endedAt: run.endedAt ?? Date.now(),
            memoryLine: run.memoryLine,
          }
        : undefined,
    })
    if (hasTrace) await db.agents.bulkPut(run.order.map((id) => run.agents[id] as SubAgent))
    await db.chats.update(chatId, { updatedAt: now() })
  })
}

async function applyMemory(projectId: string | undefined, line: string | null | undefined): Promise<void> {
  if (!projectId || !line) return
  const project = await db.projects.get(projectId)
  if (!project) return
  await db.projects.update(projectId, { memory: appendMemory(project.memory, line), updatedAt: now() })
}

async function skillFormat(skillIds: string[] | undefined): Promise<SkillFormat> {
  if (!skillIds?.length) return 'default'
  const skills = (await db.skills.bulkGet(skillIds)).filter((s): s is Skill => Boolean(s?.enabled))
  return skills.find((s) => s.format !== 'default')?.format ?? 'default'
}

async function flowContext(
  chat: Chat,
  messageId: string,
  prompt: string,
  attachments: Attachment[],
  skillIds: string[] | undefined,
  simulation: SimulationOptions,
  runtime: RuntimeOptions,
  signal: AbortSignal,
): Promise<FlowContext> {
  const project = !chat.ghost && chat.projectId && chat.memoryScope === 'project' ? await db.projects.get(chat.projectId) : undefined
  return {
    chatId: chat.id,
    chatTitle: chat.title,
    messageId,
    prompt,
    attachments,
    format: await skillFormat(skillIds),
    project: project ? { memory: project.memory, instruction: project.instruction } : null,
    simulation,
    runtime,
    signal,
  }
}

/** Drives a flow, persists progress, and re-emits the events to the caller. */
async function* record(
  flow: AsyncGenerator<AgentEvent>,
  base: RunView,
  chat: Chat,
  messageId: string,
  signal: AbortSignal,
): AsyncGenerator<AgentEvent> {
  let run = base
  let finished = false
  let lastFlush = 0
  try {
    for await (const event of flow) {
      run = reduceRun(run, event)
      if (event.type === 'done') break
      yield event
      if (Date.now() - lastFlush > FLUSH_INTERVAL_MS) {
        lastFlush = Date.now()
        await persistRun(messageId, chat.id, run, 'streaming')
      }
    }
    if (run.status !== 'done') run = reduceRun(run, { type: 'done', durationMs: Date.now() - run.startedAt })
    await persistRun(messageId, chat.id, run, 'done')
    await applyMemory(chat.projectId, run.memoryLine)
    finished = true
    yield { type: 'done', durationMs: (run.endedAt ?? Date.now()) - run.startedAt }
  } catch (error) {
    finished = true
    if (error instanceof AbortError || signal.aborted) {
      run = reduceRun(run, { type: 'cancelled' })
      await persistRun(messageId, chat.id, run, 'cancelled')
      yield { type: 'cancelled' }
    } else {
      const message = error instanceof Error ? error.message : 'Something went wrong.'
      run = reduceRun(run, { type: 'error', message })
      await persistRun(messageId, chat.id, run, 'error')
      yield { type: 'error', message }
    }
  } finally {
    if (!finished) {
      run = reduceRun(run, { type: 'cancelled' })
      await persistRun(messageId, chat.id, run, 'cancelled').catch(() => undefined)
    }
  }
}

async function* streamFlow(
  chatId: string,
  prompt: string,
  mode: Mode,
  options: StreamOptions,
  signal: AbortSignal,
): AsyncGenerator<AgentEvent> {
  await ready
  const chat = await db.chats.get(chatId)
  if (!chat) throw new ApiError('not_found', 'This chat no longer exists.')
  const attachments = options.attachments ?? []
  const createdUser = options.skipUserMessage ? null : now()
  const history = await db.messages.where('chatId').equals(chatId).toArray()

  let userMessageId: string
  if (createdUser !== null) {
    userMessageId = uid('msg')
    await db.messages.add({
      id: userMessageId,
      chatId,
      role: 'user',
      content: prompt,
      mode,
      status: 'done',
      createdAt: createdUser,
      attachments: attachments.length ? attachments : undefined,
      skillIds: options.skillIds?.length ? options.skillIds : undefined,
    })
  } else {
    const lastUser = history.filter((m) => m.role === 'user').sort((a, b) => a.createdAt - b.createdAt).at(-1)
    userMessageId = lastUser?.id ?? ''
  }

  const assistantId = uid('msg')
  await db.messages.add({ id: assistantId, chatId, role: 'assistant', content: '', mode, status: 'streaming', createdAt: now() })
  yield { type: 'start', userMessageId, assistantMessageId: assistantId }

  const isFirst = history.length === 0
  const patch: Partial<Chat> = { mode, updatedAt: now() }
  const runtime = options.runtime ?? DEFAULT_RUNTIME
  if (isFirst && runtime.titles && !chat.ghost && chat.title === 'New chat') {
    patch.title = titleFromPrompt(prompt)
    yield { type: 'title', title: patch.title }
  }
  await db.chats.update(chatId, patch)
  const current: Chat = { ...chat, ...patch }

  await latency(signal)
  const ctx = await flowContext(current, assistantId, prompt, attachments, options.skillIds, options.simulation ?? DEFAULT_SIMULATION, options.runtime ?? DEFAULT_RUNTIME, signal)
  const agentic = mode === 'agent' || (mode === 'auto' && looksAgentic(prompt))
  const flow = agentic ? runAgentFlow(ctx) : runFastFlow(ctx)
  yield* record(flow, emptyRun(assistantId), current, assistantId, signal)
}

async function* retryFlow(messageId: string, agentId: string, options: StreamOptions, signal: AbortSignal): AsyncGenerator<AgentEvent> {
  await ready
  const message = await db.messages.get(messageId)
  if (!message) throw new ApiError('not_found', 'This message no longer exists.')
  const chat = await db.chats.get(message.chatId)
  if (!chat) throw new ApiError('not_found', 'This chat no longer exists.')
  const messages = await db.messages.where('chatId').equals(chat.id).sortBy('createdAt')
  const prompt = messages.filter((m) => m.role === 'user' && m.createdAt < message.createdAt).at(-1)
  if (!prompt) throw new ApiError('not_found', 'The prompt for this reply is missing.')
  const agents = await db.agents.where('messageId').equals(messageId).toArray()
  const order = message.trace?.agentIds ?? []
  agents.sort((a, b) => order.indexOf(a.id) - order.indexOf(b.id))

  await db.messages.update(messageId, { status: 'streaming', content: '', error: undefined })
  const ctx = await flowContext(chat, messageId, prompt.content, prompt.attachments ?? [], prompt.skillIds, options.simulation ?? DEFAULT_SIMULATION, options.runtime ?? DEFAULT_RUNTIME, signal)
  const base: RunView = {
    ...emptyRun(messageId, message.trace?.startedAt ?? message.createdAt),
    plan: message.trace?.plan ?? [],
    phases: message.trace?.phases ?? {},
    agents: Object.fromEntries(agents.map((a) => [a.id, a])),
    order: agents.map((a) => a.id),
  }
  yield* record(retryAgentFlow(ctx, agents, agentId), base, chat, messageId, signal)
}

function sortedMessages(chatId: string): Promise<Message[]> {
  return db.messages.where('chatId').equals(chatId).sortBy('createdAt')
}

async function deleteMessages(ids: string[]): Promise<void> {
  if (ids.length === 0) return
  await db.transaction('rw', db.messages, db.agents, async () => {
    await db.messages.bulkDelete(ids)
    await db.agents.where('messageId').anyOf(ids).delete()
  })
}

function requireFound<T>(value: T | undefined | null, what: string): T {
  if (value === undefined || value === null) throw new ApiError('not_found', `${what} was not found.`)
  return value
}

export function createLocalApiClient(): ApiClient {
  return {
    chats: {
      list: () => net(async () => {
        await ready
        return (await db.chats.toArray()).filter((c) => !c.ghost).sort((a, b) => b.updatedAt - a.updatedAt)
      }),
      create: (input = {}) => net(async () => {
        await ready
        const stamp = now()
        const chat: Chat = {
          id: uid('chat'),
          title: input.title?.trim() || 'New chat',
          mode: input.mode ?? 'fast',
          projectId: input.ghost ? undefined : input.projectId,
          folderId: input.ghost ? undefined : input.folderId,
          memoryScope: input.projectId && !input.ghost ? 'project' : 'none',
          ghost: input.ghost ? true : undefined,
          createdAt: stamp,
          updatedAt: stamp,
        }
        await db.transaction('rw', db.chats, db.projects, async () => {
          await db.chats.add(chat)
          if (input.projectId && !input.ghost) {
            const project = requireFound(await db.projects.get(input.projectId), 'The project')
            await db.projects.update(project.id, { chatIds: [...project.chatIds, chat.id], updatedAt: stamp })
          }
        })
        return chat
      }),
      get: (id) => net(async () => (await db.chats.get(id)) ?? null),
      keepAlive: (id) => holdGhost(id),
      update: (id, patch) => net(async () => {
        const next = { ...patch, updatedAt: now() }
        const count = await db.chats.update(id, next)
        if (count === 0) throw new ApiError('not_found', 'This chat no longer exists.')
        return requireFound(await db.chats.get(id), 'The chat')
      }),
      delete: (id) => net(async () => {
        await db.transaction('rw', db.chats, db.messages, db.agents, db.projects, async () => {
          const chat = await db.chats.get(id)
          const messages = await db.messages.where('chatId').equals(id).primaryKeys()
          await deleteMessages(messages)
          await db.chats.delete(id)
          if (chat?.projectId) {
            const project = await db.projects.get(chat.projectId)
            if (project) await db.projects.update(project.id, { chatIds: project.chatIds.filter((c) => c !== id) })
          }
        })
      }),
      fork: (id, uptoMessageId) => net(async () => {
        const chat = requireFound(await db.chats.get(id), 'The chat')
        const messages = await sortedMessages(id)
        const cut = messages.findIndex((m) => m.id === uptoMessageId)
        if (cut === -1) throw new ApiError('not_found', 'That message no longer exists.')
        const stamp = now()
        const copy: Chat = { ...chat, id: uid('chat'), title: truncate(`${chat.title} (fork)`, 80), createdAt: stamp, updatedAt: stamp }
        const idMap = new Map<string, string>()
        const sources = messages.slice(0, cut + 1)
        const agentsBySource = new Map<string, SubAgent[]>()
        for (const m of sources) {
          idMap.set(m.id, uid('msg'))
          if (m.trace) agentsBySource.set(m.id, await db.agents.where('messageId').equals(m.id).toArray())
        }
        await db.transaction('rw', db.chats, db.messages, db.agents, db.projects, async () => {
          await db.chats.add(copy)
          const newAgents: SubAgent[] = []
          const newMessages: Message[] = sources.map((m) => {
            const newId = idMap.get(m.id) as string
            let trace = m.trace
            if (trace) {
              const agentMap = new Map<string, string>()
              for (const a of agentsBySource.get(m.id) ?? []) {
                const newAgentId = uid('agent')
                agentMap.set(a.id, newAgentId)
                newAgents.push({ ...a, id: newAgentId, messageId: newId, parentChatId: copy.id })
              }
              trace = { ...trace, agentIds: trace.agentIds.map((a) => agentMap.get(a) ?? a) }
            }
            return { ...m, id: newId, chatId: copy.id, trace, status: m.status === 'streaming' ? 'cancelled' : m.status }
          })
          await db.messages.bulkAdd(newMessages)
          if (newAgents.length) await db.agents.bulkAdd(newAgents)
          if (copy.projectId) {
            const project = await db.projects.get(copy.projectId)
            if (project) await db.projects.update(project.id, { chatIds: [...project.chatIds, copy.id] })
          }
        })
        return copy
      }),
    },

    messages: {
      list: (chatId) => net(async () => {
        await ready
        return sortedMessages(chatId)
      }),
      stream: (chatId, prompt, mode, options = {}) => {
        const abort = new AbortController()
        linkSignal(options.signal, abort)
        return toStream(streamFlow(chatId, prompt, mode, options, abort.signal), abort)
      },
      truncateFrom: (chatId, messageId) => net(async () => {
        const messages = await sortedMessages(chatId)
        const index = messages.findIndex((m) => m.id === messageId)
        if (index === -1) return
        await deleteMessages(messages.slice(index).map((m) => m.id))
      }),
    },

    agents: {
      run: (task) => {
        const abort = new AbortController()
        linkSignal(task.signal, abort)
        async function* gen(): AsyncGenerator<AgentEvent> {
          await ready
          const skillFormatValue = await skillFormat(task.skillIds)
          const ctx: FlowContext = {
            chatId: task.chatId,
            chatTitle: 'Demo',
            messageId: task.messageId,
            prompt: task.prompt,
            attachments: task.attachments ?? [],
            format: skillFormatValue,
            project: null,
            simulation: task.simulation ?? DEFAULT_SIMULATION,
            runtime: DEFAULT_RUNTIME,
            signal: abort.signal,
          }
          await latency(abort.signal)
          yield* runAgentFlow(ctx)
        }
        return gen()
      },
      listForChat: (chatId) => net(() => db.agents.where('parentChatId').equals(chatId).toArray()),
      cancel: (messageId, agentId) => cancelAgent(messageId, agentId),
      retry: (messageId, agentId, options = {}) => {
        const abort = new AbortController()
        linkSignal(options.signal, abort)
        return toStream(retryFlow(messageId, agentId, options, abort.signal), abort)
      },
    },

    projects: {
      list: () => net(async () => (await db.projects.toArray()).sort((a, b) => b.updatedAt - a.updatedAt)),
      get: (id) => net(async () => (await db.projects.get(id)) ?? null),
      create: (name) => net(async () => {
        const trimmed = name.trim()
        if (trimmed.length < 2 || trimmed.length > 60) throw new ApiError('validation', 'Project names use 2 to 60 characters.', { name: 'Use 2 to 60 characters.' })
        const stamp = now()
        const project: Project = { id: uid('proj'), name: trimmed, folders: [], instruction: '', memory: '', chatIds: [], createdAt: stamp, updatedAt: stamp }
        await db.projects.add(project)
        return project
      }),
      update: (id, patch) => net(async () => {
        if (patch.name !== undefined && (patch.name.trim().length < 2 || patch.name.length > 60)) {
          throw new ApiError('validation', 'Project names use 2 to 60 characters.', { name: 'Use 2 to 60 characters.' })
        }
        await db.projects.update(id, { ...patch, updatedAt: now() })
        return requireFound(await db.projects.get(id), 'The project')
      }),
      delete: (id) => net(async () => {
        await db.transaction('rw', db.projects, db.chats, async () => {
          const project = await db.projects.get(id)
          if (!project) return
          for (const chatId of project.chatIds) await db.chats.update(chatId, { projectId: undefined, folderId: undefined, memoryScope: 'none' })
          await db.projects.delete(id)
        })
      }),
      addChat: (projectId, chatId, folderId) => net(async () => {
        await db.transaction('rw', db.projects, db.chats, async () => {
          const chat = requireFound(await db.chats.get(chatId), 'The chat')
          const project = requireFound(await db.projects.get(projectId), 'The project')
          if (folderId && !project.folders.some((f) => f.id === folderId)) throw new ApiError('not_found', 'That folder was not found.')
          if (chat.projectId && chat.projectId !== projectId) {
            const previous = await db.projects.get(chat.projectId)
            if (previous) await db.projects.update(previous.id, { chatIds: previous.chatIds.filter((c) => c !== chatId) })
          }
          const chatIds = project.chatIds.includes(chatId) ? project.chatIds : [...project.chatIds, chatId]
          await db.projects.update(projectId, { chatIds, updatedAt: now() })
          await db.chats.update(chatId, {
            projectId,
            folderId,
            memoryScope: chat.projectId === projectId ? chat.memoryScope : 'project',
          })
        })
      }),
      removeChat: (projectId, chatId) => net(async () => {
        await db.transaction('rw', db.projects, db.chats, async () => {
          const project = requireFound(await db.projects.get(projectId), 'The project')
          await db.projects.update(projectId, { chatIds: project.chatIds.filter((c) => c !== chatId), updatedAt: now() })
          await db.chats.update(chatId, { projectId: undefined, folderId: undefined, memoryScope: 'none' })
        })
      }),
      setChatMemory: (chatId, scope) => net(async () => {
        const chat = requireFound(await db.chats.get(chatId), 'The chat')
        if (scope === 'project' && !chat.projectId) throw new ApiError('validation', 'Only chats inside a project can share its memory.')
        await db.chats.update(chatId, { memoryScope: scope })
      }),
      addFolder: (projectId, name, parentId) => net(async () => {
        const project = requireFound(await db.projects.get(projectId), 'The project')
        const trimmed = name.trim()
        if (!trimmed || trimmed.length > 48) throw new ApiError('validation', 'Folder names use 1 to 48 characters.', { name: 'Use 1 to 48 characters.' })
        if (project.folders.some((f) => f.parentId === parentId && f.name.toLowerCase() === trimmed.toLowerCase())) {
          throw new ApiError('conflict', 'A folder with that name already exists here.', { name: 'Already exists here.' })
        }
        const folders = [...project.folders, { id: uid('fld'), name: trimmed, parentId }]
        await db.projects.update(projectId, { folders, updatedAt: now() })
        return requireFound(await db.projects.get(projectId), 'The project')
      }),
      renameFolder: (projectId, folderId, name) => net(async () => {
        const project = requireFound(await db.projects.get(projectId), 'The project')
        const trimmed = name.trim()
        if (!trimmed || trimmed.length > 48) throw new ApiError('validation', 'Folder names use 1 to 48 characters.', { name: 'Use 1 to 48 characters.' })
        await db.projects.update(projectId, { folders: project.folders.map((f) => (f.id === folderId ? { ...f, name: trimmed } : f)), updatedAt: now() })
        return requireFound(await db.projects.get(projectId), 'The project')
      }),
      deleteFolder: (projectId, folderId) => net(async () => {
        await db.transaction('rw', db.projects, db.chats, async () => {
          const project = requireFound(await db.projects.get(projectId), 'The project')
          const doomed = new Set<string>([folderId])
          let grew = true
          while (grew) {
            grew = false
            for (const f of project.folders) {
              if (f.parentId && doomed.has(f.parentId) && !doomed.has(f.id)) {
                doomed.add(f.id)
                grew = true
              }
            }
          }
          const target = project.folders.find((f) => f.id === folderId)
          for (const chatId of project.chatIds) {
            const chat = await db.chats.get(chatId)
            if (chat?.folderId && doomed.has(chat.folderId)) await db.chats.update(chatId, { folderId: target?.parentId ?? undefined })
          }
          await db.projects.update(projectId, { folders: project.folders.filter((f) => !doomed.has(f.id)), updatedAt: now() })
        })
        return requireFound(await db.projects.get(projectId), 'The project')
      }),
    },

    skills: {
      list: () => net(async () => {
        await ready
        return (await db.skills.toArray()).sort((a, b) => (a.source === b.source ? a.name.localeCompare(b.name) : a.source === 'built-in' ? -1 : 1))
      }),
      add: (input) => net(async () => {
        const errors: Record<string, string> = {}
        const trigger = input.trigger.replace(/^@/, '').trim().toLowerCase()
        if (input.name.trim().length < 2 || input.name.trim().length > 40) errors.name = 'Use 2 to 40 characters.'
        if (!/^[a-z][a-z0-9-]{1,23}$/.test(trigger)) errors.trigger = 'Start with a letter; use 2 to 24 lowercase letters, digits or hyphens.'
        if (input.prompt.trim().length < 10) errors.prompt = 'Describe what the skill should do in at least 10 characters.'
        if ((await db.skills.where('trigger').equals(trigger).count()) > 0) errors.trigger = 'That trigger is already used.'
        if (Object.keys(errors).length) throw new ApiError('validation', 'Some fields need attention.', errors)
        const skill: Skill = {
          id: uid('skill'),
          name: input.name.trim(),
          description: input.description.trim(),
          prompt: input.prompt.trim(),
          trigger,
          format: input.format,
          source: 'custom',
          enabled: true,
        }
        await db.skills.add(skill)
        return skill
      }),
      update: (id, patch) => net(async () => {
        const errors: Record<string, string> = {}
        if (patch.trigger !== undefined) {
          const trigger = patch.trigger.replace(/^@/, '').trim().toLowerCase()
          if (!/^[a-z][a-z0-9-]{1,23}$/.test(trigger)) errors.trigger = 'Start with a letter; use 2 to 24 lowercase letters, digits or hyphens.'
          const clash = await db.skills.where('trigger').equals(trigger).first()
          if (clash && clash.id !== id) errors.trigger = 'That trigger is already used.'
          patch = { ...patch, trigger }
        }
        if (patch.name !== undefined && (patch.name.trim().length < 2 || patch.name.trim().length > 40)) errors.name = 'Use 2 to 40 characters.'
        if (Object.keys(errors).length) throw new ApiError('validation', 'Some fields need attention.', errors)
        await db.skills.update(id, patch)
        return requireFound(await db.skills.get(id), 'The skill')
      }),
      remove: (id) => net(async () => {
        const skill = await db.skills.get(id)
        if (skill?.source === 'built-in') throw new ApiError('validation', 'Built-in skills can be turned off but not removed.')
        await db.skills.delete(id)
      }),
    },

    bots: {
      list: () => net(async () => {
        const bots = await db.bots.toArray()
        const since = Date.now() - 24 * 3600 * 1000
        const logs = await db.botLogs.toArray()
        return bots
          .map((bot) => ({
            ...bot,
            stats: {
              last24h: logs.filter((l) => l.botId === bot.id && l.direction === 'in' && l.at >= since).length,
              total: logs.filter((l) => l.botId === bot.id && l.direction === 'in').length,
            },
          }))
          .sort((a, b) => b.createdAt - a.createdAt)
      }),
      get: (id) => net(async () => {
        const bot = await db.bots.get(id)
        if (!bot) return null
        const since = Date.now() - 24 * 3600 * 1000
        const logs = await db.botLogs.where('botId').equals(id).toArray()
        const incoming = logs.filter((l) => l.direction === 'in')
        return { ...bot, stats: { last24h: incoming.filter((l) => l.at >= since).length, total: incoming.length } }
      }),
      createTelegram: (input) => net(async () => {
        assertValidBot(input, true)
        const username = input.username.replace(/^@/, '')
        if ((await db.bots.toArray()).some((b) => b.username.toLowerCase() === username.toLowerCase())) {
          throw new ApiError('conflict', 'A bot with that username already exists.', { username: 'Already added.' })
        }
        const bot: TelegramBot = {
          id: uid('bot'),
          name: input.name.trim(),
          username,
          tokenMasked: maskToken(input.token.trim()),
          transport: 'telegram-polling',
          agentName: input.agentName?.trim() || 'Aira',
          prompt: input.prompt,
          skillIds: input.skillIds,
          ownerIds: input.ownerIds ?? [],
          groupReplyMode: input.groupReplyMode ?? 'addressed',
          enabled: true,
          // The demo client keeps bots in this browser only, so there is no host polling.
          status: { state: 'stopped', detail: 'Preview only. Connect the desktop app to run this bot.' },
          createdAt: now(),
          updatedAt: now(),
          stats: { last24h: 0, total: 0 },
        }
        await db.bots.add(bot)
        return bot
      }),
      update: (id, patch) => net(async () => {
        const bot = requireFound(await db.bots.get(id), 'The bot')
        const merged = { name: bot.name, username: bot.username, prompt: bot.prompt, ...patch }
        assertValidBot(merged, false)
        const next: Partial<TelegramBot> = {
          name: merged.name.trim(),
          username: merged.username.replace(/^@/, ''),
          prompt: merged.prompt,
          agentName: patch.agentName ?? bot.agentName,
          skillIds: patch.skillIds ?? bot.skillIds,
          ownerIds: patch.ownerIds ?? bot.ownerIds,
          groupReplyMode: patch.groupReplyMode ?? bot.groupReplyMode ?? 'addressed',
          enabled: patch.enabled ?? bot.enabled,
          updatedAt: now(),
        }
        if (patch.token) next.tokenMasked = maskToken(patch.token.trim())
        await db.bots.update(id, next)
        return requireFound(await db.bots.get(id), 'The bot')
      }),
      start: (id) => net(async () => {
        const bot = requireFound(await db.bots.get(id), 'The bot')
        throw new ApiError('unsupported', `Polling needs the desktop app. ${bot.name} stays a preview here.`)
      }),
      stop: (id) => net(async () => requireFound(await db.bots.get(id), 'The bot')),
      delete: (id) => net(async () => {
        await db.transaction('rw', db.bots, db.botLogs, async () => {
          await db.botLogs.where('botId').equals(id).delete()
          await db.bots.delete(id)
        })
      }),
      sendTest: (botId, text) => net(async () => {
        const bot = requireFound(await db.bots.get(botId), 'The bot')
        const body = text.trim()
        if (!body) throw new ApiError('validation', 'Type a message to send.')
        if (body.length > 4096) throw new ApiError('validation', 'Telegram messages are limited to 4096 characters.')
        const skills = (await db.skills.bulkGet(bot.skillIds)).filter((s): s is Skill => Boolean(s?.enabled))
        const format = skills.find((s) => s.format !== 'default')?.format ?? 'default'
        const reply = clampTelegramText(markdownToPlain(composeFast({ prompt: body, attachments: [], format }).markdown))
        const previous = await db.botLogs.where('botId').equals(botId).count()
        const updateId = Math.floor(previous / 2) + 1
        const stamp = Math.floor(Date.now() / 1000)
        const chatPayload = { id: 1, type: 'private', first_name: 'Test console' }
        const incoming: BotLog = {
          id: uid('log'),
          botId,
          direction: 'in',
          method: 'webhook update',
          at: now(),
          payload: {
            update_id: updateId,
            message: {
              message_id: updateId,
              from: { id: 1, is_bot: false, first_name: 'Test console', language_code: 'en' },
              chat: chatPayload,
              date: stamp,
              text: body,
            },
          },
        }
        await sleepBriefly()
        const outgoing: BotLog = {
          id: uid('log'),
          botId,
          direction: 'out',
          method: 'sendMessage',
          at: now(),
          payload: {
            request: { chat_id: 1, text: reply },
            response: {
              ok: true,
              result: {
                message_id: updateId + 1,
                from: { is_bot: true, first_name: bot.name, username: bot.username },
                chat: chatPayload,
                date: Math.floor(Date.now() / 1000),
                text: reply,
              },
            },
          },
        }
        await db.botLogs.bulkAdd([incoming, outgoing])
        return [incoming, outgoing]
      }),
      logs: (botId) => net(async () => db.botLogs.where('botId').equals(botId).sortBy('at')),
    },

    search: {
      query: (q) => net(async () => {
        const text = q.trim()
        if (!text) return []
        const [chats, projects, skills, bots, messages] = await Promise.all([
          db.chats.toArray().then((all) => all.filter((c) => !c.ghost)), db.projects.toArray(), db.skills.toArray(), db.bots.toArray(), db.messages.where('role').equals('user').toArray().catch(() => [] as Message[]),
        ])
        const firstPrompt = new Map<string, string>()
        for (const m of messages.sort((a, b) => a.createdAt - b.createdAt)) if (!firstPrompt.has(m.chatId)) firstPrompt.set(m.chatId, m.content)
        const hits: SearchHit[] = []
        const run = <T,>(items: T[], keys: Array<{ name: string; weight: number }>, map: (item: T, score: number) => SearchHit) => {
          const fuse = new Fuse(items, { keys, includeScore: true, threshold: 0.38, ignoreLocation: true })
          for (const r of fuse.search(text, { limit: 6 })) hits.push(map(r.item, 1 - (r.score ?? 1)))
        }
        run(
          chats.map((c) => ({ chat: c, first: firstPrompt.get(c.id) ?? '' })),
          [{ name: 'chat.title', weight: 0.7 }, { name: 'first', weight: 0.3 }],
          ({ chat, first }, score) => ({ kind: 'chat', id: chat.id, title: chat.title, subtitle: truncate(first, 70), score }),
        )
        run(projects, [{ name: 'name', weight: 0.7 }, { name: 'instruction', weight: 0.3 }], (p, score) => ({ kind: 'project', id: p.id, title: p.name, subtitle: `${p.chatIds.length} chats`, score }))
        run(skills, [{ name: 'name', weight: 0.5 }, { name: 'trigger', weight: 0.3 }, { name: 'description', weight: 0.2 }], (s, score) => ({ kind: 'skill', id: s.id, title: s.name, subtitle: `@${s.trigger}`, score }))
        run(bots, [{ name: 'name', weight: 0.5 }, { name: 'username', weight: 0.5 }], (b, score) => ({ kind: 'bot', id: b.id, title: b.name, subtitle: `@${b.username}`, score }))
        return hits.sort((a, b) => b.score - a.score).slice(0, 14)
      }),
    },

    secrets: {
      put: (id, value) => net(async () => {
        if (!id || id.length > 120) throw new ApiError('validation', 'The secret name is not valid.')
        if (!value || value.length > 4096) throw new ApiError('validation', 'The secret value is empty or too long.')
        await db.secrets.put({ id, value, updatedAt: now() })
      }),
      get: async (id) => (await db.secrets.get(id))?.value ?? null,
      remove: (id) => net(async () => { await db.secrets.delete(id) }),
      removeWithPrefix: (prefix) => net(async () => {
        await db.secrets.where('id').startsWith(prefix).delete()
      }),
    },

    data: {
      importAll: (json) => net(() => importBundle(json)),
      exportAll: () => net(async () => {
        const chats = (await db.chats.toArray()).filter((c) => !c.ghost)
        const kept = new Set(chats.map((c) => c.id))
        const messages = (await db.messages.toArray()).filter((m) => kept.has(m.chatId))
        const keptMessages = new Set(messages.map((m) => m.id))
        const dump = {
          exportedAt: new Date().toISOString(),
          chats,
          messages,
          agents: (await db.agents.toArray()).filter((a) => keptMessages.has(a.messageId)),
          projects: await db.projects.toArray(),
          skills: await db.skills.toArray(),
          bots: await db.bots.toArray(),
          botLogs: await db.botLogs.toArray(),
        }
        return JSON.stringify(dump, null, 2)
      }),
      clearAll: () => net(async () => {
        db.close()
        await db.delete()
        await db.open()
      }),
    },
  }
}

const IMPORT_TABLES = ['chats', 'messages', 'agents', 'projects', 'skills', 'bots', 'botLogs'] as const
const MAX_IMPORT_BYTES = 64 * 1024 * 1024

function isRow(value: unknown): value is Record<string, unknown> & { id: string } {
  return typeof value === 'object' && value !== null && typeof (value as { id?: unknown }).id === 'string' && (value as { id: string }).id.length > 0
}

async function importBundle(json: string): Promise<ImportSummary> {
  if (json.length > MAX_IMPORT_BYTES) throw new ApiError('validation', 'This file is larger than 64 MB.')
  let parsed: unknown
  try {
    parsed = JSON.parse(json)
  } catch {
    throw new ApiError('validation', 'This file is not valid JSON.')
  }
  if (typeof parsed !== 'object' || parsed === null) throw new ApiError('validation', 'This file is not an Aira export.')
  const source = parsed as Record<string, unknown>
  const rows: Record<(typeof IMPORT_TABLES)[number], Array<Record<string, unknown> & { id: string }>> = {
    chats: [], messages: [], agents: [], projects: [], skills: [], bots: [], botLogs: [],
  }
  for (const table of IMPORT_TABLES) {
    const value = source[table]
    if (value === undefined) continue
    if (!Array.isArray(value) || !value.every(isRow)) throw new ApiError('validation', `The "${table}" list in this file is malformed.`)
    rows[table] = value
  }
  if (rows.chats.some((c) => typeof c.title !== 'string')) throw new ApiError('validation', 'A chat in this file has no title.')
  if (rows.messages.some((m) => typeof m.chatId !== 'string' || (m.role !== 'user' && m.role !== 'assistant') || typeof m.content !== 'string')) {
    throw new ApiError('validation', 'A message in this file is malformed.')
  }
  if (rows.bots.some((b) => 'token' in b)) throw new ApiError('validation', 'This file contains a raw bot token, so it was rejected.')
  await db.transaction('rw', [db.chats, db.messages, db.agents, db.projects, db.skills, db.bots, db.botLogs], async () => {
    await Promise.all([db.chats.clear(), db.messages.clear(), db.agents.clear(), db.projects.clear(), db.skills.clear(), db.bots.clear(), db.botLogs.clear()])
    await db.chats.bulkPut(rows.chats as never)
    await db.messages.bulkPut(rows.messages as never)
    await db.agents.bulkPut(rows.agents as never)
    await db.projects.bulkPut(rows.projects as never)
    await db.skills.bulkPut((rows.skills.length ? rows.skills : builtInSkills()) as never)
    await db.bots.bulkPut(rows.bots as never)
    await db.botLogs.bulkPut(rows.botLogs as never)
  })
  return { chats: rows.chats.length, messages: rows.messages.length, projects: rows.projects.length, skills: rows.skills.length, bots: rows.bots.length }
}

function sleepBriefly(): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, 180 + Math.random() * 220))
}
