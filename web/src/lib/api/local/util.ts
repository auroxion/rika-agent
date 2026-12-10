let lastStamp = 0

/** Monotonic millisecond clock so messages created in the same tick keep their order. */
export function now(): number {
  const t = Date.now()
  lastStamp = t > lastStamp ? t : lastStamp + 1
  return lastStamp
}

export function uid(prefix = ''): string {
  const raw =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID()
      : Array.from({ length: 4 }, () => Math.random().toString(16).slice(2, 10)).join('')
  return prefix ? `${prefix}_${raw}` : raw
}

export class AbortError extends Error {
  constructor() {
    super('Aborted')
    this.name = 'AbortError'
  }
}

export function sleep(ms: number, signal?: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) return reject(new AbortError())
    const timer = setTimeout(() => {
      signal?.removeEventListener('abort', onAbort)
      resolve()
    }, ms)
    const onAbort = () => {
      clearTimeout(timer)
      reject(new AbortError())
    }
    signal?.addEventListener('abort', onAbort, { once: true })
  })
}

export function latency(signal?: AbortSignal): Promise<void> {
  return sleep(120 + Math.random() * 180, signal)
}

export function jitter(min: number, max: number): number {
  return min + Math.random() * (max - min)
}

export function estimateTokens(text: string): number {
  return Math.max(1, Math.ceil(text.length / 4))
}

export function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

export function truncate(text: string, max: number): string {
  const clean = text.replace(/\s+/g, ' ').trim()
  return clean.length <= max ? clean : `${clean.slice(0, max - 1).trimEnd()}…`
}

export function titleFromPrompt(prompt: string): string {
  const words = prompt
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/[`*_#>\[\]()]/g, '')
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 8)
  const title = words.join(' ').replace(/[.,;:!?]+$/, '')
  if (!title) return 'New chat'
  return title.charAt(0).toUpperCase() + title.slice(1)
}

/** Async queue that turns push-style callbacks into an AsyncIterable. */
export class Channel<T> implements AsyncIterable<T> {
  private queue: T[] = []
  private waiting: Array<(r: IteratorResult<T>) => void> = []
  private closed = false

  push(value: T): void {
    if (this.closed) return
    const waiter = this.waiting.shift()
    if (waiter) waiter({ value, done: false })
    else this.queue.push(value)
  }

  close(): void {
    this.closed = true
    for (const waiter of this.waiting.splice(0)) waiter({ value: undefined, done: true })
  }

  [Symbol.asyncIterator](): AsyncIterator<T> {
    return {
      next: () => {
        const value = this.queue.shift()
        if (value !== undefined) return Promise.resolve({ value, done: false })
        if (this.closed) return Promise.resolve({ value: undefined, done: true })
        return new Promise((resolve) => this.waiting.push(resolve))
      },
    }
  }
}
