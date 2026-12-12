import { create } from 'zustand'
import { api, ApiError } from '../api'
import type { AgentEvent, Attachment, Chat, Message, Mode, RuntimeOptions, SubAgent } from '../api/types'
import { notifyWorkEvent } from '../bridge/notifications'
import { emptyRun, reduceRun, runFromMessage, type RunView } from '../agent/reduce'
import { useChats } from './chats'
import { useBlocks } from './blocks'
import { openChatChannel } from '../bridge/channel'
import { settingsSnapshot } from './settings'
import { reportError, useUi } from './ui'

type Status = 'idle' | 'loading' | 'ready' | 'error' | 'notfound'

export interface SendInput {
  prompt: string
  mode: Mode
  attachments?: Attachment[]
  skillIds?: string[]
}

interface Live {
  messageId: string
  run: RunView
  abort: AbortController
  /** Resolves once the stream has closed and the thread has been refreshed from storage. */
  settled: Promise<void>
  release: () => void
  /** Messages shown optimistically while the reply is in flight; ids follow the stream's `start` event. */
  shown: Message[]
}

/** One active stream per chat. It keeps running if the user navigates away. */
const live = new Map<string, Live>()
let openSeq = 0

interface ThreadState {
  chatId: string | null
  chat: Chat | null
  messages: Message[]
  runs: Record<string, RunView>
  status: Status
  error?: string
  busy: boolean
  open: (chatId: string) => Promise<void>
  /** Re-read the transcript for the open chat, after something changed it. */
  reload: () => Promise<void>
  reset: () => void
  send: (input: SendInput) => Promise<void>
  edit: (messageId: string, content: string) => Promise<void>
  regenerate: (assistantId: string, mode?: Mode) => Promise<void>
  /** Re-run the user turn a failed reply belongs to, through the bridge's retry frame. */
  retryReply: (assistantId: string) => Promise<void>
  retryAgent: (messageId: string, agentId: string) => Promise<void>
  cancelAgent: (messageId: string, agentId: string) => void
  stop: () => void
  fork: (messageId: string) => Promise<Chat | null>
}

function runtimeOptions(): RuntimeOptions {
  const { titles, memory, tools } = settingsSnapshot()
  return { titles: titles.enabled, memory: memory.enabled && memory.autoAdd, webSearch: tools.webSearch.enabled, memoryDedupe: memory.dedupeThreshold }
}

function runOptions() {
  return { runtime: runtimeOptions() }
}

function buildRuns(messages: Message[], agents: SubAgent[]): Record<string, RunView> {
  const byMessage = new Map<string, SubAgent[]>()
  for (const agent of agents) byMessage.set(agent.messageId, [...(byMessage.get(agent.messageId) ?? []), agent])
  const runs: Record<string, RunView> = {}
  for (const message of messages) {
    if (message.role === 'assistant') runs[message.id] = runFromMessage(message, byMessage.get(message.id) ?? [])
  }
  return runs
}

async function loadThread(chatId: string): Promise<{ chat: Chat | null; messages: Message[]; runs: Record<string, RunView> }> {
  const [chat, messages, agents] = await Promise.all([
    api.chats.get(chatId),
    api.messages.list(chatId),
    api.agents.listForChat(chatId),
  ])
  const runs = buildRuns(messages, agents)
  const active = live.get(chatId)
  if (active) {
    runs[active.messageId] = active.run
    // Storage may not hold the in-flight exchange yet; keep what the user already sees.
    const known = new Set(messages.map((m) => m.id))
    const missing = active.shown.filter(
      (m) => !known.has(m.id) && !(m.role === 'user' && messages.some((x) => x.role === 'user' && x.content === m.content && x.createdAt >= m.createdAt - 1000)),
    )
    if (missing.length) return { chat, messages: [...messages, ...missing], runs }
  }
  return { chat, messages, runs }
}

function registerLive(chatId: string, messageId: string, run: RunView, abort: AbortController): Live {
  let release: () => void = () => {}
  const settled = new Promise<void>((resolve) => { release = resolve })
  const entry: Live = { messageId, run, abort, settled, release, shown: [] }
  live.set(chatId, entry)
  return entry
}

