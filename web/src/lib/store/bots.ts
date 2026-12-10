import { create } from 'zustand'
import { api } from '../api'
import type { BotLog, NewTelegramBotInput, TelegramBot } from '../api/types'

type Status = 'idle' | 'loading' | 'ready' | 'error'

interface BotsState {
  bots: TelegramBot[]
  logs: Record<string, BotLog[]>
  status: Status
  error?: string
  load: (force?: boolean) => Promise<void>
  loadLogs: (botId: string) => Promise<void>
  create: (input: NewTelegramBotInput) => Promise<TelegramBot>
  update: (id: string, patch: Parameters<typeof api.bots.update>[1]) => Promise<TelegramBot>
  remove: (id: string) => Promise<void>
  sendTest: (botId: string, text: string) => Promise<void>
  start: (botId: string) => Promise<void>
  stop: (botId: string) => Promise<void>
}

export const useBots = create<BotsState>((set, get) => ({
  bots: [],
  logs: {},
  status: 'idle',
  load: async (force = false) => {
    if (!force && (get().status === 'loading' || get().status === 'ready')) return
    if (get().status !== 'ready') set({ status: 'loading', error: undefined })
    try {
      set({ bots: await api.bots.list(), status: 'ready' })
    } catch (error) {
      set({ status: 'error', error: error instanceof Error ? error.message : 'Could not load chatbots.' })
    }
  },
  loadLogs: async (botId) => {
    const logs = await api.bots.logs(botId)
    set((s) => ({ logs: { ...s.logs, [botId]: logs } }))
  },
  create: async (input) => {
    const bot = await api.bots.createTelegram(input)
    set((s) => ({ bots: [bot, ...s.bots] }))
    return bot
  },
  update: async (id, patch) => {
    const bot = await api.bots.update(id, patch)
    set((s) => ({ bots: s.bots.map((b) => (b.id === id ? { ...b, ...bot, stats: b.stats } : b)) }))
    return bot
  },
  remove: async (id) => {
    await api.bots.delete(id)
    set((s) => {
      const { [id]: _removed, ...logs } = s.logs
      return { bots: s.bots.filter((b) => b.id !== id), logs }
    })
  },
  start: async (botId) => {
    const bot = await api.bots.start(botId)
    set((s) => ({ bots: s.bots.map((b) => (b.id === botId ? { ...b, ...bot, stats: b.stats } : b)) }))
  },
  stop: async (botId) => {
    const bot = await api.bots.stop(botId)
    set((s) => ({ bots: s.bots.map((b) => (b.id === botId ? { ...b, ...bot, stats: b.stats } : b)) }))
  },
  sendTest: async (botId, text) => {
    const added = await api.bots.sendTest(botId, text)
    set((s) => ({
      logs: { ...s.logs, [botId]: [...(s.logs[botId] ?? []), ...added] },
      bots: s.bots.map((b) => (b.id === botId ? { ...b, stats: { last24h: b.stats.last24h + 1, total: b.stats.total + 1 } } : b)),
    }))
  },
}))
