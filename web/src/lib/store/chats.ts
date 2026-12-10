import { create } from 'zustand'
import { api } from '../api'
import type { Chat, NewChatInput } from '../api/types'
import { reportError } from './ui'

type Status = 'idle' | 'loading' | 'ready' | 'error'

interface ChatsState {
  chats: Chat[]
  status: Status
  error?: string
  load: (force?: boolean) => Promise<void>
  create: (input?: NewChatInput) => Promise<Chat>
  rename: (id: string, title: string) => Promise<void>
  remove: (id: string) => Promise<boolean>
  setMemoryScope: (id: string, scope: Chat['memoryScope']) => Promise<void>
  patchLocal: (id: string, patch: Partial<Chat>) => void
  insertLocal: (chat: Chat) => void
}

export const useChats = create<ChatsState>((set, get) => ({
  chats: [],
  status: 'idle',
  load: async (force = false) => {
    if (!force && (get().status === 'loading' || get().status === 'ready')) return
    if (get().status !== 'ready') set({ status: 'loading', error: undefined })
    try {
      set({ chats: await api.chats.list(), status: 'ready' })
    } catch (error) {
      set({ status: 'error', error: error instanceof Error ? error.message : 'Could not load chats.' })
    }
  },
  create: async (input) => {
    const chat = await api.chats.create(input)
    if (!chat.ghost) set((s) => ({ chats: [chat, ...s.chats] }))
    return chat
  },
  rename: async (id, title) => {
    const previous = get().chats.find((c) => c.id === id)
    if (!previous) return
    const next = title.trim() || previous.title
    set((s) => ({ chats: s.chats.map((c) => (c.id === id ? { ...c, title: next } : c)) }))
    try {
      await api.chats.update(id, { title: next })
    } catch (error) {
      set((s) => ({ chats: s.chats.map((c) => (c.id === id ? previous : c)) }))
      reportError(error)
    }
  },
  remove: async (id) => {
    const previous = get().chats
    set({ chats: previous.filter((c) => c.id !== id) })
    try {
      await api.chats.delete(id)
      return true
    } catch (error) {
      set({ chats: previous })
      reportError(error)
      return false
    }
  },
  setMemoryScope: async (id, scope) => {
    const previous = get().chats.find((c) => c.id === id)
    if (!previous) return
    set((s) => ({ chats: s.chats.map((c) => (c.id === id ? { ...c, memoryScope: scope } : c)) }))
    try {
      await api.projects.setChatMemory(id, scope)
    } catch (error) {
      set((s) => ({ chats: s.chats.map((c) => (c.id === id ? previous : c)) }))
      reportError(error)
    }
  },
  patchLocal: (id, patch) => set((s) => ({ chats: s.chats.map((c) => (c.id === id ? { ...c, ...patch } : c)) })),
  insertLocal: (chat) => set((s) => ({ chats: [chat, ...s.chats.filter((c) => c.id !== chat.id)] })),
}))
