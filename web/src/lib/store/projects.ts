import { create } from 'zustand'
import { api } from '../api'
import type { Project } from '../api/types'
import { useChats } from './chats'
import { reportError } from './ui'

type Status = 'idle' | 'loading' | 'ready' | 'error'

interface ProjectsState {
  projects: Project[]
  status: Status
  error?: string
  load: (force?: boolean) => Promise<void>
  create: (name: string) => Promise<Project>
  update: (id: string, patch: Partial<Pick<Project, 'name' | 'instruction' | 'memory'>>) => Promise<Project>
  remove: (id: string) => Promise<void>
  moveChat: (projectId: string, chatId: string, folderId?: string) => Promise<void>
  removeChat: (projectId: string, chatId: string) => Promise<void>
  addFolder: (projectId: string, name: string, parentId: string | null) => Promise<void>
  renameFolder: (projectId: string, folderId: string, name: string) => Promise<void>
  deleteFolder: (projectId: string, folderId: string) => Promise<void>
}

const replace = (list: Project[], project: Project) => list.map((p) => (p.id === project.id ? project : p))

export const useProjects = create<ProjectsState>((set, get) => ({
  projects: [],
  status: 'idle',
  load: async (force = false) => {
    if (!force && (get().status === 'loading' || get().status === 'ready')) return
    if (get().status !== 'ready') set({ status: 'loading', error: undefined })
    try {
      set({ projects: await api.projects.list(), status: 'ready' })
    } catch (error) {
      set({ status: 'error', error: error instanceof Error ? error.message : 'Could not load projects.' })
    }
  },
  create: async (name) => {
    const project = await api.projects.create(name)
    set((s) => ({ projects: [project, ...s.projects] }))
    return project
  },
  update: async (id, patch) => {
    const project = await api.projects.update(id, patch)
    set((s) => ({ projects: replace(s.projects, project) }))
    return project
  },
  remove: async (id) => {
    await api.projects.delete(id)
    set((s) => ({ projects: s.projects.filter((p) => p.id !== id) }))
    await useChats.getState().load(true)
  },
  moveChat: async (projectId, chatId, folderId) => {
    try {
      await api.projects.addChat(projectId, chatId, folderId)
      await Promise.all([get().load(true), useChats.getState().load(true)])
    } catch (error) {
      reportError(error)
    }
  },
  removeChat: async (projectId, chatId) => {
    try {
      await api.projects.removeChat(projectId, chatId)
      await Promise.all([get().load(true), useChats.getState().load(true)])
    } catch (error) {
      reportError(error)
    }
  },
  addFolder: async (projectId, name, parentId) => {
    const project = await api.projects.addFolder(projectId, name, parentId)
    set((s) => ({ projects: replace(s.projects, project) }))
  },
  renameFolder: async (projectId, folderId, name) => {
    const project = await api.projects.renameFolder(projectId, folderId, name)
    set((s) => ({ projects: replace(s.projects, project) }))
  },
  deleteFolder: async (projectId, folderId) => {
    const project = await api.projects.deleteFolder(projectId, folderId)
    set((s) => ({ projects: replace(s.projects, project) }))
    await useChats.getState().load(true)
  },
}))
