import { useEffect, useMemo, useState } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { Icon } from '../common/Icon'

/**
 * Every source this chat's web research has recorded.
 *
 * Citations reach the thread as they are found, but a stored message does not
 * carry them back, so after a reload the sources behind an answer were gone from
 * the app even though the bridge kept them. This reads them back.
 */
interface RecordedSource {
  id: string
  source: string
  title: string
  url: string
  created_at: string
}

function domainOf(url: string): string {
  try {
    return new URL(url).hostname.replace(/^www\./, '')
  } catch {
    return url
  }
}

export function ChatSources({ chatId }: { chatId: string }) {
  const config = useMemo(() => bridgeConfig(), [])
  const [sources, setSources] = useState<RecordedSource[] | null>(null)

  useEffect(() => {
    if (!config) return
    let live = true
    bridgeFetch<{ citations: RecordedSource[] }>(config, `/api/conversations/${encodeURIComponent(chatId)}/citations`)
      .then((body) => {
        if (live) setSources(body.citations ?? [])
      })
      .catch(() => {
        // A chat that never researched anything answers with an empty list; a
        // failure here is not worth a panel, so the section stays away.
        if (live) setSources([])
      })
    return () => {
      live = false
    }
  }, [config, chatId])

  if (!sources || sources.length === 0) return null

  return (
    <>
      <h3 className="inspector-sub">Sources</h3>
      <ul className="policy-list">
        {sources.map((item) => (
          <li key={item.id} className="policy-row">
            <a href={item.url} target="_blank" rel="noopener noreferrer" className="citation-link">
              {item.title || domainOf(item.url)} <Icon name="external" size={13} />
            </a>
            <span className="tool-meta muted">
              {domainOf(item.url)} · {item.source}
            </span>
          </li>
        ))}
      </ul>
    </>
  )
}
