/// Subagent worker: executes one tool call and reports progress to the page.
import type { Citation, ToolCall } from '../types'
import { evaluateArithmetic } from './arith'
import { docForUrl, keywords, tavilySearch } from './search'
import type { WorkerFile, WorkerJob, WorkerMessage } from './workerTypes'
import { domainOf, estimateTokens, jitter, sleep, truncate } from './util'

interface WorkerScope {
  postMessage(message: WorkerMessage): void
  onmessage: ((event: MessageEvent<WorkerJob>) => void) | null
}

const scope = self as unknown as WorkerScope
const post = (message: WorkerMessage) => scope.postMessage(message)

function thinking(job: WorkerJob): string {
  switch (job.tool) {
    case 'tavily.search':
      return `Searching the reference index for "${String(job.args.query)}". I will keep the top results and quote only what they state.`
    case 'fs.read':
      return `Reading ${String(job.args.path)} directly so the answer reflects its contents instead of my assumptions.`
    case 'code.exec':
      return job.args.op === 'arith'
        ? 'This needs an exact number, so I will run the arithmetic tool instead of estimating.'
        : 'Computing the figures with code so they are counted rather than guessed.'
  }
}

function display(job: WorkerJob): string {
  switch (job.tool) {
    case 'tavily.search':
      return `tavily.search(${JSON.stringify(String(job.args.query))}, { max_results: ${Number(job.args.max_results ?? 3)} })`
    case 'fs.read':
      return `fs.read(${JSON.stringify(String(job.args.path))})`
    case 'code.exec':
      return `code.exec(${JSON.stringify(job.args)})`
  }
}

function findSource(job: WorkerJob, name: string): { label: string; text: string } {
  if (name === 'request') return { label: 'request', text: job.prompt }
  const file = job.files.find((f) => f.name === name)
  if (!file) throw new Error(`ENOENT: no such file "${name}"`)
  return { label: file.name, text: file.text }
}

function statsOf(text: string) {
  const words = text.split(/\s+/).filter(Boolean)
  const lines = text.length === 0 ? 0 : text.split('\n').length
  const sentences = (text.match(/[.!?]+(\s|$)/g) ?? []).length
  const avg = words.length ? words.reduce((n, w) => n + w.length, 0) / words.length : 0
  return {
    characters: text.length,
    words: words.length,
    lines,
    sentences,
    avg_word_length: Number(avg.toFixed(2)),
    reading_time_minutes: Number((words.length / 238).toFixed(1)),
  }
}

