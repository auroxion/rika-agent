import { create } from 'zustand'
import { ApiError } from '../api'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * Per-chat tool permissions and the tool registry.
 *
 * The bridge decides what a chat may do category by category (allow, ask first,
 * never) and pauses a run with an approval card when a category is set to ask.
 * The web never called either route, so the only answer available was the card
 * in the moment, and a chat could not be told "stop asking me about this".
 */

export const DECISIONS = ['allow', 'ask', 'deny'] as const
export type Decision = (typeof DECISIONS)[number]

export const DECISION_LABEL: Record<Decision, string> = {
  allow: 'Allow',
  ask: 'Ask first',
  deny: 'Never',
}

export interface Tool {
  name: string
  category: string
  timeout_seconds: number
  mutates: boolean
  approval: string
  requires_vision: boolean
}

interface RegistryBody {
  categories: string[]
  tools: Tool[]
}

interface StateBody {
  state?: { tool_policy?: Record<string, string> }
  tool_policy?: Record<string, string>
}

interface ToolPolicyStore {
  chatId: string | null
  tools: Tool[]
  categories: string[]
  policy: Record<string, string>
  loading: boolean
  saving: string
  error: string
  load: (chatId: string) => Promise<void>
  decide: (chatId: string, category: string, decision: Decision) => Promise<void>
  applyFrame: (chatId: string, frame: Record<string, unknown>) => void
}

function message(error: unknown, fallback: string): string {
  return error instanceof ApiError ? error.message : fallback
}

export const useToolPolicy = create<ToolPolicyStore>((set, get) => ({
  chatId: null,
  tools: [],
  categories: [],
  policy: {},
  loading: false,
  saving: '',
  error: '',

  load: async (chatId) => {
    const config = bridgeConfig()
    if (!config) return
    set({ chatId, loading: true, error: '' })
    try {
      const [registry, state] = await Promise.all([
        bridgeFetch<RegistryBody>(config, '/api/agent-tools'),
        bridgeFetch<StateBody>(config, `/api/conversations/${encodeURIComponent(chatId)}/state`),
      ])
      if (get().chatId !== chatId) return
      const policy = state.state?.tool_policy ?? state.tool_policy ?? {}
      set({
        tools: registry.tools,
        categories: registry.categories.length ? registry.categories : [...new Set(registry.tools.map((tool) => tool.category))],
        policy,
        loading: false,
      })
    } catch (error) {
      if (get().chatId !== chatId) return
      set({ loading: false, error: message(error, 'The bridge did not return this chat’s tool permissions.') })
    }
  },

  /** The route replaces the whole policy, so every category is sent on each change. */
  decide: async (chatId, category, decision) => {
    const config = bridgeConfig()
    if (!config) return
    const next = { ...get().policy, [category]: decision }
    set({ saving: category, error: '', policy: next })
    try {
      const body = await bridgeFetch<StateBody>(config, `/api/conversations/${encodeURIComponent(chatId)}/tool-policy`, {
        method: 'PUT',
        body: JSON.stringify({ policy: next }),
      })
      if (get().chatId !== chatId) return
      const policy = body.state?.tool_policy ?? body.tool_policy ?? next
      set({ policy, saving: '' })
    } catch (error) {
      if (get().chatId !== chatId) return
      set({ saving: '', error: message(error, 'The bridge refused that permission.') })
      await get().load(chatId)
    }
  },

  /** The bridge also updates the policy itself when an approval card is allowed. */
  applyFrame: (chatId, frame) => {
    if (get().chatId !== chatId) return
    const state = frame.state as { tool_policy?: Record<string, string> } | undefined
    if (state?.tool_policy) set({ policy: state.tool_policy })
  },
}))
