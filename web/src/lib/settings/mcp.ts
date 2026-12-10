import { ProviderError, validateBaseUrl } from './providers'

export interface McpProbeResult {
  name: string
  version: string
  protocolVersion: string
  toolCount: number | null
}

const TIMEOUT_MS = 12_000
const PROTOCOL_VERSION = '2025-06-18'

export function validateMcpUrl(raw: string): string | null {
  return validateBaseUrl(raw)
}

async function rpc(url: string, headers: Record<string, string>, body: unknown, signal: AbortSignal): Promise<{ result: unknown; sessionId: string | null }> {
  let response: Response
  try {
    response = await fetch(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json, text/event-stream', ...headers },
      body: JSON.stringify(body),
      signal,
      credentials: 'omit',
      referrerPolicy: 'no-referrer',
    })
  } catch {
    throw new ProviderError('network', 'Could not reach the server. It may be offline, or it may block requests from a browser.')
  }
  if (response.status === 401 || response.status === 403) throw new ProviderError('auth', 'The server rejected the token.', response.status)
  if (!response.ok) throw new ProviderError('server', `The server answered with status ${response.status}.`, response.status)
  const text = await response.text()
  const contentType = response.headers.get('content-type') ?? ''
  let payload: unknown
  try {
    if (contentType.includes('text/event-stream')) {
      const line = text.split('\n').find((l) => l.startsWith('data:'))
      if (!line) throw new Error('empty')
      payload = JSON.parse(line.slice(5).trim())
    } else {
      payload = JSON.parse(text)
    }
  } catch {
    throw new ProviderError('format', 'The server did not answer with a JSON-RPC message.')
  }
  const message = payload as { result?: unknown; error?: { message?: string } }
  if (message.error) throw new ProviderError('server', message.error.message ?? 'The server reported an error.')
  return { result: message.result, sessionId: response.headers.get('mcp-session-id') }
}

/** Opens a session with an MCP server over streamable HTTP and counts its tools. */
export async function probeMcpServer(url: string, authHeader: string, token: string | null, outer?: AbortSignal): Promise<McpProbeResult> {
  const urlError = validateMcpUrl(url)
  if (urlError) throw new ProviderError('format', urlError)
  const timeout = AbortSignal.timeout(TIMEOUT_MS)
  const signal = outer ? AbortSignal.any([outer, timeout]) : timeout
  const headers: Record<string, string> = {}
  if (token) {
    if (!/^[A-Za-z][A-Za-z0-9-]{0,59}$/.test(authHeader)) throw new ProviderError('format', 'The header name is not valid.')
    headers[authHeader] = authHeader.toLowerCase() === 'authorization' && !/^(bearer|basic)\s/i.test(token) ? `Bearer ${token}` : token
  }
  const init = await rpc(url, headers, {
    jsonrpc: '2.0', id: 1, method: 'initialize',
    params: { protocolVersion: PROTOCOL_VERSION, capabilities: {}, clientInfo: { name: 'relay', version: '1.0.0' } },
  }, signal)
  const info = (init.result ?? {}) as { serverInfo?: { name?: string; version?: string }; protocolVersion?: string }
  const sessionHeaders = init.sessionId ? { ...headers, 'Mcp-Session-Id': init.sessionId } : headers
  let toolCount: number | null = null
  try {
    await rpc(url, sessionHeaders, { jsonrpc: '2.0', method: 'notifications/initialized' }, signal).catch(() => undefined)
    const tools = await rpc(url, sessionHeaders, { jsonrpc: '2.0', id: 2, method: 'tools/list', params: {} }, signal)
    const list = (tools.result as { tools?: unknown[] } | undefined)?.tools
    toolCount = Array.isArray(list) ? list.length : null
  } catch (error) {
    if (error instanceof ProviderError && error.kind === 'auth') throw error
  }
  return {
    name: info.serverInfo?.name ?? 'Unnamed server',
    version: info.serverInfo?.version ?? 'unknown',
    protocolVersion: info.protocolVersion ?? PROTOCOL_VERSION,
    toolCount,
  }
}