function topTerms(text: string, limit = 8): Array<[string, number]> {
  const counts = new Map<string, number>()
  for (const word of keywords(text, Number.MAX_SAFE_INTEGER)) counts.set(word, 0)
  for (const raw of text.toLowerCase().split(/[^a-z0-9+#.]+/)) {
    if (counts.has(raw)) counts.set(raw, (counts.get(raw) ?? 0) + 1)
  }
  return [...counts.entries()].filter(([, n]) => n > 0).sort((a, b) => b[1] - a[1]).slice(0, limit)
}

interface Outcome {
  output: unknown
  summary: string
  observation: string
  citations: Citation[]
}

function execute(job: WorkerJob): Outcome {
  if (job.tool === 'tavily.search') {
    const response = tavilySearch(String(job.args.query), Number(job.args.max_results ?? 3))
    const citations = response.results.map((r, i) => ({
      id: i + 1,
      title: r.title,
      url: r.url,
      domain: domainOf(r.url),
      snippet: truncate(docForUrl(r.url)?.content ?? r.content, 220),
    }))
    const titles = response.results.map((r) => r.title)
    return {
      output: response,
      summary: titles.length ? `${titles.length} sources: ${titles.join(', ')}` : 'No matching sources',
      observation: titles.length
        ? `Got ${titles.length} results in ${response.response_time}s. Best match: ${titles[0]} (score ${response.results[0]?.score}).`
        : 'The index returned no results for this query.',
      citations,
    }
  }

  if (job.tool === 'fs.read') {
    const path = String(job.args.path)
    const file: WorkerFile | undefined = job.files.find((f) => f.name === path)
    if (!file) throw new Error(`ENOENT: no such file "${path}"`)
    const lines = file.text.split('\n')
    const words = file.text.split(/\s+/).filter(Boolean).length
    const bytes = new TextEncoder().encode(file.text).length
    const headings = lines.filter((l) => /^#{1,3}\s/.test(l)).slice(0, 4).map((l) => l.replace(/^#+\s*/, ''))
    const summary =
      `**${file.name}**: ${lines.length.toLocaleString('en-US')} lines, ${words.toLocaleString('en-US')} words` +
      (headings.length ? `, sections: ${headings.join(', ')}` : '')
    return {
      output: { path: file.name, bytes, lines: lines.length, preview: file.text.slice(0, 600) },
      summary,
      observation: `Read ${bytes.toLocaleString('en-US')} bytes from ${file.name}.`,
      citations: [],
    }
  }

  const op = String(job.args.op)
  if (op === 'arith') {
    const expression = String(job.args.expression)
    const value = evaluateArithmetic(expression)
    const shown = Number.isInteger(value) ? value.toLocaleString('en-US') : String(Number(value.toFixed(10)))
    return {
      output: { expression, value },
      summary: `Evaluate: ${expression} = ${shown}`,
      observation: `${expression} = ${shown}`,
      citations: [],
    }
  }
  if (op === 'text.stats') {
    const { label, text } = findSource(job, String(job.args.source))
    const stats = statsOf(text)
    return {
      output: stats,
      summary: [
        `Words (${label}): ${stats.words.toLocaleString('en-US')}`,
        `Lines (${label}): ${stats.lines.toLocaleString('en-US')}`,
        `Reading time (${label}): ${stats.reading_time_minutes} min`,
      ].join('\n'),
      observation: `Counted ${stats.words} words across ${stats.lines} lines.`,
      citations: [],
    }
  }
  if (op === 'keyword.frequency') {
    const { label, text } = findSource(job, String(job.args.source))
    const terms = topTerms(text)
    return {
      output: { terms: terms.map(([term, count]) => ({ term, count })) },
      summary: `Top terms (${label}): ${terms.map(([t, n]) => `${t} (${n})`).join(', ') || 'none'}`,
      observation: `Ranked ${terms.length} terms by frequency.`,
      citations: [],
    }
  }
  throw new Error(`Unknown operation "${op}"`)
}

async function run(job: WorkerJob): Promise<void> {
  const total = jitter(800, 1500)
  const started = performance.now()
  post({ type: 'log', kind: 'thinking', text: thinking(job) })
  await sleep(jitter(160, 320))

  const call: ToolCall = {
    id: `${job.agentId}-call`,
    name: job.tool,
    args: job.args,
    display: display(job),
    status: 'running',
    startedAt: Date.now(),
  }
  post({ type: 'tool', call })
  post({ type: 'log', kind: 'tool_call', text: `$ ${call.display}`, callId: call.id })
  await sleep(Math.max(120, total - (performance.now() - started)))

  try {
    if (job.failure) throw new Error('ETIMEDOUT: no response from the tool within 8000 ms (simulated failure)')
    const outcome = execute(job)
    post({ type: 'tool', call: { ...call, status: 'done', output: outcome.output, durationMs: Math.round(performance.now() - started) } })
    post({ type: 'log', kind: 'observation', text: outcome.observation, callId: call.id })
    post({
      type: 'result',
      result: outcome.summary,
      tokens: estimateTokens(thinking(job) + display(job) + JSON.stringify(outcome.output)),
      citations: outcome.citations,
    })
  } catch (error) {
    const message = error instanceof Error ? error.message : String(error)
    post({ type: 'tool', call: { ...call, status: 'error', error: message, durationMs: Math.round(performance.now() - started) } })
    post({ type: 'error', message })
  }
}

scope.onmessage = (event) => {
  if (event.data.type === 'run') void run(event.data)
}