/**
 * True when the chat has no reply in flight. A reply that has already reported
 * its final state but is still persisting is awaited instead of rejected.
 */
async function ensureIdle(chatId: string): Promise<boolean> {
  const entry = live.get(chatId)
  if (!entry) return true
  if (entry.run.status === 'running') {
    notifyBusy()
    return false
  }
  await entry.settled
  return !live.has(chatId)
}

function notifyBusy(): void {
  useUi.getState().toast('A reply is still running. Stop it or wait for it to finish first.')
}

/** The idle bridge socket for the open thread, when a bridge is in use. */
let closeChannel: (() => void) | null = null

/** Locks held for ghost chats that are open in this tab. */
const ghostHolds = new Map<string, () => void>()
const GHOST_CLOSE_DELAY_MS = 400

function holdGhost(chatId: string): void {
  if (!ghostHolds.has(chatId)) ghostHolds.set(chatId, api.chats.keepAlive(chatId))
}

/** Deletes a ghost chat shortly after it is closed, unless it was opened again in the meantime. */
function scheduleGhostDelete(chatId: string, stillOpen: () => boolean): void {
  live.get(chatId)?.abort.abort()
  setTimeout(() => {
    if (stillOpen()) return
    void api.chats.delete(chatId)
      .catch(() => undefined)
      .finally(() => {
        ghostHolds.get(chatId)?.()
        ghostHolds.delete(chatId)
      })
  }, GHOST_CLOSE_DELAY_MS)
}

