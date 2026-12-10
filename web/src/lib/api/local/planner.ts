import type { Attachment, ToolName } from '../types'
import { LIMITS } from '../../../config'
import { keywords, rankDocs } from './search'
import { truncate } from './util'

export interface PlannedTask {
  sentence: string
  tool: ToolName
  args: Record<string, unknown>
}

export interface PlanInput {
  prompt: string
  attachments: Attachment[]
  hasMemory: boolean
  webSearch?: boolean
}

const ARITHMETIC = /(\(?\s*\d+(?:\.\d+)?\s*(?:[+*/%^]|\s-\s)\s*[\d(][\d\s.+\-*/%^()]*)/
const WANTS_STATS = /\b(count|how many|words?|characters?|length|lines?|stats|statistics|reading time)\b/i
const WANTS_TERMS = /\b(frequent|frequency|common terms|top terms|keywords?|vocabulary)\b/i
const SPLIT_SIDES = /\s+(?:vs\.?|versus|or|against)\s+/i
const MEMORY_HINT = /\b(project|memory|earlier|previous|before|decided|decision|notes?)\b/i

function topic(prompt: string): string {
  const words = keywords(prompt, 5)
  return words.length ? words.join(' ') : truncate(prompt, 48)
}

const COMPARE_LEAD = /^(compare|what is the difference between|what's the difference between|difference between)\s+/i

function searchQueries(prompt: string): string[] {
  const comparing = COMPARE_LEAD.test(prompt.trim())
  const subject = comparing ? (prompt.trim().split(/[,;.?!]/)[0] ?? prompt) : prompt
  const cleaned = subject.replace(COMPARE_LEAD, '')
  const splitter = comparing ? /\s+(?:and|vs\.?|versus|or|against)\s+/i : SPLIT_SIDES
  const sides = cleaned.split(splitter).map((s) => s.replace(/[?.!]+$/, '').trim()).filter((s) => s.length > 1)
  if (sides.length === 2 && sides.every((s) => s.split(/\s+/).length <= 6)) return sides
  return [truncate(prompt, 120)]
}

/** Rule-based planner: maps keywords in the request onto 2 to 5 subtasks. */
export function planTask({ prompt, attachments, hasMemory, webSearch = true }: PlanInput): PlannedTask[] {
  const tasks: PlannedTask[] = []
  const first = attachments[0]

  for (const file of attachments.slice(0, 2)) {
    tasks.push({
      sentence: `Read ${file.name} so the answer reflects what the file contains.`,
      tool: 'fs.read',
      args: { path: file.name },
    })
  }

  if (hasMemory && MEMORY_HINT.test(prompt)) {
    tasks.push({
      sentence: 'Check project memory for earlier decisions on this topic.',
      tool: 'fs.read',
      args: { path: 'PROJECT_MEMORY.md' },
    })
  }

  const arithmetic = prompt.match(ARITHMETIC)
  if (arithmetic?.[1]) {
    const expression = arithmetic[1].trim().replace(/[?.!,]+$/, '')
    tasks.push({
      sentence: `Evaluate ${truncate(expression, 40)} with the arithmetic tool instead of estimating it.`,
      tool: 'code.exec',
      args: { op: 'arith', expression },
    })
  }
  if (first && WANTS_TERMS.test(prompt)) {
    tasks.push({
      sentence: `Count the most frequent terms in ${first.name}.`,
      tool: 'code.exec',
      args: { op: 'keyword.frequency', source: first.name },
    })
  } else if (WANTS_STATS.test(prompt) && (first || prompt.length > 80)) {
    tasks.push({
      sentence: `Measure words, lines and reading time for ${first ? first.name : 'the request text'}.`,
      tool: 'code.exec',
      args: { op: 'text.stats', source: first ? first.name : 'request' },
    })
  }

  const wantsSearch = webSearch && tasks.every((t) => t.tool !== 'fs.read') || rankDocs(prompt, 1).length > 0
  if (wantsSearch && !(first && /\b(review|audit|lint)\b/i.test(prompt) && rankDocs(prompt, 1).length === 0)) {
    const queries = searchQueries(prompt)
    for (const query of queries) {
      tasks.push({
        sentence: queries.length > 1 ? `Look up ${truncate(query, 40)} in the reference index.` : `Look up ${topic(prompt)} in the reference index.`,
        tool: 'tavily.search',
        args: { query, max_results: 3 },
      })
    }
  }

  if (tasks.length < 2) {
    tasks.push({
      sentence: 'Measure the size and vocabulary of the request to scope the answer.',
      tool: 'code.exec',
      args: { op: 'text.stats', source: 'request' },
    })
  }
  return tasks.slice(0, LIMITS.subAgentsMax)
}
