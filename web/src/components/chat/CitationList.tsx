import type { Citation } from '../../lib/api/types'
import { Icon } from '../common/Icon'

export function CitationList({ items }: { items: Citation[] }) {
  if (items.length === 0) return null
  return (
    <section className="citations" aria-label="Sources">
      <h3 className="citations-title">Sources</h3>
      <ol>
        {items.map((c) => (
          <li key={c.url} id={`source-${c.id}`}>
            <span className="citation-num mono" aria-hidden="true">{c.id}</span>
            <div className="citation-body">
              <a href={c.url} target="_blank" rel="noopener noreferrer" className="citation-link">
                {c.title} <Icon name="external" size={14} />
              </a>
              <p className="citation-domain mono muted">{c.domain}</p>
            </div>
          </li>
        ))}
      </ol>
    </section>
  )
}
