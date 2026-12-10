import type { Mode } from '../api/types'

/* ---------- identifiers ---------- */

/** A model is addressed as `${providerId}::${modelId}`. Model ids may contain ":" or "/", so the separator is two colons. */
export type ModelRef = string
const REF_SEPARATOR = '::'

export function makeRef(providerId: string, modelId: string): ModelRef {
  return `${providerId}${REF_SEPARATOR}${modelId}`
}

export function parseRef(ref: ModelRef): { providerId: string; modelId: string } | null {
  const at = ref.indexOf(REF_SEPARATOR)
  if (at < 1 || at + REF_SEPARATOR.length >= ref.length) return null
  return { providerId: ref.slice(0, at), modelId: ref.slice(at + REF_SEPARATOR.length) }
}

/* ---------- types ---------- */

export type Theme = 'system' | 'light' | 'dark'
export type TextSize = 'small' | 'default' | 'large'
export type KeyStatus = 'unchecked' | 'valid' | 'invalid'

export interface ProviderKey {
  id: string
  label: string
  /** Display form only. The secret itself lives in the secrets store. */
  masked: string
  createdAt: number
  status: KeyStatus
  checkedAt?: number
}

export interface ProviderConfig {
  baseUrl: string
  keys: ProviderKey[]
}

export interface CustomProvider {
  id: string
  name: string
  baseUrl: string
}

export interface SystemPrompt {
  id: string
  name: string
  content: string
}

export type ServiceTier = 'auto' | 'standard' | 'flex' | 'priority'
export type ThinkingEffort = 'minimal' | 'low' | 'medium' | 'high'
export type FallbackTrigger = 'rate_limit' | 'server_error' | 'timeout' | 'context_length'

export interface GenerationSettings {
  defaultMode: Mode
  stream: boolean
  serviceTier: ServiceTier
  temperature: number
  topP: number
  topK: number | null
  maxOutputTokens: number | null
  frequencyPenalty: number
  presencePenalty: number
  seed: number | null
  stopSequences: string[]
  thinking: { enabled: boolean; effort: ThinkingEffort; budgetTokens: number | null }
  fallback: { enabled: boolean; models: ModelRef[]; maxAttempts: number; triggers: FallbackTrigger[] }
}

export interface ContextSettings {
  windowTokens: number
  keepRecentMessages: number
  autoCompact: { enabled: boolean; thresholdPercent: number; model: ModelRef | null; prompt: string }
}

export interface TitleSettings {
  enabled: boolean
  model: ModelRef | null
  maxWords: number
  prompt: string
}

export type ImageSize = 'auto' | '1024x1024' | '1536x1024' | '1024x1536'
export type ImageQuality = 'auto' | 'low' | 'medium' | 'high'

export interface MultimodalSettings {
  transcription: { enabled: boolean; model: ModelRef | null; prompt: string; maxImageMb: number }
  imageGeneration: { enabled: boolean; model: ModelRef | null; size: ImageSize; quality: ImageQuality; count: number }
}

export interface McpServer {
  id: string
  name: string
  url: string
  enabled: boolean
  /** Name of the header that carries the token, for example "Authorization". The token is in the secrets store. */
  authHeader: string
}

export type SearchProviderId = 'tavily' | 'brave' | 'serper' | 'exa' | 'searxng'
export type SandboxMode = 'off' | 'ask' | 'allowlist'
export type MachineAccess = 'none' | 'read' | 'readwrite'
export type SchedulePrecision = 'second' | 'minute' | 'five_minutes' | 'hour'
export type MissedRunPolicy = 'skip' | 'run_once' | 'catch_up'
export type ScheduleUnit = 'minutes' | 'hours' | 'days'

export interface AutomationTask {
  id: string
  name: string
  prompt: string
  everyValue: number
  everyUnit: ScheduleUnit
  enabled: boolean
}

