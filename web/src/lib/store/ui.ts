import { create } from 'zustand'
import { ApiError } from '../api'
import type { Mode } from '../api/types'

export interface InspectorTarget {
  messageId: string
  agentId: string
}

export interface Toast {
  id: number
  text: string
  tone: 'info' | 'error'
}

export interface ComposerSeed {
  nonce: number
  text: string
  mode?: Mode
}

interface UiState {
  sidebarOpen: boolean
  inspectorOpen: boolean
  inspectorTarget: InspectorTarget | null
  paletteOpen: boolean
  shortcutsOpen: boolean
  toasts: Toast[]
  composerSeed: ComposerSeed | null
  setSidebarOpen: (open: boolean) => void
  openInspector: (target?: InspectorTarget | null) => void
  closeInspector: () => void
  toggleInspector: () => void
  setPaletteOpen: (open: boolean) => void
  setShortcutsOpen: (open: boolean) => void
  toast: (text: string, tone?: Toast['tone']) => void
  dismissToast: (id: number) => void
  seedComposer: (text: string, mode?: Mode) => void
}

let toastId = 0
let seedNonce = 0

export const useUi = create<UiState>((set, get) => ({
  sidebarOpen: false,
  inspectorOpen: false,
  inspectorTarget: null,
  paletteOpen: false,
  shortcutsOpen: false,
  toasts: [],
  composerSeed: null,
  setSidebarOpen: (open) => set({ sidebarOpen: open }),
  openInspector: (target) => set((s) => ({ inspectorOpen: true, inspectorTarget: target === undefined ? s.inspectorTarget : target })),
  closeInspector: () => set({ inspectorOpen: false }),
  toggleInspector: () => set((s) => ({ inspectorOpen: !s.inspectorOpen })),
  setPaletteOpen: (open) => set({ paletteOpen: open }),
  setShortcutsOpen: (open) => set({ shortcutsOpen: open }),
  toast: (text, tone = 'info') => {
    const id = ++toastId
    set((s) => ({ toasts: [...s.toasts.slice(-3), { id, text, tone }] }))
    setTimeout(() => get().dismissToast(id), tone === 'error' ? 7000 : 3500)
  },
  dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
  seedComposer: (text, mode) => set({ composerSeed: { nonce: ++seedNonce, text, mode } }),
}))

export function describeError(error: unknown): string {
  if (error instanceof ApiError) return error.message
  if (error instanceof Error) return error.message
  return 'Something went wrong. Try again.'
}

export function reportError(error: unknown): void {
  useUi.getState().toast(describeError(error), 'error')
}
