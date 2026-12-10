import { create } from 'zustand'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * The skills one chat has, and the reviewed way to add one.
 *
 * The library page edits skills globally; a chat turns them on for itself, and
 * the bridge checks each skill's Markdown against its digest before use. Drafting
 * is deterministic (no provider call): the bridge writes a template, the user
 * reviews it, and only the reviewed text is saved.
 */

export interface ChatSkill {
  id: string
  name: string
  description: string
  scope: string
  license: string | null
  compatibility: string | null
  active: boolean
}

interface SkillsBody {
  skills: ChatSkill[]
}

interface DraftBody {
  skill_id: string
  markdown: string
  requires_review: boolean
}

interface ChatSkillsStore {
  chatId: string | null
  skills: ChatSkill[]
  loading: boolean
  busy: string
  error: string
  draftSkillId: string
  draftMarkdown: string
  drafting: boolean
  load: (chatId: string) => Promise<void>
  activate: (chatId: string, skillId: string) => Promise<void>
  deactivate: (chatId: string, skillId: string) => Promise<void>
  draft: (chatId: string, goal: string) => Promise<boolean>
  editDraft: (markdown: string) => void
  saveDraft: (chatId: string) => Promise<boolean>
  discardDraft: () => void
}

function reason(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export const useChatSkills = create<ChatSkillsStore>((set, get) => ({
  chatId: null,
  skills: [],
  loading: false,
  busy: '',
  error: '',
  draftSkillId: '',
  draftMarkdown: '',
  drafting: false,

  load: async (chatId) => {
    const config = bridgeConfig()
    if (!config) return
    set({ chatId, loading: true, error: '' })
    try {
      const body = await bridgeFetch<SkillsBody>(config, `/api/skills/${encodeURIComponent(chatId)}`)
      if (get().chatId !== chatId) return
      set({ skills: body.skills, loading: false })
    } catch (error) {
      if (get().chatId !== chatId) return
      set({ loading: false, error: reason(error, 'The bridge did not return this chat’s skills.') })
    }
  },

  activate: async (chatId, skillId) => {
    const config = bridgeConfig()
    if (!config) return
    set({ busy: skillId, error: '' })
    try {
      await bridgeFetch<unknown>(config, `/api/skills/${encodeURIComponent(chatId)}/activate`, {
        method: 'POST',
        body: JSON.stringify({ skill_id: skillId }),
      })
      await get().load(chatId)
    } catch (error) {
      set({ error: reason(error, 'The bridge refused that skill.') })
    } finally {
      set({ busy: '' })
    }
  },

  deactivate: async (chatId, skillId) => {
    const config = bridgeConfig()
    if (!config) return
    set({ busy: skillId, error: '' })
    try {
      await bridgeFetch<unknown>(config, `/api/skills/${encodeURIComponent(chatId)}/${encodeURIComponent(skillId)}`, {
        method: 'DELETE',
      })
      await get().load(chatId)
    } catch (error) {
      set({ error: reason(error, 'The bridge refused to turn that skill off.') })
    } finally {
      set({ busy: '' })
    }
  },

  /** Ask for a template. Nothing is saved until the reviewed text is submitted. */
  draft: async (chatId, goal) => {
    const config = bridgeConfig()
    if (!config || !goal.trim()) return false
    set({ drafting: true, error: '' })
    try {
      const body = await bridgeFetch<DraftBody>(config, `/api/skills/${encodeURIComponent(chatId)}/draft`, {
        method: 'POST',
        body: JSON.stringify({ goal: goal.trim() }),
      })
      set({ drafting: false, draftSkillId: body.skill_id, draftMarkdown: body.markdown })
      return true
    } catch (error) {
      set({ drafting: false, error: reason(error, 'The bridge could not draft that skill.') })
      return false
    }
  },

  editDraft: (markdown) => set({ draftMarkdown: markdown }),

  saveDraft: async (chatId) => {
    const config = bridgeConfig()
    const { draftSkillId, draftMarkdown } = get()
    if (!config || !draftSkillId || !draftMarkdown.trim()) return false
    set({ busy: draftSkillId, error: '' })
    try {
      await bridgeFetch<unknown>(config, `/api/skills/${encodeURIComponent(chatId)}/save`, {
        method: 'POST',
        body: JSON.stringify({ skill_id: draftSkillId, markdown: draftMarkdown }),
      })
      set({ busy: '', draftSkillId: '', draftMarkdown: '' })
      await get().load(chatId)
      return true
    } catch (error) {
      set({ busy: '', error: reason(error, 'The bridge refused that skill.') })
      return false
    }
  },

  discardDraft: () => set({ draftSkillId: '', draftMarkdown: '', error: '' }),
}))
