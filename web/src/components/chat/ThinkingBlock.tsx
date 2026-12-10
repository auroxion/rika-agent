import { useId, useState } from 'react'
import type { LogEntry } from '../../lib/api/types'
import { Icon } from '../common/Icon'

export function ThinkingBlock({ entries, live }: { entries: LogEntry[]; live: boolean }) {
  const [open, setOpen] = useState(false)
  const id = useId()
  if (entries.length === 0) return null
  return (
    <div className="thinking">
      <button type="button" className="thinking-toggle" aria-expanded={open} aria-controls={id} onClick={() => setOpen((v) => !v)}>
        <Icon name={open ? 'chevronDown' : 'chevronRight'} size={14} />
        Reasoning
        {live && <span className="braille" aria-hidden="true" />}
      </button>
      {open && (
        <div id={id} className="thinking-body mono">
          {entries.map((e) => <p key={e.id}>{e.text}</p>)}
        </div>
      )}
    </div>
  )
}
