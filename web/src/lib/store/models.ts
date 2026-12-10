import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { api } from '../api'
import { fetchModels, providerDefs, ProviderError, type ModelKind, type RemoteModel } from '../settings/providers'
import { makeRef, parseRef, type ModelRef } from '../settings/schema'
import { useSettings } from './settings'

export type ListStatus = 'idle' | 'loading' | 'ready' | 'error'

export interface ModelList {
  status: ListStatus
  models: RemoteModel[]
  fetchedAt: number | null
  error: string | null
}

const EMPTY: ModelList = { status: 'idle', models: [], fetchedAt: null, error: null }
export const STALE_AFTER_MS = 60 * 60 * 1000

export function secretIdFor(providerId: string, keyId: string): string {
  return `provider:${providerId}:${keyId}`
}

interface ModelsState {
  lists: Record<string, ModelList>
  load: (providerId: string, force?: boolean) => Promise<void>
  loadAll: (force?: boolean) => Promise<void>
  forget: (providerId: string) => void
}

const inflight = new Map<string, Promise<void>>()

export const useModels = create<ModelsState>()(
  persist(
    (set, get) => {
      const put = (providerId: string, patch: Partial<ModelList>) =>
        set((s) => ({ lists: { ...s.lists, [providerId]: { ...(s.lists[providerId] ?? EMPTY), ...patch } } }))

      async function run(providerId: string): Promise<void> {
        const settings = useSettings.getState()
        const def = providerDefs(settings.customProviders).find((d) => d.id === providerId)
        if (!def) return
        const config = settings.providers[providerId]
        const baseUrl = config?.baseUrl || def.baseUrl
        const keys = config?.keys ?? []
        if (keys.length === 0 && !def.keyOptional) {
          put(providerId, { status: 'idle', models: [], fetchedAt: null, error: null })
          return
        }
        put(providerId, { status: 'loading', error: null })
        let lastError = 'No models were returned.'
        const attempts: Array<string | null> = keys.length ? keys.map((k) => k.id) : [null]
        for (const keyId of attempts) {
          try {
            const secret = keyId ? await api.secrets.get(secretIdFor(providerId, keyId)) : null
            if (keyId && !secret) {
              lastError = 'A saved key could not be read from this browser.'
              continue
            }
            const models = await fetchModels(def, baseUrl, secret)
            put(providerId, { status: 'ready', models, fetchedAt: Date.now(), error: null })
            if (keyId) markKey(providerId, keyId, 'valid')
            return
          } catch (error) {
            lastError = error instanceof Error ? error.message : 'The model list could not be loaded.'
            if (keyId && error instanceof ProviderError && error.kind === 'auth') markKey(providerId, keyId, 'invalid')
          }
        }
        put(providerId, { status: 'error', error: lastError })
      }

      return {
        lists: {},
        load: (providerId, force = false) => {
          const existing = inflight.get(providerId)
          if (existing) return existing
          const list = get().lists[providerId]
          if (!force && list?.status === 'ready' && list.fetchedAt && Date.now() - list.fetchedAt < STALE_AFTER_MS) return Promise.resolve()
          const task = run(providerId).finally(() => inflight.delete(providerId))
          inflight.set(providerId, task)
          return task
        },
        loadAll: async (force = false) => {
          const settings = useSettings.getState()
          const ids = providerDefs(settings.customProviders)
            .filter((d) => d.keyOptional ? Boolean(settings.providers[d.id]?.keys.length) : (settings.providers[d.id]?.keys.length ?? 0) > 0)
            .map((d) => d.id)
          await Promise.all(ids.map((id) => get().load(id, force)))
        },
        forget: (providerId) => set((s) => {
          const { [providerId]: _gone, ...rest } = s.lists
          return { lists: rest }
        }),
      }
    },
    {
      name: 'relay.models',
      version: 1,
      partialize: (s) => ({
        lists: Object.fromEntries(Object.entries(s.lists).filter(([, l]) => l.status === 'ready').map(([id, l]) => [id, l])),
      }),
    },
  ),
)

function markKey(providerId: string, keyId: string, status: 'valid' | 'invalid'): void {
  const { providers, patch } = useSettings.getState()
  const config = providers[providerId]
  if (!config) return
  patch('providers', {
    ...providers,
    [providerId]: { ...config, keys: config.keys.map((k) => (k.id === keyId ? { ...k, status, checkedAt: Date.now() } : k)) },
  })
}

/* ---------- derived option lists ---------- */

export interface ModelOption {
  ref: ModelRef
  providerId: string
  providerName: string
  id: string
  label: string
  kind: ModelKind
  vision: boolean
  contextWindow: number | null
}

export interface OptionFilter {
  kinds?: ModelKind[]
  vision?: boolean
  /** Restrict to models the user turned on in the Models section. */
  enabledOnly?: boolean
}

export function selectOptions(
  lists: Record<string, ModelList>,
  customProviders: ReturnType<typeof useSettings.getState>['customProviders'],
  providers: ReturnType<typeof useSettings.getState>['providers'],
  enabled: ModelRef[],
  filter: OptionFilter = {},
): ModelOption[] {
  const enabledSet = new Set(enabled)
  const out: ModelOption[] = []
  for (const def of providerDefs(customProviders)) {
    const hasKey = (providers[def.id]?.keys.length ?? 0) > 0
    if (!hasKey && !def.keyOptional) continue
    for (const m of lists[def.id]?.models ?? []) {
      const ref = makeRef(def.id, m.id)
      if (filter.enabledOnly && !enabledSet.has(ref)) continue
      if (filter.kinds && !filter.kinds.includes(m.kind)) continue
      if (filter.vision && !m.vision) continue
      out.push({ ref, providerId: def.id, providerName: def.name, id: m.id, label: m.label, kind: m.kind, vision: m.vision, contextWindow: m.contextWindow })
    }
  }
  return out
}

export function describeRef(ref: ModelRef, customProviders: ReturnType<typeof useSettings.getState>['customProviders']): string {
  const parsed = parseRef(ref)
  if (!parsed) return ref
  const name = providerDefs(customProviders).find((d) => d.id === parsed.providerId)?.name ?? parsed.providerId
  return `${name} / ${parsed.modelId}`
}
