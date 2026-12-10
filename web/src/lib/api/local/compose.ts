import type { Attachment, Citation, SkillFormat } from '../types'
import type { Doc } from './corpus'
import { CORPUS } from './corpus'
import { reviewAttachments } from './review'
import { rankDocs, citationFromDoc } from './search'
import { truncate } from './util'

export interface ComposeInput {
  prompt: string
  attachments: Attachment[]
  format: SkillFormat
}

export interface Composed {
  markdown: string
  citations: Citation[]
}

const CODE_INTENT = /\b(code|snippet|example|implement|implementation|function|script|hook|sample|syntax|how (do|to|can))\b/i
const COMPARE_INTENT = /\b(vs\.?|versus|compare|comparison|difference|differences|differ|better than|instead of)\b/i

export function wantsCode(prompt: string): boolean {
  return CODE_INTENT.test(prompt)
}

export function wantsComparison(prompt: string): boolean {
  return COMPARE_INTENT.test(prompt)
}

function marker(citation: Citation | undefined): string {
  return citation ? ` [${citation.id}](${citation.url})` : ''
}

function smallTalk(prompt: string): string | null {
  const text = prompt.trim().toLowerCase()
  const words = text.split(/\s+/).length
  if (words <= 6 && /^(hi|hello|hey|yo|hola|good (morning|afternoon|evening))\b/.test(text)) {
    return 'Hello. Ask a question and I will answer in one pass, or switch the composer to Agent mode for work that needs several lookups.'
  }
  if (words <= 8 && /\b(thanks|thank you|cheers)\b/.test(text)) {
    return 'You are welcome. Send the next question whenever you are ready.'
  }
  if (/\b(who are you|what are you|what can you do|what do you do)\b/.test(text) || text === 'help') {
    const topics = CORPUS.length
    return [
      'This build runs on the **local backend**, so replies come from the app itself instead of a hosted model.',
      `It answers from ${topics} bundled reference notes covering the web platform, React and TypeScript, Python, Go and Rust, Telegram bots, security, Linux and deployment, and every answer links to the page it summarises.`,
      '- **Fast** answers in one streamed pass.\n- **Agent** splits the request into subtasks, runs them in parallel, and merges the results.\n- Attach text or code files and the agent can read them or run static checks.',
    ].join('\n\n')
  }
  return null
}

function noMatch(prompt: string): string {
  const sample = truncate(prompt, 80)
  return [
    `I could not match "${sample}" to the reference notes in the local backend.`,
    'Those notes cover CSS and browser APIs, React, TypeScript, Python, Go, Rust, Telegram bots, web security, Linux services, Docker, Kubernetes, PostgreSQL and SQLite.',
    'Rephrase the question around one of those topics, attach a file for me to read, or connect an HTTP backend to get open-ended replies from a model.',
  ].join('\n\n')
}

export function summarizeAttachment(file: Attachment): string {
  const lines = file.text.split('\n')
  const words = file.text.split(/\s+/).filter(Boolean).length
  const ext = file.name.split('.').pop()?.toLowerCase() ?? ''
  const parts: string[] = [`**${file.name}**: ${lines.length.toLocaleString('en-US')} lines, ${words.toLocaleString('en-US')} words, ${file.size.toLocaleString('en-US')} bytes.`]

  if (ext === 'json') {
    try {
      const data: unknown = JSON.parse(file.text)
      if (Array.isArray(data)) parts.push(`Top level is an array of ${data.length} items.`)
      else if (data && typeof data === 'object') parts.push(`Top-level keys: ${Object.keys(data).slice(0, 12).map((k) => `\`${k}\``).join(', ')}.`)
    } catch {
      parts.push('The file is not valid JSON.')
    }
  } else if (ext === 'csv') {
    const header = lines[0]?.split(',').map((c) => c.trim().replace(/^"|"$/g, '')) ?? []
    parts.push(`Columns (${header.length}): ${header.slice(0, 12).map((c) => `\`${c}\``).join(', ')}. ${Math.max(0, lines.filter(Boolean).length - 1)} data rows.`)
  } else if (ext === 'md' || ext === 'txt') {
    const headings = lines.filter((l) => /^#{1,3}\s/.test(l)).slice(0, 6)
    if (headings.length) parts.push(`Headings:\n${headings.map((h) => `- ${h.replace(/^#+\s*/, '')}`).join('\n')}`)
  }
  const excerpt = lines.slice(0, 6).join('\n').slice(0, 400)
  if (excerpt.trim()) parts.push(`\`\`\`${ext}\n${excerpt}\n\`\`\``)
  return parts.join('\n\n')
}

interface RenderOptions {
  prompt: string
  format: SkillFormat
  docs: Doc[]
  startId?: number
}

