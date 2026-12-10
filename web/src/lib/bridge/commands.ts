import { create } from 'zustand'
import { bridgeConfig } from './config'
import { bridgeFetch } from './rest'

/**
 * The slash commands the bridge will actually route.
 *
 * `command-router` is the one registry: the bridge's message handler, the
 * `/help` listing and this completion list all read it, so the composer can
 * never offer a command the runtime would reject. No bridge means no catalog,
 * and the popover stays out of the way instead of inventing commands.
 */

export interface BridgeCommand {
  name: string
  description: string
  arguments: string
}

interface CommandsBody {
  commands: BridgeCommand[]
}

interface CommandsStore {
  commands: BridgeCommand[]
  loading: boolean
  error: string
  load: () => Promise<void>
}

let inFlight: Promise<void> | null = null

export const useCommands = create<CommandsStore>((set, get) => ({
  commands: [],
  loading: false,
  error: '',
  load: async () => {
    const config = bridgeConfig()
    if (!config) return
    if (get().commands.length > 0 || inFlight) return inFlight ?? undefined
    set({ loading: true, error: '' })
    inFlight = (async () => {
      try {
        const body = await bridgeFetch<CommandsBody>(config, '/api/commands')
        set({ commands: body.commands ?? [], loading: false })
      } catch (error) {
        set({ loading: false, error: error instanceof Error ? error.message : 'Could not load slash commands.' })
      } finally {
        inFlight = null
      }
    })()
    return inFlight
  },
}))
