import { makeRef, type CustomProvider, type ModelRef } from './schema'

export type ProviderKind = 'openai' | 'anthropic' | 'google' | 'ollama'
export type ModelKind = 'chat' | 'image' | 'embedding' | 'audio' | 'other'

export interface ProviderDef {
  id: string
  name: string
  kind: ProviderKind
  baseUrl: string
  /** Providers that run on the user's own machine can work without a key. */
  keyOptional: boolean
  keyHint: string
  docsUrl: string
  custom?: boolean
}

/**
 * Connection details for each service. This is not a model list: models are
 * always fetched from the provider with the user's own key.
 */
export const PROVIDER_CATALOG: ProviderDef[] = [
  { id: 'openai', name: 'OpenAI', kind: 'openai', baseUrl: 'https://api.openai.com/v1', keyOptional: false, keyHint: 'Starts with sk-', docsUrl: 'https://platform.openai.com/api-keys' },
  { id: 'anthropic', name: 'Anthropic (Claude)', kind: 'anthropic', baseUrl: 'https://api.anthropic.com/v1', keyOptional: false, keyHint: 'Starts with sk-ant-', docsUrl: 'https://console.anthropic.com/settings/keys' },
  { id: 'google', name: 'Google (Gemini)', kind: 'google', baseUrl: 'https://generativelanguage.googleapis.com/v1beta', keyOptional: false, keyHint: 'Starts with AIza', docsUrl: 'https://aistudio.google.com/apikey' },
  { id: 'ollama', name: 'Ollama', kind: 'ollama', baseUrl: 'http://localhost:11434', keyOptional: true, keyHint: 'Only needed behind a proxy that requires a token', docsUrl: 'https://github.com/ollama/ollama/blob/main/docs/faq.md' },
  { id: 'openrouter', name: 'OpenRouter', kind: 'openai', baseUrl: 'https://openrouter.ai/api/v1', keyOptional: false, keyHint: 'Starts with sk-or-', docsUrl: 'https://openrouter.ai/settings/keys' },
  { id: 'mistral', name: 'Mistral', kind: 'openai', baseUrl: 'https://api.mistral.ai/v1', keyOptional: false, keyHint: 'From the Mistral console', docsUrl: 'https://console.mistral.ai/api-keys' },
  { id: 'groq', name: 'Groq', kind: 'openai', baseUrl: 'https://api.groq.com/openai/v1', keyOptional: false, keyHint: 'Starts with gsk_', docsUrl: 'https://console.groq.com/keys' },
  { id: 'xai', name: 'xAI', kind: 'openai', baseUrl: 'https://api.x.ai/v1', keyOptional: false, keyHint: 'Starts with xai-', docsUrl: 'https://console.x.ai' },
  { id: 'deepseek', name: 'DeepSeek', kind: 'openai', baseUrl: 'https://api.deepseek.com/v1', keyOptional: false, keyHint: 'Starts with sk-', docsUrl: 'https://platform.deepseek.com/api_keys' },
  { id: 'together', name: 'Together AI', kind: 'openai', baseUrl: 'https://api.together.xyz/v1', keyOptional: false, keyHint: 'From the Together dashboard', docsUrl: 'https://api.together.ai/settings/api-keys' },
]

export function providerDefs(custom: CustomProvider[]): ProviderDef[] {
  return [
    ...PROVIDER_CATALOG,
    ...custom.map<ProviderDef>((c) => ({
      id: c.id, name: c.name, kind: 'openai', baseUrl: c.baseUrl, keyOptional: true,
      keyHint: 'Sent as a Bearer token to your endpoint', docsUrl: '', custom: true,
    })),
  ]
}

/* ---------- validation and masking ---------- */

const LOOPBACK = new Set(['localhost', '127.0.0.1', '[::1]', '::1'])

/** Keys are only ever sent over HTTPS, or over plain HTTP to this machine. */
export function validateBaseUrl(raw: string): string | null {
  let url: URL
  try {
    url = new URL(raw.trim())
  } catch {
    return 'Enter a full URL such as https://api.example.com/v1.'
  }
  if (url.username || url.password) return 'Do not put credentials in the URL.'
  if (url.protocol === 'https:') return null
  if (url.protocol === 'http:' && LOOPBACK.has(url.hostname)) return null
  return 'Use https. Plain http is only allowed for localhost.'
}

export function normalizeBaseUrl(raw: string): string {
  return raw.trim().replace(/\/+$/, '')
}

export function validateKeyValue(value: string): string | null {
  const key = value.trim()
  if (key.length < 8) return 'This key is too short.'
  if (key.length > 512) return 'This key is too long.'
  if (/\s/.test(key)) return 'Keys cannot contain spaces or line breaks.'
  if (!/^[\x21-\x7e]+$/.test(key)) return 'Keys only contain printable ASCII characters.'
  return null
}

