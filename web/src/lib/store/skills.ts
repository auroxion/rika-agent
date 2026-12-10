import { create } from 'zustand'
import { api } from '../api'
import type { NewSkillInput, Skill } from '../api/types'
import { reportError } from './ui'

type Status = 'idle' | 'loading' | 'ready' | 'error'

interface SkillsState {
  skills: Skill[]
  status: Status
  error?: string
  load: (force?: boolean) => Promise<void>
  add: (input: NewSkillInput) => Promise<Skill>
  update: (id: string, patch: Partial<Omit<Skill, 'id' | 'source'>>) => Promise<Skill>
  toggle: (id: string, enabled: boolean) => Promise<void>
  remove: (id: string) => Promise<void>
}

export const useSkills = create<SkillsState>((set, get) => ({
  skills: [],
  status: 'idle',
  load: async (force = false) => {
    if (!force && (get().status === 'loading' || get().status === 'ready')) return
    if (get().status !== 'ready') set({ status: 'loading', error: undefined })
    try {
      set({ skills: await api.skills.list(), status: 'ready' })
    } catch (error) {
      set({ status: 'error', error: error instanceof Error ? error.message : 'Could not load skills.' })
    }
  },
  add: async (input) => {
    const skill = await api.skills.add(input)
    set((s) => ({ skills: [...s.skills, skill] }))
    return skill
  },
  update: async (id, patch) => {
    const skill = await api.skills.update(id, patch)
    set((s) => ({ skills: s.skills.map((x) => (x.id === id ? skill : x)) }))
    return skill
  },
  toggle: async (id, enabled) => {
    const previous = get().skills
    set({ skills: previous.map((s) => (s.id === id ? { ...s, enabled } : s)) })
    try {
      await api.skills.update(id, { enabled })
    } catch (error) {
      set({ skills: previous })
      reportError(error)
    }
  },
  remove: async (id) => {
    await api.skills.remove(id)
    set((s) => ({ skills: s.skills.filter((x) => x.id !== id) }))
  },
}))
