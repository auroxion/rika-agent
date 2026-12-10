import type { ApiClient } from './client'
import { createLocalApiClient } from './local/client'

/**
 * The single place the backend is chosen. Swap createLocalApiClient for an
 * HTTP implementation of ApiClient when the server exists; nothing else changes.
 */
export const api: ApiClient = createLocalApiClient()
export { ApiError } from './client'
export type { ApiClient } from './client'
export * from './types'