export const useThread = create<ThreadState>((set, get) => {
  const publish = (chatId: string, messageId: string, run: RunView) =>
    set((s) => (s.chatId === chatId ? { runs: { ...s.runs, [messageId]: run } } : s))

  async function refresh(chatId: string): Promise<void> {
    if (get().chatId !== chatId) return
    try {
      const data = await loadThread(chatId)
      set((s) => (s.chatId === chatId ? { ...data, status: data.chat ? 'ready' : 'notfound', busy: live.has(chatId) } : s))
    } catch (error) {
      reportError(error)
    }
  }

  async function pump(
    chatId: string,
    stream: ReadableStream<AgentEvent>,
    ids: { userId?: string; assistantId: string },
    base: RunView,
    entry: Live,
  ): Promise<void> {
    let assistantId = ids.assistantId
    let run = base
    let queue: AgentEvent[] = []
    let scheduled = false

    const flush = () => {
      scheduled = false
      if (queue.length === 0) return
      const events = queue
      queue = []
      for (const event of events) {
        if (event.type === 'start') {
          const previous = assistantId
          assistantId = event.assistantMessageId
          run = { ...run, messageId: assistantId }
          entry.shown = entry.shown.map((m) =>
            m.id === ids.userId ? { ...m, id: event.userMessageId } : m.id === previous ? { ...m, id: assistantId } : m,
          )
          set((s) => {
            if (s.chatId !== chatId) return s
            const { [previous]: _gone, ...rest } = s.runs
            return {
              messages: s.messages.map((m) =>
                m.id === ids.userId ? { ...m, id: event.userMessageId } : m.id === previous ? { ...m, id: assistantId } : m,
              ),
              runs: { ...rest, [assistantId]: run },
            }
          })
          continue
        }
        if (event.type === 'block') {
          useBlocks.getState().add(chatId, event.block)
          continue
        }
        if (event.type === 'title') {
          useChats.getState().patchLocal(chatId, { title: event.title })
          set((s) => (s.chat && s.chatId === chatId ? { chat: { ...s.chat, title: event.title } } : s))
        }
        run = reduceRun(run, event)
      }
      entry.run = run
      entry.messageId = assistantId
      publish(chatId, assistantId, run)
    }
    const schedule = () => {
      if (scheduled) return
      scheduled = true
      if (typeof requestAnimationFrame === 'function' && document.visibilityState === 'visible') requestAnimationFrame(flush)
      else setTimeout(flush, 16)
    }

    const reader = stream.getReader()
    try {
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        queue.push(value)
        schedule()
      }
    } catch (error) {
      queue.push({ type: 'error', message: error instanceof ApiError || error instanceof Error ? error.message : 'The reply failed.' })
      reportError(error)
    } finally {
      flush()
      if (live.get(chatId) === entry) live.delete(chatId)
      set((s) => (s.chatId === chatId && !live.has(chatId) ? { busy: false } : s))
      await refresh(chatId)
      // The tab may have been in the background for the whole run, so this is the
      // only moment the user can be told it finished.
      if (run.status === 'done' || run.status === 'error') {
        const title = get().chat?.id === chatId ? get().chat?.title ?? '' : ''
        void notifyWorkEvent(run.status === 'error' ? 'failure' : 'completion', title)
      }
      entry.release()
      void useChats.getState().load(true)
    }
  }

  return {
    chatId: null,
    chat: null,
    messages: [],
    runs: {},
    status: 'idle',
    busy: false,

    open: async (chatId) => {
      if (get().chatId === chatId && (get().status === 'ready' || get().status === 'loading')) return
      const token = ++openSeq
      set({ chatId, chat: null, messages: [], runs: {}, status: 'loading', error: undefined, busy: live.has(chatId) })
      try {
        const data = await loadThread(chatId)
        if (token !== openSeq) return
        closeChannel?.()
        closeChannel = openChatChannel(chatId)
        if (data.chat?.ghost) holdGhost(chatId)
        set((s) => (s.chatId === chatId ? { ...data, status: data.chat ? 'ready' : 'notfound', busy: live.has(chatId) } : s))
      } catch (error) {
        if (token !== openSeq) return
        set((s) => (s.chatId === chatId ? { status: 'error', error: error instanceof Error ? error.message : 'Could not load this chat.' } : s))
      }
    },

    reload: async () => {
      const { chatId, busy } = get()
      if (!chatId || busy) return
      await refresh(chatId)
    },

    reset: () => {
      openSeq++
      closeChannel?.()
      closeChannel = null
      const { chatId, chat } = get()
      set({ chatId: null, chat: null, messages: [], runs: {}, status: 'idle', busy: false, error: undefined })
      if (chatId && chat?.ghost) scheduleGhostDelete(chatId, () => useThread.getState().chatId === chatId)
    },

    send: async ({ prompt, mode, attachments = [], skillIds = [] }) => {
      const { chatId } = get()
      if (!chatId) return
      if (!(await ensureIdle(chatId))) return
      const text = prompt.trim() || (attachments.length ? 'Summarize the attached files.' : '')
      if (!text) return
      const stamp = Date.now()
      const user: Message = {
        id: `pending-user-${stamp}`, chatId, role: 'user', content: text, mode, status: 'done', createdAt: stamp,
        attachments: attachments.length ? attachments : undefined, skillIds: skillIds.length ? skillIds : undefined,
      }
      const assistant: Message = { id: `pending-assistant-${stamp}`, chatId, role: 'assistant', content: '', mode, status: 'streaming', createdAt: stamp + 1 }
      const base = emptyRun(assistant.id)
      set((s) => ({ messages: [...s.messages, user, assistant], runs: { ...s.runs, [assistant.id]: base }, busy: true }))
      const abort = new AbortController()
      const entry = registerLive(chatId, assistant.id, base, abort)
      entry.shown = [user, assistant]
      const stream = api.messages.stream(chatId, text, mode, { signal: abort.signal, skillIds, attachments, ...runOptions() })
      await pump(chatId, stream, { userId: user.id, assistantId: assistant.id }, base, entry)
    },

    edit: async (messageId, content) => {
      const chatId = get().chatId
      if (!chatId || !(await ensureIdle(chatId))) return
      const { messages } = get()
      const index = messages.findIndex((m) => m.id === messageId)
      const target = messages[index]
      if (get().chatId !== chatId || !target || target.role !== 'user') return
      set({ messages: messages.slice(0, index) })
      try {
        await api.messages.truncateFrom(chatId, messageId)
      } catch (error) {
        reportError(error)
        await refresh(chatId)
        return
      }
      await get().send({ prompt: content, mode: target.mode, attachments: target.attachments, skillIds: target.skillIds })
    },

    regenerate: async (assistantId, modeOverride) => {
      const chatId = get().chatId
      if (!chatId || !(await ensureIdle(chatId))) return
      const { messages } = get()
      const index = messages.findIndex((m) => m.id === assistantId)
      if (get().chatId !== chatId || index === -1) return
      const user = messages.slice(0, index).findLast((m) => m.role === 'user')
      if (!user) return
      const mode = modeOverride ?? user.mode
      const stamp = Date.now()
      const assistant: Message = { id: `pending-assistant-${stamp}`, chatId, role: 'assistant', content: '', mode, status: 'streaming', createdAt: stamp }
      const base = emptyRun(assistant.id)
      set((s) => ({ messages: [...s.messages.slice(0, index), assistant], runs: { ...s.runs, [assistant.id]: base }, busy: true }))
      const abort = new AbortController()
      const entry = registerLive(chatId, assistant.id, base, abort)
      entry.shown = [assistant]
      try {
        await api.messages.truncateFrom(chatId, assistantId)
      } catch (error) {
        live.delete(chatId)
        entry.release()
        reportError(error)
        await refresh(chatId)
        return
      }
      const stream = api.messages.stream(chatId, user.content, mode, {
        signal: abort.signal, skillIds: user.skillIds, attachments: user.attachments, skipUserMessage: true, ...runOptions(),
      })
      await pump(chatId, stream, { assistantId: assistant.id }, base, entry)
    },

    retryReply: async (assistantId) => {
      // A reply that failed is re-run where it stands. The bridge takes the stored
      // user message back and streams a new answer, so nothing is cut from the
      // transcript: the failed reply stays above the new one.
      const chatId = get().chatId
      if (!chatId || !(await ensureIdle(chatId))) return
      const { messages } = get()
      const index = messages.findIndex((m) => m.id === assistantId)
      if (get().chatId !== chatId || index === -1) return
      const user = messages.slice(0, index).findLast((m) => m.role === 'user')
      // A message still being written is not in the store yet, so there is
      // nothing for the bridge to re-run.
      if (!user || user.id.startsWith('pending-')) return
      const stamp = Date.now()
      const assistant: Message = {
        id: `pending-assistant-${stamp}`, chatId, role: 'assistant', content: '', mode: user.mode, status: 'streaming', createdAt: stamp,
      }
      const base = emptyRun(assistant.id)
      set((s) => ({ messages: [...s.messages, assistant], runs: { ...s.runs, [assistant.id]: base }, busy: true }))
      const abort = new AbortController()
      const entry = registerLive(chatId, assistant.id, base, abort)
      entry.shown = [assistant]
      const stream = api.messages.retry(chatId, user.id, { signal: abort.signal, ...runOptions() })
      await pump(chatId, stream, { assistantId: assistant.id }, base, entry)
    },

    retryAgent: async (messageId, agentId) => {
      const { chatId, runs } = get()
      const run = runs[messageId]
      const agent = run?.agents[agentId]
      if (!chatId || !run || !agent || live.has(chatId)) return
      const reset: SubAgent = { ...agent, status: 'queued', logs: [], toolCalls: [], result: '', citations: [], tokens: 0 }
      const base: RunView = { ...run, status: 'running', agents: { ...run.agents, [agentId]: reset } }
      set((s) => ({ runs: { ...s.runs, [messageId]: base }, busy: true }))
      const abort = new AbortController()
      const entry = registerLive(chatId, messageId, base, abort)
      const stream = api.agents.retry(messageId, agentId, { signal: abort.signal, ...runOptions() })
      await pump(chatId, stream, { assistantId: messageId }, base, entry)
    },

    cancelAgent: (messageId, agentId) => api.agents.cancel(messageId, agentId),

    stop: () => {
      const { chatId } = get()
      if (chatId) live.get(chatId)?.abort.abort()
    },

    fork: async (messageId) => {
      const { chatId } = get()
      if (!chatId) return null
      try {
        const chat = await api.chats.fork(chatId, messageId)
        useChats.getState().insertLocal(chat)
        return chat
      } catch (error) {
        reportError(error)
        return null
      }
    },
  }
})
