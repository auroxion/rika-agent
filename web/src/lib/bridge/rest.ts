import { ApiError, type ApiErrorCode } from '../api/client'
import type { BridgeConfig } from './config'

interface BridgeDetail {
  code?: string
  message?: string
}

function codeFor(status: number): ApiErrorCode {
  if (status === 401) return 'auth'
  if (status === 423) return 'locked'
  if (status === 404) return 'not_found'
  if (status === 409) return 'conflict'
  if (status >= 500) return 'network'
  return 'validation'
}

/**
 * One call against the local bridge. The bridge answers every failure with
 * `{detail: {code, message}}`, so its message is what the user sees.
 */
export async function bridgeFetch<T>(config: BridgeConfig, path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  try {
    response = await fetch(`${config.baseUrl}${path}`, {
      ...init,
      credentials: 'omit',
      headers: {
        'content-type': 'application/json',
        'x-aira-bridge-token': config.token,
        ...(init.headers as Record<string, string> | undefined),
      },
    })
  } catch {
    throw new ApiError('network', 'The local Aira bridge did not answer. Start it, then reload.')
  }
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: BridgeDetail } | null
    throw new ApiError(codeFor(response.status), body?.detail?.message ?? `The bridge refused that request (${response.status}).`)
  }
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}
