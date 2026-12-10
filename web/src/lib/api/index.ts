import type { ApiClient } from './client'
import { createLocalApiClient } from './local/client'
import { createBridgeClient } from './http/client'
import { bridgeConfig } from '../bridge/config'

/**
 * The single place the backend is chosen. With a bridge connection the chat
 * surface talks to the local Aira bridge; without one the demo client runs so
 * the UI stays usable on its own.
 */
const local = createLocalApiClient()
const bridge = bridgeConfig()

export const api: ApiClient = bridge ? createBridgeClient(bridge, local) : local
export { ApiError } from './client'
export type { ApiClient } from './client'
export * from './types'