export interface ToolSettings {
  mcp: { servers: McpServer[] }
  conversationSearch: { enabled: boolean; scope: 'all' | 'project' | 'current'; maxResults: number }
  sandbox: {
    mode: SandboxMode
    allowlist: string[]
    machineAccess: MachineAccess
    network: boolean
    timeoutSec: number
    memoryMb: number
    workdir: string
    endpoint: string
  }
  webSearch: { enabled: boolean; provider: SearchProviderId; maxResults: number; depth: 'basic' | 'advanced'; baseUrl: string }
  automation: {
    enabled: boolean
    precision: SchedulePrecision
    maxConcurrent: number
    loopMaxIterations: number
    loopDelaySec: number
    missedRuns: MissedRunPolicy
    tasks: AutomationTask[]
  }
}

export interface MemorySettings {
  enabled: boolean
  autoAdd: boolean
  dedupeThreshold: number
}

export interface AppSettings {
  appearance: { theme: Theme; textSize: TextSize; smoothScroll: boolean }
  providers: Record<string, ProviderConfig>
  customProviders: CustomProvider[]
  models: { enabled: ModelRef[]; defaultModel: ModelRef | null }
  prompts: { items: SystemPrompt[]; defaultId: string | null }
  generation: GenerationSettings
  context: ContextSettings
  titles: TitleSettings
  multimodal: MultimodalSettings
  tools: ToolSettings
  memory: MemorySettings
  skills: { enabled: boolean }
}

/* ---------- defaults ---------- */

export const CONTEXT_STEPS = [4096, 8192, 16384, 32768, 65536, 128000, 200000, 256000, 512000, 1000000, 2000000] as const

export const DEFAULT_SYSTEM_PROMPT =
  'You are a careful assistant. Answer the question that was asked, show your reasoning when it affects the result, cite a source for every claim you took from the web, and say plainly when you are unsure.'

export const DEFAULT_COMPACT_PROMPT =
  'Summarize the conversation so far for yourself. Keep decisions, constraints, names, numbers and open questions. Drop pleasantries and repeated content. Write in short paragraphs.'

export const DEFAULT_TITLE_PROMPT =
  'Write a title for this conversation. Use the same language as the user. Do not use quotation marks or end punctuation.'

export const DEFAULT_TRANSCRIPTION_PROMPT =
  'Transcribe all text visible in the image exactly as written, then describe any chart, table or diagram in two sentences.'

export const DEFAULT_SETTINGS: AppSettings = {
  appearance: { theme: 'system', textSize: 'default', smoothScroll: true },
  providers: {},
  customProviders: [],
  models: { enabled: [], defaultModel: null },
  prompts: { items: [{ id: 'prompt_default', name: 'Default', content: DEFAULT_SYSTEM_PROMPT }], defaultId: 'prompt_default' },
  generation: {
    defaultMode: 'auto',
    stream: true,
    serviceTier: 'auto',
    temperature: 0.7,
    topP: 1,
    topK: null,
    maxOutputTokens: null,
    frequencyPenalty: 0,
    presencePenalty: 0,
    seed: null,
    stopSequences: [],
    thinking: { enabled: false, effort: 'medium', budgetTokens: null },
    fallback: { enabled: false, models: [], maxAttempts: 2, triggers: ['rate_limit', 'server_error', 'timeout'] },
  },
  context: {
    windowTokens: 128000,
    keepRecentMessages: 8,
    autoCompact: { enabled: true, thresholdPercent: 80, model: null, prompt: DEFAULT_COMPACT_PROMPT },
  },
  titles: { enabled: true, model: null, maxWords: 6, prompt: DEFAULT_TITLE_PROMPT },
  multimodal: {
    transcription: { enabled: true, model: null, prompt: DEFAULT_TRANSCRIPTION_PROMPT, maxImageMb: 8 },
    imageGeneration: { enabled: false, model: null, size: 'auto', quality: 'auto', count: 1 },
  },
  tools: {
    mcp: { servers: [] },
    conversationSearch: { enabled: true, scope: 'all', maxResults: 5 },
    sandbox: {
      mode: 'off', allowlist: [], machineAccess: 'none', network: false, timeoutSec: 30, memoryMb: 512, workdir: '/workspace', endpoint: '',
    },
    webSearch: { enabled: true, provider: 'tavily', maxResults: 5, depth: 'basic', baseUrl: '' },
    automation: {
      enabled: false, precision: 'minute', maxConcurrent: 2, loopMaxIterations: 10, loopDelaySec: 5, missedRuns: 'skip', tasks: [],
    },
  },
  memory: { enabled: true, autoAdd: true, dedupeThreshold: 0.8 },
  skills: { enabled: true },
}

