import { create } from 'zustand'
import type { Attachment } from '../api/types'

/**
 * Files dropped onto the window, waiting for the composer of the open chat to
 * pick them up. The shell reads the file and hands over the text, so the page
 * never needs a path.
 */
interface DropsState {
  pending: Attachment[]
  push: (files: Attachment[]) => void
  take: () => Attachment[]
}

export const useDrops = create<DropsState>((set, get) => ({
  pending: [],
  push: (files) => set((state) => ({ pending: [...state.pending, ...files] })),
  take: () => {
    const pending = get().pending
    if (pending.length) set({ pending: [] })
    return pending
  },
}))
