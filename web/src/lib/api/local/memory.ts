import { truncate } from './util'

const MEMORY_CAP = 20_000

function plain(text: string): string {
  return text
    .replace(/```[\s\S]*?```/g, ' ')
    .replace(/^#+.*$/gm, ' ')
    .replace(/\[(\d+)\]\([^)]*\)/g, '')
    .replace(/\[([^\]]+)\]\([^)]*\)/g, '$1')
    .replace(/[*_`|>#-]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

function tokens(text: string): Set<string> {
  return new Set(text.toLowerCase().split(/[^a-z0-9]+/).filter((t) => t.length > 2))
}

function jaccard(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 || b.size === 0) return 0
  let shared = 0
  for (const t of a) if (b.has(t)) shared++
  return shared / (a.size + b.size - shared)
}

export function buildMemoryLine(answer: string, chatTitle: string, date = new Date()): string | null {
  const sentence = plain(answer)
    .split(/(?<=[.!?])\s+/)
    .find((s) => s.length >= 24)
  if (!sentence) return null
  const day = date.toISOString().slice(0, 10)
  return `- ${day} | ${truncate(chatTitle, 48)} | ${truncate(sentence, 160)}`
}

function body(line: string): string {
  return line.split('|').slice(2).join('|')
}

export function isDuplicateMemory(memory: string, line: string, threshold = 0.8): boolean {
  const incoming = tokens(body(line))
  return memory
    .split('\n')
    .filter((l) => l.startsWith('- '))
    .some((existing) => jaccard(tokens(body(existing)), incoming) >= threshold)
}

export function appendMemory(memory: string, line: string): string {
  let lines = memory.split('\n').filter((l) => l.trim().length > 0)
  lines.push(line)
  while (lines.join('\n').length > MEMORY_CAP && lines.length > 1) lines = lines.slice(1)
  return `${lines.join('\n')}\n`
}
