import { create } from 'zustand'
import { persist } from 'zustand/middleware'
import { DEFAULT_SETTINGS, normalizeSettings, type AppSettings } from '../settings/schema'

export type { Theme } from '../settings/schema'

type Section = keyof AppSettings

interface SettingsState extends AppSettings {
  /** Shallow-merges into one section and re-validates the whole document. */
  patch: <S extends Section>(section: S, value: Partial<AppSettings[S]>) => void
  /** Replaces a whole section. Use for lists and records. */
  replace: <S extends Section>(section: S, value: AppSettings[S]) => void
  /** Replaces every section, for example after restoring a backup. */
  load: (next: AppSettings) => void
  reset: () => void
}

function pick(state: SettingsState): AppSettings {
  const { patch: _patch, replace: _replace, load: _load, reset: _reset, ...data } = state
  return data
}

export const SETTINGS_STORAGE_KEY = 'relay.settings'

export const useSettings = create<SettingsState>()(
  persist(
    (set, get) => ({
      ...DEFAULT_SETTINGS,
      patch: (section, value) => {
        const current = pick(get())
        const next = normalizeSettings({ ...current, [section]: { ...(current[section] as object), ...(value as object) } })
        set(next)
      },
      replace: (section, value) => set(normalizeSettings({ ...pick(get()), [section]: value })),
      load: (next) => set(normalizeSettings(next)),
      reset: () => set(DEFAULT_SETTINGS),
    }),
    {
      name: SETTINGS_STORAGE_KEY,
      version: 2,
      partialize: (state) => pick(state),
      migrate: (persisted, version) => {
        const old = (persisted ?? {}) as Record<string, unknown>
        if (version < 2) {
          // Version 1 stored four flat fields. The two demo fields moved to the demo store.
          return normalizeSettings({
            appearance: { theme: old.theme, smoothScroll: old.smoothScroll },
            generation: { defaultMode: old.defaultMode },
          })
        }
        return normalizeSettings(old)
      },
      merge: (persisted, current) => ({ ...current, ...normalizeSettings(persisted) }),
    },
  ),
)

export const settingsSnapshot = (): AppSettings => pick(useSettings.getState())
