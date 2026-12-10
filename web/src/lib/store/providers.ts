import { create } from 'zustand'
import { api, ApiError } from '../api'
import { newId } from '../id'
import {
  fetchModels, maskKey, normalizeBaseUrl, providerDefs, ProviderError, validateBaseUrl, validateKeyValue,
} from '../settings/providers'
import { parseRef, type ProviderKey } from '../settings/schema'
import { secretIdFor, useModels } from './models'
import { useSettings } from './settings'

function fail(field: string, message: string): never {
  throw new ApiError('validation', message, { [field]: message })
}

function definition(providerId: string) {
  const def = providerDefs(useSettings.getState().customProviders).find((d) => d.id === providerId)
  if (!def) throw new ApiError('not_found', 'This provider no longer exists.')
  return def
}

function writeKeys(providerId: string, update: (keys: ProviderKey[]) => ProviderKey[], baseUrl?: string): void {
  const { providers, patch } = useSettings.getState()
  const current = providers[providerId] ?? { baseUrl: '', keys: [] }
  patch('providers', {
    ...providers,
    [providerId]: { baseUrl: baseUrl ?? current.baseUrl, keys: update(current.keys) },
  })
}

/** Drops model choices that no longer have a provider with a key behind them. */
function pruneModels(providerId: string): void {
  const { models, generation, context, titles, multimodal, patch } = useSettings.getState()
  const gone = (ref: string | null) => (ref ? parseRef(ref)?.providerId === providerId : false)
  patch('models', { enabled: models.enabled.filter((r) => !gone(r)), defaultModel: gone(models.defaultModel) ? null : models.defaultModel })
  patch('generation', { fallback: { ...generation.fallback, models: generation.fallback.models.filter((r) => !gone(r)) } })
  patch('context', { autoCompact: { ...context.autoCompact, model: gone(context.autoCompact.model) ? null : context.autoCompact.model } })
  patch('titles', { model: gone(titles.model) ? null : titles.model })
  patch('multimodal', {
    transcription: { ...multimodal.transcription, model: gone(multimodal.transcription.model) ? null : multimodal.transcription.model },
    imageGeneration: { ...multimodal.imageGeneration, model: gone(multimodal.imageGeneration.model) ? null : multimodal.imageGeneration.model },
  })
}

interface ProvidersState {
  addKey: (providerId: string, label: string, value: string) => Promise<void>
  removeKey: (providerId: string, keyId: string) => Promise<void>
  renameKey: (providerId: string, keyId: string, label: string) => void
  testKey: (providerId: string, keyId: string) => Promise<number>
  setBaseUrl: (providerId: string, url: string) => void
  addCustom: (name: string, baseUrl: string) => string
  removeCustom: (providerId: string) => Promise<void>
}

export const useProviders = create<ProvidersState>(() => ({
  addKey: async (providerId, label, value) => {
    definition(providerId)
    const problem = validateKeyValue(value)
    if (problem) fail('key', problem)
    const name = label.trim().slice(0, 60)
    const existing = useSettings.getState().providers[providerId]?.keys ?? []
    const keyId = newId('key')
    await api.secrets.put(secretIdFor(providerId, keyId), value.trim())
    writeKeys(providerId, (keys) => [...keys, {
      id: keyId, label: name || `Key ${existing.length + 1}`, masked: maskKey(value), createdAt: Date.now(), status: 'unchecked',
    }])
    void useModels.getState().load(providerId, true)
  },

  removeKey: async (providerId, keyId) => {
    await api.secrets.remove(secretIdFor(providerId, keyId))
    writeKeys(providerId, (keys) => keys.filter((k) => k.id !== keyId))
    const remaining = useSettings.getState().providers[providerId]?.keys.length ?? 0
    if (remaining === 0 && !definition(providerId).keyOptional) {
      useModels.getState().forget(providerId)
      pruneModels(providerId)
    } else {
      void useModels.getState().load(providerId, true)
    }
  },

  renameKey: (providerId, keyId, label) => {
    const clean = label.trim().slice(0, 60)
    if (!clean) return
    writeKeys(providerId, (keys) => keys.map((k) => (k.id === keyId ? { ...k, label: clean } : k)))
  },

  testKey: async (providerId, keyId) => {
    const def = definition(providerId)
    const settings = useSettings.getState()
    const baseUrl = settings.providers[providerId]?.baseUrl || def.baseUrl
    const secret = await api.secrets.get(secretIdFor(providerId, keyId))
    if (!secret) throw new ApiError('not_found', 'This key could not be read from this browser. Remove it and add it again.')
    try {
      const models = await fetchModels(def, baseUrl, secret)
      writeKeys(providerId, (keys) => keys.map((k) => (k.id === keyId ? { ...k, status: 'valid', checkedAt: Date.now() } : k)))
      return models.length
    } catch (error) {
      if (error instanceof ProviderError && error.kind === 'auth') {
        writeKeys(providerId, (keys) => keys.map((k) => (k.id === keyId ? { ...k, status: 'invalid', checkedAt: Date.now() } : k)))
      }
      throw error
    }
  },

  setBaseUrl: (providerId, url) => {
    const def = definition(providerId)
    const trimmed = url.trim()
    if (trimmed && normalizeBaseUrl(trimmed) !== normalizeBaseUrl(def.baseUrl)) {
      const problem = validateBaseUrl(trimmed)
      if (problem) fail('baseUrl', problem)
    }
    const value = trimmed && normalizeBaseUrl(trimmed) !== normalizeBaseUrl(def.baseUrl) ? normalizeBaseUrl(trimmed) : ''
    if (def.custom) {
      const { customProviders, replace } = useSettings.getState()
      if (!value) fail('baseUrl', 'A custom provider needs an address.')
      replace('customProviders', customProviders.map((c) => (c.id === providerId ? { ...c, baseUrl: value } : c)))
    } else {
      writeKeys(providerId, (keys) => keys, value)
    }
    void useModels.getState().load(providerId, true)
  },

  addCustom: (name, baseUrl) => {
    const clean = name.trim().slice(0, 40)
    if (!clean) fail('name', 'Give this provider a name.')
    const problem = validateBaseUrl(baseUrl)
    if (problem) fail('baseUrl', problem)
    const { customProviders, replace } = useSettings.getState()
    if (customProviders.length >= 12) fail('name', 'You can add up to 12 custom providers.')
    const id = newId('custom')
    replace('customProviders', [...customProviders, { id, name: clean, baseUrl: normalizeBaseUrl(baseUrl) }])
    return id
  },

  removeCustom: async (providerId) => {
    await api.secrets.removeWithPrefix(`provider:${providerId}:`)
    const { customProviders, providers, replace } = useSettings.getState()
    replace('customProviders', customProviders.filter((c) => c.id !== providerId))
    const { [providerId]: _gone, ...rest } = providers
    replace('providers', rest)
    useModels.getState().forget(providerId)
    pruneModels(providerId)
  },
}))