export function maskKey(value: string): string {
  const key = value.trim()
  if (key.length <= 12) return `…${key.slice(-2)}`
  return `${key.slice(0, 4)}…${key.slice(-4)}`
}

/* ---------- model listing ---------- */

export interface RemoteModel {
  id: string
  label: string
  kind: ModelKind
  vision: boolean
  contextWindow: number | null
  maxOutput: number | null
}

export class ProviderError extends Error {
  readonly status: number | null
  readonly kind: 'auth' | 'rate_limit' | 'network' | 'server' | 'format' | 'aborted'

  constructor(kind: ProviderError['kind'], message: string, status: number | null = null) {
    super(message)
    this.name = 'ProviderError'
    this.kind = kind
    this.status = status
  }
}

const REQUEST_TIMEOUT_MS = 15_000
const MAX_PAGES = 6

function inferKind(id: string): ModelKind {
  const name = id.toLowerCase()
  if (/embed|rerank/.test(name)) return 'embedding'
  if (/dall-e|gpt-image|imagen|flux|stable-diffusion|sdxl|\bimage\b/.test(name)) return 'image'
  if (/whisper|tts|transcribe|speech|realtime|audio/.test(name)) return 'audio'
  if (/moderation|guard/.test(name)) return 'other'
  return 'chat'
}

/** Vision support is not reported by most list endpoints, so this is a name based estimate. */
function inferVision(id: string): boolean {
  return /gpt-4o|gpt-4\.1|gpt-5|\bo\d|claude|gemini|gemma-?3|llava|vision|\bvl\b|-vl|pixtral|llama-?4|grok-(?:2-vision|4)|moondream/i.test(id)
}

function toPositiveInt(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) && value > 0 ? Math.round(value) : null
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : []
}

function obj(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null ? (value as Record<string, unknown>) : {}
}

async function getJson(url: string, headers: Record<string, string>, signal?: AbortSignal): Promise<unknown> {
  const timeout = AbortSignal.timeout(REQUEST_TIMEOUT_MS)
  const combined = signal ? AbortSignal.any([signal, timeout]) : timeout
  let response: Response
  try {
    response = await fetch(url, { method: 'GET', headers, signal: combined, credentials: 'omit', cache: 'no-store', referrerPolicy: 'no-referrer' })
  } catch {
    if (signal?.aborted) throw new ProviderError('aborted', 'The request was cancelled.')
    if (timeout.aborted) throw new ProviderError('network', 'The server did not answer within 15 seconds.')
    throw new ProviderError('network', 'Could not reach the server. It may be offline, or it may block requests from a browser.')
  }
  if (response.status === 401 || response.status === 403) throw new ProviderError('auth', 'The server rejected this key.', response.status)
  if (response.status === 429) throw new ProviderError('rate_limit', 'The provider is rate limiting this key. Try again shortly.', 429)
  if (!response.ok) throw new ProviderError('server', `The server answered with status ${response.status}.`, response.status)
  try {
    return await response.json()
  } catch {
    throw new ProviderError('format', 'The server answered with something that is not JSON.')
  }
}

function openAiHeaders(key: string | null): Record<string, string> {
  return key ? { Authorization: `Bearer ${key}`, Accept: 'application/json' } : { Accept: 'application/json' }
}

async function listOpenAiCompatible(baseUrl: string, key: string | null, signal?: AbortSignal): Promise<RemoteModel[]> {
  const body = await getJson(`${baseUrl}/models`, openAiHeaders(key), signal)
  const rows = Array.isArray(body) ? body : asArray(obj(body).data)
  if (!Array.isArray(body) && !Array.isArray(obj(body).data)) throw new ProviderError('format', 'The model list had an unexpected shape.')
  return rows.flatMap<RemoteModel>((row) => {
    const m = obj(row)
    if (typeof m.id !== 'string' || !m.id) return []
    const arch = obj(m.architecture)
    const outputs = asArray(arch.output_modalities).map(String)
    const inputs = asArray(arch.input_modalities).map(String)
    const kind = outputs.length ? (outputs.includes('text') ? 'chat' : outputs.includes('image') ? 'image' : inferKind(m.id)) : inferKind(m.id)
    return [{
      id: m.id,
      label: typeof m.name === 'string' && m.name ? m.name : m.id,
      kind,
      vision: inputs.length ? inputs.includes('image') : inferVision(m.id),
      contextWindow: toPositiveInt(m.context_length) ?? toPositiveInt(m.context_window),
      maxOutput: toPositiveInt(obj(m.top_provider).max_completion_tokens) ?? toPositiveInt(m.max_completion_tokens),
    }]
  })
}

