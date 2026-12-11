import { create } from 'zustand'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * The configured models a chat can use, and the one it is pinned to.
 *
 * One store for every surface that shows the choice, so the inspector panel and
 * the composer chip cannot drift from each other or from what the bridge
 * reports: a change made in either place is the same write.
 */
export interface ModelOption {
  provider_id: string
  provider_name: string
  model_id: string
  capabilities: string[]
  selected: boolean
}

export interface ProviderStatus {
  selected: ModelOption | null
  models: ModelOption[]
}

interface ChatModelStore {
  chatId: string | null
  status: ProviderStatus | null
  loading: boolean
  saving: boolean
  error: string
  load: (chatId: string) => Promise<void>
  choose: (chatId: string, providerId: string, modelId: string) => Promise<void>
}

function message(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export const useChatModel = create<ChatModelStore>((set, get) => ({
  chatId: null,
  status: null,
  loading: false,
  saving: false,
  error: '',

  load: async (chatId) => {
    const config = bridgeConfig()
    if (!config) return
    if (get().chatId === chatId && get().status) return
    set({ chatId, loading: true, error: '', status: get().chatId === chatId ? get().status : null })
    try {
      const status = await bridgeFetch<ProviderStatus>(
        config,
        `/api/conversations/${encodeURIComponent(chatId)}/provider-status`,
      )
      if (get().chatId !== chatId) return
      set({ status, loading: false })
    } catch (failure) {
      if (get().chatId !== chatId) return
      set({ loading: false, error: message(failure, 'The models could not be read.') })
    }
  },

  choose: async (chatId, providerId, modelId) => {
    const config = bridgeConfig()
    if (!config) return
    set({ saving: true, error: '' })
    try {
      const status = await bridgeFetch<ProviderStatus>(
        config,
        `/api/conversations/${encodeURIComponent(chatId)}/selected-model`,
        { method: 'PUT', body: JSON.stringify({ provider_id: providerId, model_id: modelId }) },
      )
      if (get().chatId !== chatId) return
      set({ status, saving: false })
    } catch (failure) {
      set({ saving: false, error: message(failure, 'That model could not be selected.') })
    }
  },
}))

/** `provider|model`, the value a select uses for one option. */
export function optionValue(option: ModelOption): string {
  return `${option.provider_id}|${option.model_id}`
}

export function splitOption(value: string): { providerId: string; modelId: string } | null {
  const [providerId, ...rest] = value.split('|')
  const modelId = rest.join('|')
  return providerId && modelId ? { providerId, modelId } : null
}
