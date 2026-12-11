import type { ApiClient } from './client'
import { ApiError } from './client'
import { createBridgeClient } from './http/client'
import { bridgeConfig } from '../bridge/config'

/**
 * The backend is the local Aira bridge and nothing else. This module used to
 * fall back to a client that simulated the whole runtime in the browser, which
 * meant a tab with no runtime showed conversations, messages and runs that never
 * happened. A surface with no runtime now says so instead.
 */
const bridge = bridgeConfig()

function noRuntime(): ApiClient {
  const fail = (): never => {
    throw new ApiError(
      'network',
      'Aira needs its runtime. Start the desktop app, or open this page from the one that is running.',
    )
  }
  const surface = new Proxy({}, { get: () => fail })
  return new Proxy({}, { get: () => surface }) as unknown as ApiClient
}

export const api: ApiClient = bridge ? createBridgeClient(bridge) : noRuntime()
export { ApiError } from './client'
export type { ApiClient } from './client'
export * from './types'