/* ---------- coercion helpers ---------- */

type Rec = Record<string, unknown>

function rec(value: unknown): Rec {
  return typeof value === 'object' && value !== null && !Array.isArray(value) ? (value as Rec) : {}
}

export function num(value: unknown, min: number, max: number, fallback: number): number {
  return typeof value === 'number' && Number.isFinite(value) ? Math.min(max, Math.max(min, value)) : fallback
}

function int(value: unknown, min: number, max: number, fallback: number): number {
  return Math.round(num(value, min, max, fallback))
}

function nullableInt(value: unknown, min: number, max: number): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? Math.round(Math.min(max, Math.max(min, value))) : null
}

function bool(value: unknown, fallback: boolean): boolean {
  return typeof value === 'boolean' ? value : fallback
}

function str(value: unknown, max: number, fallback: string): string {
  return typeof value === 'string' ? value.slice(0, max) : fallback
}

function oneOf<T extends string>(value: unknown, options: readonly T[], fallback: T): T {
  return typeof value === 'string' && (options as readonly string[]).includes(value) ? (value as T) : fallback
}

function list<T>(value: unknown, max: number, map: (item: unknown) => T | null): T[] {
  if (!Array.isArray(value)) return []
  const out: T[] = []
  for (const item of value) {
    const mapped = map(item)
    if (mapped !== null) out.push(mapped)
    if (out.length >= max) break
  }
  return out
}

function ref(value: unknown): ModelRef | null {
  return typeof value === 'string' && parseRef(value) ? value : null
}

function unique<T>(items: T[]): T[] {
  return [...new Set(items)]
}

/* ---------- normalization ---------- */

function normalizeKey(raw: unknown): ProviderKey | null {
  const r = rec(raw)
  if (typeof r.id !== 'string' || !r.id) return null
  return {
    id: r.id.slice(0, 80),
    label: str(r.label, 60, 'Key'),
    masked: str(r.masked, 40, ''),
    createdAt: num(r.createdAt, 0, Number.MAX_SAFE_INTEGER, 0),
    status: oneOf(r.status, ['unchecked', 'valid', 'invalid'] as const, 'unchecked'),
    checkedAt: typeof r.checkedAt === 'number' ? r.checkedAt : undefined,
  }
}

function normalizeMcp(raw: unknown): McpServer | null {
  const r = rec(raw)
  if (typeof r.id !== 'string' || !r.id || typeof r.url !== 'string') return null
  return {
    id: r.id.slice(0, 80),
    name: str(r.name, 60, 'Server'),
    url: r.url.slice(0, 500),
    enabled: bool(r.enabled, true),
    authHeader: str(r.authHeader, 60, 'Authorization'),
  }
}

function normalizeTask(raw: unknown): AutomationTask | null {
  const r = rec(raw)
  if (typeof r.id !== 'string' || !r.id) return null
  return {
    id: r.id.slice(0, 80),
    name: str(r.name, 80, 'Task'),
    prompt: str(r.prompt, 4000, ''),
    everyValue: int(r.everyValue, 1, 365, 1),
    everyUnit: oneOf(r.everyUnit, ['minutes', 'hours', 'days'] as const, 'days'),
    enabled: bool(r.enabled, true),
  }
}

