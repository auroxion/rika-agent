import { create } from 'zustand'
import type { Block } from '../api/types'

interface BlockState {
  byChat: Record<string, Block[]>
  add: (chatId: string, block: Block) => void
  resolve: (chatId: string, blockId: string) => void
  clear: (chatId: string) => void
}

/**
 * Blocks the bridge is waiting on. They are not part of the transcript: the run
 * is paused until one is answered, and the bridge replays unanswered ones when a
 * client asks for them.
 */
export const useBlocks = create<BlockState>((set) => ({
  byChat: {},
  add: (chatId, block) =>
    set((state) => {
      const current = state.byChat[chatId] ?? []
      if (current.some((item) => item.id === block.id)) return state
      return { byChat: { ...state.byChat, [chatId]: [...current, block] } }
    }),
  resolve: (chatId, blockId) =>
    set((state) => {
      const current = state.byChat[chatId]
      if (!current) return state
      const next = current.filter((item) => item.id !== blockId)
      return { byChat: { ...state.byChat, [chatId]: next } }
    }),
  clear: (chatId) =>
    set((state) => {
      if (!state.byChat[chatId]) return state
      const { [chatId]: _gone, ...rest } = state.byChat
      return { byChat: rest }
    }),
}))
