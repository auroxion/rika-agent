import Fuse from 'fuse.js'
import { CORPUS, type Doc } from './corpus'
import { domainOf } from './util'

const STOPWORDS = new Set([
  'the', 'and', 'for', 'with', 'that', 'this', 'from', 'what', 'which', 'when', 'where', 'how', 'why', 'who',
  'are', 'was', 'were', 'can', 'could', 'should', 'would', 'about', 'into', 'your', 'you', 'our', 'their',
  'does', 'did', 'have', 'has', 'had', 'between', 'than', 'then', 'them', 'there', 'here', 'some', 'any',
  'use', 'using', 'make', 'need', 'want', 'please', 'give', 'show', 'tell', 'explain', 'compare', 'best',
  'difference', 'versus', 'vs', 'write', 'build', 'create', 'help', 'like', 'more', 'most', 'also', 'just',
  'web', 'app', 'apps', 'work', 'works', 'out', 'single', 'new', 'good', 'way', 'does', 'get', 'set', 'run',
])

const fuse = new Fuse(CORPUS, {
  includeScore: true,
  threshold: 0.32,
  ignoreLocation: true,
  minMatchCharLength: 3,
  keys: [
    { name: 'title', weight: 0.35 },
    { name: 'tags', weight: 0.35 },
    { name: 'content', weight: 0.2 },
    { name: 'points', weight: 0.1 },
  ],
})

export function keywords(query: string, limit = 8): string[] {
  const seen = new Set<string>()
  for (const raw of query.toLowerCase().split(/[^a-z0-9+#.]+/)) {
    const word = raw.replace(/^[.]+|[.]+$/g, '')
    if (word.length < 3 || STOPWORDS.has(word) || seen.has(word)) continue
    seen.add(word)
    if (seen.size >= limit) break
  }
  return [...seen]
}

export interface RankedDoc {
  doc: Doc
  score: number
}

const wordsOf = (text: string): Set<string> => new Set(text.toLowerCase().split(/[^a-z0-9+#.]+/).filter(Boolean))

const INDEX = CORPUS.map((doc) => ({
  doc,
  headline: wordsOf(`${doc.title} ${doc.tags.join(' ')}`),
  body: `${doc.content} ${doc.points.join(' ')}`.toLowerCase(),
}))

/**
 * Scores each reference note per keyword: an exact title or tag hit counts fully,
 * a mention in the body counts partly, and a fuzzy match covers typos.
 */
export function rankDocs(query: string, limit = 4): RankedDoc[] {
  const words = keywords(query)
  if (words.length === 0) return []
  const scores = new Map<string, number>()
  for (const word of words) {
    const fuzzy = new Map(fuse.search(word).map((hit) => [hit.item.id, 1 - (hit.score ?? 1)]))
    const exact = INDEX.filter((e) => e.headline.has(word)).length
    const weight = exact === 1 ? 1.25 : 1
    for (const entry of INDEX) {
      let value = 0
      if (entry.headline.has(word)) value = weight
      else if (entry.body.includes(word)) value = 0.4
      else value = 0.25 * (fuzzy.get(entry.doc.id) ?? 0)
      if (value > 0) scores.set(entry.doc.id, (scores.get(entry.doc.id) ?? 0) + value)
    }
  }
  const byId = new Map(CORPUS.map((d) => [d.id, d]))
  return [...scores.entries()]
    .map(([id, total]) => ({ doc: byId.get(id) as Doc, score: total / words.length }))
    .filter((r) => r.score >= 0.25)
    .sort((a, b) => b.score - a.score)
    .slice(0, limit)
}

export interface TavilyResult {
  url: string
  title: string
  content: string
  score: number
  raw_content: null
}

export interface TavilyResponse {
  query: string
  follow_up_questions: null
  answer: null
  images: []
  results: TavilyResult[]
  response_time: number
}

/** Mirrors the shape of a Tavily search response. */
export function tavilySearch(query: string, maxResults = 3): TavilyResponse {
  const started = performance.now()
  const ranked = rankDocs(query, maxResults)
  const top = ranked[0]?.score ?? 1
  return {
    query,
    follow_up_questions: null,
    answer: null,
    images: [],
    results: ranked.map(({ doc, score }) => ({
      url: doc.url,
      title: doc.title,
      content: doc.content,
      score: Number(Math.min(0.99, score / top * 0.93).toFixed(2)),
      raw_content: null,
    })),
    response_time: Number(((performance.now() - started) / 1000 + 0.4).toFixed(2)),
  }
}

export function docForUrl(url: string): Doc | undefined {
  return CORPUS.find((d) => d.url === url)
}

export function citationFromDoc(doc: Doc, id: number) {
  return { id, title: doc.title, url: doc.url, domain: domainOf(doc.url), snippet: doc.content }
}
