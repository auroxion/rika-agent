import { create } from 'zustand'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * Who Aira is talking to: the profile the user set up, and whether setup is done.
 *
 * The bridge keeps this in its own store (display name, interests, an avatar
 * path, and a first-run flag). The web had no first-run flow and never read the
 * profile, so a fresh install dropped straight into an empty chat with no name.
 */

export interface Profile {
  display_name: string
  avatar_path: string | null
  interests: string[]
  workspace_path: string
  base_image_path: string | null
}

interface Onboarding {
  complete: boolean
  provider_profile_count: number
  locked?: boolean
}

interface CustomizationStore {
  loaded: boolean
  profile: Profile
  avatar: string
  onboarding: Onboarding | null
  error: string
  load: () => Promise<void>
  save: (patch: Partial<Profile>) => Promise<boolean>
  uploadAvatar: (file: File) => Promise<boolean>
  clearAvatar: () => Promise<void>
  complete: () => Promise<boolean>
}

const EMPTY: Profile = {
  display_name: '',
  avatar_path: null,
  interests: [],
  workspace_path: '',
  base_image_path: null,
}

function reason(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

async function toBase64(file: File): Promise<string> {
  const bytes = new Uint8Array(await file.arrayBuffer())
  let binary = ''
  const chunk = 0x8000
  for (let index = 0; index < bytes.length; index += chunk) {
    binary += String.fromCharCode(...bytes.subarray(index, index + chunk))
  }
  return btoa(binary)
}

export const useCustomization = create<CustomizationStore>((set, get) => ({
  loaded: false,
  profile: EMPTY,
  avatar: '',
  onboarding: null,
  error: '',

  load: async () => {
    const config = bridgeConfig()
    if (!config) return
    try {
      const [profile, onboarding] = await Promise.all([
        bridgeFetch<Profile>(config, '/api/customization'),
        bridgeFetch<Onboarding>(config, '/api/onboarding'),
      ])
      set({ profile, onboarding, loaded: true, error: '' })
      if (profile.avatar_path) {
        try {
          const picture = await bridgeFetch<{ media_type: string; data_base64: string }>(config, '/api/customization/avatar')
          set({ avatar: `data:${picture.media_type};base64,${picture.data_base64}` })
        } catch {
          // A path the bridge cannot read is not an error worth blocking setup for.
          set({ avatar: '' })
        }
      } else {
        set({ avatar: '' })
      }
    } catch (error) {
      set({ loaded: true, error: reason(error, 'The bridge did not return this machine’s profile.') })
    }
  },

  save: async (patch) => {
    const config = bridgeConfig()
    if (!config) return false
    try {
      const profile = await bridgeFetch<Profile>(config, '/api/customization', {
        method: 'PUT',
        body: JSON.stringify(patch),
      })
      set({ profile, error: '' })
      return true
    } catch (error) {
      set({ error: reason(error, 'The bridge refused that profile change.') })
      return false
    }
  },

  uploadAvatar: async (file) => {
    const config = bridgeConfig()
    if (!config) return false
    try {
      const profile = await bridgeFetch<Profile>(config, '/api/customization/avatar', {
        method: 'POST',
        body: JSON.stringify({ media_type: file.type || 'image/png', data_base64: await toBase64(file) }),
      })
      set({ profile, error: '' })
      const picture = await bridgeFetch<{ media_type: string; data_base64: string }>(config, '/api/customization/avatar')
      set({ avatar: `data:${picture.media_type};base64,${picture.data_base64}` })
      return true
    } catch (error) {
      set({ error: reason(error, 'The bridge refused that picture.') })
      return false
    }
  },

  clearAvatar: async () => {
    await get().save({ avatar_path: null })
    set({ avatar: '' })
  },

  complete: async () => {
    const config = bridgeConfig()
    if (!config) return false
    try {
      const onboarding = await bridgeFetch<Onboarding>(config, '/api/onboarding/complete', {
        method: 'POST',
        // The fields worth collecting are settings, and Settings owns those; the
        // profile was already written through /api/customization.
        body: JSON.stringify({ values: {} }),
      })
      set({ onboarding })
      return onboarding.complete
    } catch (error) {
      set({ error: reason(error, 'Setup could not be recorded.') })
      return false
    }
  },
}))
