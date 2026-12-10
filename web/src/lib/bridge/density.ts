import { create } from 'zustand'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * Chat transcript density, the `appearance.chat_density` setting.
 *
 * The runtime declares it and the GTK client applied it as an 80/100/120 per
 * cent scale on the transcript. Nothing in the bridge depends on the value, so
 * the scale lives here and is applied to the transcript's own CSS variables.
 * Offline the default holds; the setting only exists where a bridge does.
 */

export type ChatDensity = 'compact' | 'comfortable' | 'spacious'

export const CHAT_DENSITIES: ChatDensity[] = ['compact', 'comfortable', 'spacious']

export const DENSITY_LABEL: Record<ChatDensity, string> = {
  compact: '80%',
  comfortable: '100%',
  spacious: '120%',
}

const KEY = 'appearance.chat_density'

interface Snapshot {
  key: string
  value: unknown
}

function coerce(value: unknown): ChatDensity {
  return value === 'compact' || value === 'spacious' ? value : 'comfortable'
}

interface DensityStore {
  density: ChatDensity
  loaded: boolean
  saving: boolean
  error: string
  load: (force?: boolean) => Promise<void>
  set: (density: ChatDensity) => Promise<void>
}

export const useChatDensity = create<DensityStore>((set, get) => ({
  density: 'comfortable',
  loaded: false,
  saving: false,
  error: '',
  load: async (force = false) => {
    const config = bridgeConfig()
    if (!config || (get().loaded && !force)) return
    try {
      const body = await bridgeFetch<{ settings: Snapshot[] }>(config, '/api/settings')
      const found = (body.settings ?? []).find((snapshot) => snapshot.key === KEY)
      set({ density: coerce(found?.value), loaded: true })
    } catch {
      set({ loaded: true })
    }
  },
  set: async (density) => {
    const config = bridgeConfig()
    if (!config) {
      set({ density })
      return
    }
    set({ saving: true, error: '' })
    try {
      const body = await bridgeFetch<{ settings: Snapshot[] }>(config, '/api/settings', {
        method: 'PUT',
        body: JSON.stringify({ values: { [KEY]: density } }),
      })
      const found = (body.settings ?? []).find((snapshot) => snapshot.key === KEY)
      set({ density: coerce(found?.value ?? density), saving: false })
    } catch (failure) {
      set({ saving: false, error: failure instanceof ApiError ? failure.message : 'That setting could not be saved.' })
    }
  },
}))

/** The attribute the stylesheet reads, so every panel gets the same scale. */
export function applyDensity(density: ChatDensity): void {
  if (typeof document === 'undefined') return
  document.documentElement.dataset.density = density
}