async function listAnthropic(baseUrl: string, key: string, signal?: AbortSignal): Promise<RemoteModel[]> {
  const headers = {
    'x-api-key': key,
    'anthropic-version': '2023-06-01',
    'anthropic-dangerous-direct-browser-access': 'true',
    Accept: 'application/json',
  }
  const models: RemoteModel[] = []
  let after: string | null = null
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const url = `${baseUrl}/models?limit=100${after ? `&after_id=${encodeURIComponent(after)}` : ''}`
    const body = obj(await getJson(url, headers, signal))
    if (!Array.isArray(body.data)) throw new ProviderError('format', 'The model list had an unexpected shape.')
    for (const row of body.data) {
      const m = obj(row)
      if (typeof m.id !== 'string') continue
      models.push({
        id: m.id,
        label: typeof m.display_name === 'string' && m.display_name ? m.display_name : m.id,
        kind: 'chat',
        vision: true,
        contextWindow: toPositiveInt(m.max_input_tokens),
        maxOutput: toPositiveInt(m.max_tokens),
      })
    }
    if (body.has_more === true && typeof body.last_id === 'string') after = body.last_id
    else break
  }
  return models
}

async function listGoogle(baseUrl: string, key: string, signal?: AbortSignal): Promise<RemoteModel[]> {
  const headers = { 'x-goog-api-key': key, Accept: 'application/json' }
  const models: RemoteModel[] = []
  let token: string | null = null
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const url = `${baseUrl}/models?pageSize=200${token ? `&pageToken=${encodeURIComponent(token)}` : ''}`
    const body = obj(await getJson(url, headers, signal))
    if (!Array.isArray(body.models)) throw new ProviderError('format', 'The model list had an unexpected shape.')
    for (const row of body.models) {
      const m = obj(row)
      if (typeof m.name !== 'string') continue
      const id = m.name.replace(/^models\//, '')
      const methods = asArray(m.supportedGenerationMethods).map(String)
      const kind: ModelKind = methods.includes('embedContent') || methods.includes('embedText')
        ? 'embedding'
        : methods.includes('predict') || /imagen|image/.test(id)
          ? 'image'
          : methods.includes('generateContent') ? 'chat' : 'other'
      models.push({
        id,
        label: typeof m.displayName === 'string' && m.displayName ? m.displayName : id,
        kind,
        vision: kind === 'chat' && /gemini/i.test(id),
        contextWindow: toPositiveInt(m.inputTokenLimit),
        maxOutput: toPositiveInt(m.outputTokenLimit),
      })
    }
    if (typeof body.nextPageToken === 'string' && body.nextPageToken) token = body.nextPageToken
    else break
  }
  return models
}

async function listOllama(baseUrl: string, key: string | null, signal?: AbortSignal): Promise<RemoteModel[]> {
  const body = obj(await getJson(`${baseUrl}/api/tags`, openAiHeaders(key), signal))
  if (!Array.isArray(body.models)) throw new ProviderError('format', 'The model list had an unexpected shape.')
  return body.models.flatMap<RemoteModel>((row) => {
    const m = obj(row)
    const id = typeof m.model === 'string' ? m.model : typeof m.name === 'string' ? m.name : ''
    if (!id) return []
    const details = obj(m.details)
    const size = typeof details.parameter_size === 'string' ? ` (${details.parameter_size})` : ''
    return [{ id, label: `${id}${size}`, kind: inferKind(id), vision: inferVision(id), contextWindow: null, maxOutput: null }]
  })
}

export async function fetchModels(def: ProviderDef, baseUrl: string, key: string | null, signal?: AbortSignal): Promise<RemoteModel[]> {
  const urlError = validateBaseUrl(baseUrl)
  if (urlError) throw new ProviderError('format', urlError)
  if (!key && !def.keyOptional) throw new ProviderError('auth', 'Add a key for this provider first.')
  const base = normalizeBaseUrl(baseUrl)
  const models = await (async () => {
    switch (def.kind) {
      case 'anthropic': return listAnthropic(base, key as string, signal)
      case 'google': return listGoogle(base, key as string, signal)
      case 'ollama': return listOllama(base, key, signal)
      default: return listOpenAiCompatible(base, key, signal)
    }
  })()
  const seen = new Set<string>()
  return models.filter((m) => (seen.has(m.id) ? false : (seen.add(m.id), true))).sort((a, b) => a.label.localeCompare(b.label))
}

export function refFor(providerId: string, model: RemoteModel): ModelRef {
  return makeRef(providerId, model.id)
}