/** Shared renderer: turns ranked reference docs into a markdown answer. */
export function renderDocs({ prompt, format, docs, startId = 1 }: RenderOptions): Composed {
  const citations = docs.map((doc, i) => citationFromDoc(doc, startId + i))
  const [first, second] = docs
  if (!first) return { markdown: noMatch(prompt), citations: [] }
  const c0 = citations[0]
  const lines: string[] = []

  if (format === 'bullets') {
    const picks: string[] = []
    docs.forEach((doc, i) => doc.points.slice(0, i === 0 ? 3 : 1).forEach((p) => picks.push(`- ${p}${marker(citations[i])}`)))
    lines.push(`${first.content.split('. ')[0]}.${marker(c0)}`, '', ...picks.slice(0, 5))
    return { markdown: lines.join('\n'), citations }
  }

  if (format === 'steps') {
    lines.push(`${first.content.split('. ')[0]}.${marker(c0)}`, '', ...first.points.map((p, i) => `${i + 1}. ${p}`))
    if (first.snippet) {
      lines.push(`${first.points.length + 1}. Apply the example below and adapt the names to your code.`, '', `\`\`\`${first.snippet.lang}`, first.snippet.code, '```')
    }
    return { markdown: lines.join('\n'), citations }
  }

  const asTable = format === 'table' || (wantsComparison(prompt) && second)
  lines.push(`${first.content}${marker(c0)}`)

  if (asTable) {
    const a = first
    const b = second
    if (b) {
      lines.push('', `| | ${a.title} | ${b.title} |`, '| --- | --- | --- |')
      const rows = Math.max(a.points.length, b.points.length)
      for (let i = 0; i < rows; i++) lines.push(`| ${i + 1} | ${a.points[i] ?? ''} | ${b.points[i] ?? ''} |`)
    } else {
      lines.push('', '| # | Note |', '| ---: | --- |', ...a.points.map((p, i) => `| ${i + 1} | ${p} |`))
    }
  } else {
    lines.push('', '## Key points', '', ...first.points.map((p) => `- ${p}`))
    if (second) lines.push(...second.points.slice(0, 2).map((p) => `- ${p}${marker(citations[1])}`))
  }

  const withSnippet = docs.slice(0, 2).find((d) => d.snippet)
  if (withSnippet?.snippet && wantsCode(prompt)) {
    lines.push('', `## ${withSnippet.snippet.caption}`, '', `\`\`\`${withSnippet.snippet.lang}`, withSnippet.snippet.code, '```')
  }
  return { markdown: lines.join('\n'), citations }
}

export function composeFast(input: ComposeInput): Composed {
  const talk = smallTalk(input.prompt)
  if (talk) return { markdown: talk, citations: [] }

  if (input.attachments.length > 0) {
    if (input.format === 'review' || /\b(review|audit|lint|check|scan|security)\b/i.test(input.prompt)) {
      return { markdown: reviewAttachments(input.attachments).markdown, citations: [] }
    }
    const summaries = input.attachments.map(summarizeAttachment).join('\n\n')
    const docs = rankDocs(input.prompt, 2).map((r) => r.doc)
    if (docs.length === 0) return { markdown: summaries, citations: [] }
    const extra = renderDocs({ prompt: input.prompt, format: input.format, docs })
    return { markdown: `${summaries}\n\n---\n\n${extra.markdown}`, citations: extra.citations }
  }

  if (input.format === 'review') {
    return {
      markdown: 'Attach the source files you want checked. The review skill runs static checks on attachments and reports findings with file and line numbers.',
      citations: [],
    }
  }

  return renderDocs({ prompt: input.prompt, format: input.format, docs: rankDocs(input.prompt, 3).map((r) => r.doc) })
}

export interface AgentResultInput {
  prompt: string
  format: SkillFormat
  searchDocs: Doc[]
  fileResults: Array<{ name: string; summary: string }>
  computed: Array<{ label: string; value: string }>
  failures: Array<{ task: string; message: string }>
  attachments: Attachment[]
}

export function composeAgentAnswer(input: AgentResultInput): Composed {
  const { prompt, format, searchDocs, fileResults, computed, failures, attachments } = input
  const sections: string[] = []
  let citations: Citation[] = []

  if (format === 'review' && attachments.length > 0) {
    sections.push(reviewAttachments(attachments).markdown)
  } else if (searchDocs.length > 0) {
    const rendered = renderDocs({ prompt, format, docs: searchDocs })
    sections.push(rendered.markdown)
    citations = rendered.citations
  }

  if (fileResults.length > 0) {
    sections.push(`## From your files\n\n${fileResults.map((f) => `- ${f.summary}`).join('\n')}`)
  }
  if (computed.length > 0) {
    sections.push(`## Computed\n\n| Check | Result |\n| --- | --- |\n${computed.map((c) => `| ${c.label} | ${c.value} |`).join('\n')}`)
  }
  if (failures.length > 0) {
    sections.push(
      failures.map((f) => `> **Incomplete:** the subagent for "${truncate(f.task, 70)}" failed with ${f.message}. Retry it from the working steps to include its findings.`).join('\n'),
    )
  }
  if (sections.length === 0) sections.push(noMatch(prompt))
  return { markdown: sections.join('\n\n'), citations }
}