export function normalizeSettings(raw: unknown): AppSettings {
  const d = DEFAULT_SETTINGS
  const r = rec(raw)
  const a = rec(r.appearance)
  const g = rec(r.generation)
  const gt = rec(g.thinking)
  const gf = rec(g.fallback)
  const c = rec(r.context)
  const ca = rec(c.autoCompact)
  const t = rec(r.titles)
  const m = rec(r.multimodal)
  const mt = rec(m.transcription)
  const mi = rec(m.imageGeneration)
  const tl = rec(r.tools)
  const cs = rec(tl.conversationSearch)
  const sb = rec(tl.sandbox)
  const ws = rec(tl.webSearch)
  const au = rec(tl.automation)
  const me = rec(r.memory)
  const pr = rec(r.prompts)

  const providers: Record<string, ProviderConfig> = {}
  for (const [id, value] of Object.entries(rec(r.providers)).slice(0, 40)) {
    const p = rec(value)
    providers[id.slice(0, 60)] = {
      baseUrl: str(p.baseUrl, 300, ''),
      keys: list(p.keys, 20, normalizeKey),
    }
  }

  const prompts = list(pr.items, 30, (item): SystemPrompt | null => {
    const p = rec(item)
    if (typeof p.id !== 'string' || !p.id) return null
    return { id: p.id.slice(0, 80), name: str(p.name, 60, 'Prompt'), content: str(p.content, 12000, '') }
  })
  const promptItems = prompts.length ? prompts : d.prompts.items
  const defaultId = typeof pr.defaultId === 'string' && promptItems.some((p) => p.id === pr.defaultId) ? pr.defaultId : (promptItems[0]?.id ?? null)

  return {
    appearance: {
      theme: oneOf(a.theme, ['system', 'light', 'dark'] as const, d.appearance.theme),
      textSize: oneOf(a.textSize, ['small', 'default', 'large'] as const, d.appearance.textSize),
      smoothScroll: bool(a.smoothScroll, d.appearance.smoothScroll),
    },
    providers,
    customProviders: list(r.customProviders, 12, (item): CustomProvider | null => {
      const p = rec(item)
      if (typeof p.id !== 'string' || !p.id || typeof p.baseUrl !== 'string') return null
      return { id: p.id.slice(0, 60), name: str(p.name, 40, 'Custom'), baseUrl: p.baseUrl.slice(0, 300) }
    }),
    models: {
      enabled: unique(list(rec(r.models).enabled, 500, ref)),
      defaultModel: ref(rec(r.models).defaultModel),
    },
    prompts: { items: promptItems, defaultId },
    generation: {
      defaultMode: oneOf(g.defaultMode, ['auto', 'fast', 'agent'] as const, d.generation.defaultMode),
      stream: bool(g.stream, d.generation.stream),
      serviceTier: oneOf(g.serviceTier, ['auto', 'standard', 'flex', 'priority'] as const, d.generation.serviceTier),
      temperature: num(g.temperature, 0, 2, d.generation.temperature),
      topP: num(g.topP, 0, 1, d.generation.topP),
      topK: nullableInt(g.topK, 1, 1000),
      maxOutputTokens: nullableInt(g.maxOutputTokens, 1, 1_000_000),
      frequencyPenalty: num(g.frequencyPenalty, -2, 2, 0),
      presencePenalty: num(g.presencePenalty, -2, 2, 0),
      seed: nullableInt(g.seed, 0, 2_147_483_647),
      stopSequences: list(g.stopSequences, 4, (s) => (typeof s === 'string' && s.length > 0 ? s.slice(0, 40) : null)),
      thinking: {
        enabled: bool(gt.enabled, d.generation.thinking.enabled),
        effort: oneOf(gt.effort, ['minimal', 'low', 'medium', 'high'] as const, d.generation.thinking.effort),
        budgetTokens: nullableInt(gt.budgetTokens, 1024, 128000),
      },
      fallback: {
        enabled: bool(gf.enabled, d.generation.fallback.enabled),
        models: unique(list(gf.models, 6, ref)),
        maxAttempts: int(gf.maxAttempts, 1, 6, d.generation.fallback.maxAttempts),
        triggers: unique(list(gf.triggers, 4, (s) => (['rate_limit', 'server_error', 'timeout', 'context_length'].includes(s as string) ? (s as FallbackTrigger) : null))),
      },
    },
    context: {
      windowTokens: int(c.windowTokens, 1024, 10_000_000, d.context.windowTokens),
      keepRecentMessages: int(c.keepRecentMessages, 2, 40, d.context.keepRecentMessages),
      autoCompact: {
        enabled: bool(ca.enabled, d.context.autoCompact.enabled),
        thresholdPercent: int(ca.thresholdPercent, 50, 95, d.context.autoCompact.thresholdPercent),
        model: ref(ca.model),
        prompt: str(ca.prompt, 6000, d.context.autoCompact.prompt),
      },
    },
    titles: {
      enabled: bool(t.enabled, d.titles.enabled),
      model: ref(t.model),
      maxWords: int(t.maxWords, 2, 12, d.titles.maxWords),
      prompt: str(t.prompt, 2000, d.titles.prompt),
    },
    multimodal: {
      transcription: {
        enabled: bool(mt.enabled, d.multimodal.transcription.enabled),
        model: ref(mt.model),
        prompt: str(mt.prompt, 2000, d.multimodal.transcription.prompt),
        maxImageMb: int(mt.maxImageMb, 1, 50, d.multimodal.transcription.maxImageMb),
      },
      imageGeneration: {
        enabled: bool(mi.enabled, d.multimodal.imageGeneration.enabled),
        model: ref(mi.model),
        size: oneOf(mi.size, ['auto', '1024x1024', '1536x1024', '1024x1536'] as const, 'auto'),
        quality: oneOf(mi.quality, ['auto', 'low', 'medium', 'high'] as const, 'auto'),
        count: int(mi.count, 1, 4, 1),
      },
    },
    tools: {
      mcp: { servers: list(rec(tl.mcp).servers, 30, normalizeMcp) },
      conversationSearch: {
        enabled: bool(cs.enabled, true),
        scope: oneOf(cs.scope, ['all', 'project', 'current'] as const, 'all'),
        maxResults: int(cs.maxResults, 1, 20, 5),
      },
      sandbox: {
        mode: oneOf(sb.mode, ['off', 'ask', 'allowlist'] as const, 'off'),
        allowlist: unique(list(sb.allowlist, 60, (s) => (typeof s === 'string' && /^[\w./+-]{1,40}$/.test(s) ? s : null))),
        machineAccess: oneOf(sb.machineAccess, ['none', 'read', 'readwrite'] as const, 'none'),
        network: bool(sb.network, false),
        timeoutSec: int(sb.timeoutSec, 1, 600, 30),
        memoryMb: int(sb.memoryMb, 64, 16384, 512),
        workdir: str(sb.workdir, 200, '/workspace'),
        endpoint: str(sb.endpoint, 300, ''),
      },
      webSearch: {
        enabled: bool(ws.enabled, true),
        provider: oneOf(ws.provider, ['tavily', 'brave', 'serper', 'exa', 'searxng'] as const, 'tavily'),
        maxResults: int(ws.maxResults, 1, 10, 5),
        depth: oneOf(ws.depth, ['basic', 'advanced'] as const, 'basic'),
        baseUrl: str(ws.baseUrl, 300, ''),
      },
      automation: {
        enabled: bool(au.enabled, false),
        precision: oneOf(au.precision, ['second', 'minute', 'five_minutes', 'hour'] as const, 'minute'),
        maxConcurrent: int(au.maxConcurrent, 1, 10, 2),
        loopMaxIterations: int(au.loopMaxIterations, 1, 100, 10),
        loopDelaySec: int(au.loopDelaySec, 0, 3600, 5),
        missedRuns: oneOf(au.missedRuns, ['skip', 'run_once', 'catch_up'] as const, 'skip'),
        tasks: list(au.tasks, 50, normalizeTask),
      },
    },
    memory: {
      enabled: bool(me.enabled, true),
      autoAdd: bool(me.autoAdd, true),
      dedupeThreshold: num(me.dedupeThreshold, 0.5, 1, 0.8),
    },
    skills: { enabled: bool(rec(r.skills).enabled, true) },
  }
}

/** A copy that is safe to put in a backup file: key metadata is removed because the secrets are not exported. */
export function withoutKeys(settings: AppSettings): AppSettings {
  const providers: Record<string, ProviderConfig> = {}
  for (const [id, config] of Object.entries(settings.providers)) providers[id] = { ...config, keys: [] }
  return { ...settings, providers }
}
