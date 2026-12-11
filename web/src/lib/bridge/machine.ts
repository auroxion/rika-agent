import { create } from 'zustand'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * The chat's guest machine: what it is doing, a frame of its display, and its
 * snapshots. The bridge owns all of it; the web only reads it and asks for the
 * two mutations (create a snapshot, roll back to one).
 */

export interface HostClipboard {
  available: boolean
  backend: string | null
  session: string
  reason?: string
}

export interface MachineStatus {
  /** Whether this machine's clipboard can be reached at all, and why not. */
  host_clipboard?: HostClipboard
  machine_running: boolean
  machine_id: string | null
  sandbox_image: string
  base_image_configured: boolean
  network_fallback: string | null
  restore_note: string | null
  effective_configuration: {
    memory_mb: number
    cpu_cores: number
    kvm_mode: string
    internet: boolean
    preview_refresh_ms: number
  }
}

export interface MachinePreview {
  png_base64: string
  width: number
  height: number
  captured_at: string
}

interface Store {
  chatId: string | null
  status: MachineStatus | null
  snapshots: string[]
  preview: MachinePreview | null
  loading: boolean
  previewing: boolean
  busy: string
  error: string
  previewError: string
  load: (chatId: string) => Promise<void>
  refreshPreview: () => Promise<void>
  createSnapshot: (name: string) => Promise<boolean>
  restoreSnapshot: (name: string) => Promise<boolean>
  moveClipboard: (direction: 'to_host' | 'to_sandbox') => Promise<boolean>
}

function message(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export const useChatMachine = create<Store>((set, get) => ({
  chatId: null,
  status: null,
  snapshots: [],
  preview: null,
  loading: false,
  previewing: false,
  busy: '',
  error: '',
  previewError: '',
  load: async (chatId) => {
    const config = bridgeConfig()
    if (!config) return
    set({ loading: true, error: '', chatId })
    try {
      const status = await bridgeFetch<MachineStatus>(config, `/api/machine/status/${chatId}`)
      set({ status, loading: false })
      if (!status.machine_running) {
        set({ snapshots: [], preview: null, previewError: '' })
        return
      }
      // A machine can run without snapshot support, so a failure here is a note,
      // not an error over the whole panel.
      try {
        const body = await bridgeFetch<{ snapshots: string[] }>(config, `/api/machine/snapshots/${chatId}`)
        set({ snapshots: body.snapshots ?? [] })
      } catch (failure) {
        set({ snapshots: [], error: message(failure, 'Snapshots are unavailable for this machine.') })
      }
    } catch (failure) {
      set({ loading: false, error: message(failure, 'The machine status could not be read.') })
    }
  },
  refreshPreview: async () => {
    const config = bridgeConfig()
    const chatId = get().chatId
    if (!config || !chatId) return
    set({ previewing: true, previewError: '' })
    try {
      const preview = await bridgeFetch<MachinePreview>(config, `/api/machine/preview/${chatId}`)
      set({ preview, previewing: false })
    } catch (failure) {
      set({ previewing: false, preview: null, previewError: message(failure, 'The display preview is unavailable.') })
    }
  },
  createSnapshot: async (name) => {
    const config = bridgeConfig()
    const chatId = get().chatId
    if (!config || !chatId) return false
    set({ busy: 'create', error: '' })
    try {
      await bridgeFetch<{ snapshot: string }>(config, `/api/machine/snapshots/${chatId}`, {
        method: 'POST',
        body: JSON.stringify({ name }),
      })
      const body = await bridgeFetch<{ snapshots: string[] }>(config, `/api/machine/snapshots/${chatId}`)
      set({ snapshots: body.snapshots ?? [], busy: '' })
      return true
    } catch (failure) {
      set({ busy: '', error: message(failure, 'That snapshot was not taken.') })
      return false
    }
  },
  /**
   * Move clipboard text between the sandbox and this machine. The bridge holds
   * both ends; the text never passes through the conversation.
   */
  moveClipboard: async (direction) => {
    const config = bridgeConfig()
    const chatId = get().chatId
    if (!config || !chatId) return false
    set({ busy: direction, error: '' })
    try {
      await bridgeFetch<{ copied: number; detail: string }>(config, `/api/machine/clipboard/${chatId}`, {
        method: 'POST',
        body: JSON.stringify({ direction }),
      })
      set({ busy: '' })
      return true
    } catch (failure) {
      set({ busy: '', error: message(failure, 'The clipboard did not move.') })
      return false
    }
  },
  restoreSnapshot: async (name) => {
    const config = bridgeConfig()
    const chatId = get().chatId
    if (!config || !chatId) return false
    set({ busy: name, error: '' })
    try {
      await bridgeFetch<unknown>(config, `/api/machine/snapshots/${chatId}/restore`, {
        method: 'POST',
        body: JSON.stringify({ name }),
      })
      set({ busy: '', preview: null })
      return true
    } catch (failure) {
      set({ busy: '', error: message(failure, 'That snapshot was not restored.') })
      return false
    }
  },
}))
