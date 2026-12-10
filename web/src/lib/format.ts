import type { Chat } from './api/types'

const DAY = 24 * 3600 * 1000

export function formatDuration(ms: number): string {
  if (ms < 1000) return `${Math.max(1, Math.round(ms))} ms`
  const s = ms / 1000
  if (s < 60) return `${s.toFixed(1)} s`
  const m = Math.floor(s / 60)
  return `${m} min ${Math.round(s - m * 60)} s`
}

export function formatBytes(n: number): string {
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / 1024 / 1024).toFixed(1)} MB`
}

export function formatTime(ts: number): string {
  return new Intl.DateTimeFormat(undefined, { hour: '2-digit', minute: '2-digit' }).format(ts)
}

export function formatDate(ts: number): string {
  return new Intl.DateTimeFormat(undefined, { year: 'numeric', month: 'short', day: 'numeric' }).format(ts)
}

export function formatRelative(ts: number, from = Date.now()): string {
  const diff = from - ts
  if (diff < 45_000) return 'just now'
  const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: 'auto' })
  if (diff < 3600_000) return rtf.format(-Math.round(diff / 60_000), 'minute')
  if (diff < DAY) return rtf.format(-Math.round(diff / 3600_000), 'hour')
  if (diff < 30 * DAY) return rtf.format(-Math.round(diff / DAY), 'day')
  return formatDate(ts)
}

export interface ChatGroup {
  label: string
  chats: Chat[]
}

export function groupChatsByDate(chats: Chat[], from = Date.now()): ChatGroup[] {
  const startOfToday = new Date(from)
  startOfToday.setHours(0, 0, 0, 0)
  const today = startOfToday.getTime()
  const buckets: ChatGroup[] = [
    { label: 'Today', chats: [] },
    { label: 'Yesterday', chats: [] },
    { label: 'Previous 7 days', chats: [] },
    { label: 'Previous 30 days', chats: [] },
    { label: 'Older', chats: [] },
  ]
  for (const chat of chats) {
    const t = chat.updatedAt
    const bucket = t >= today ? 0 : t >= today - DAY ? 1 : t >= today - 7 * DAY ? 2 : t >= today - 30 * DAY ? 3 : 4
    ;(buckets[bucket] as ChatGroup).chats.push(chat)
  }
  return buckets.filter((b) => b.chats.length > 0)
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${n.toLocaleString('en-US')} ${n === 1 ? one : many}`
}
