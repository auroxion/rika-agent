import { useState } from 'react'
import type { ToolCall } from '../../lib/api/types'
import { formatDuration } from '../../lib/format'

const PREVIEW_LINES = 12

export function ToolCallView({ call, expanded = false }: { call: ToolCall; expanded?: boolean }) {
  const [all, setAll] = useState(expanded)
  const output = call.output === undefined ? '' : JSON.stringify(call.output, null, 2)
  const lines = output.split('\n')
  const clipped = !all && lines.length > PREVIEW_LINES
  const shown = clipped ? `${lines.slice(0, PREVIEW_LINES).join('\n')}\n…` : output

  return (
    <div className="toolcall" data-status={call.status}>
      <p className="toolcall-cmd mono">
        <span className="toolcall-prompt" aria-hidden="true">$</span> {call.display}
      </p>
      {call.status === 'running' && (
        <p className="toolcall-meta">
          <span className="braille" aria-hidden="true" /> Running
        </p>
      )}
      {output && <pre className="toolcall-out mono" tabIndex={0} aria-label={`Output of ${call.name}`}>{shown}</pre>}
      {call.error && <pre className="toolcall-err mono" role="alert">{call.error}</pre>}
      {(call.status !== 'running' || clipped) && (
        <p className="toolcall-meta">
          {call.status === 'done' && `Done in ${formatDuration(call.durationMs ?? 0)}`}
          {call.status === 'error' && `Failed after ${formatDuration(call.durationMs ?? 0)}`}
          {output && lines.length > PREVIEW_LINES && (
            <button type="button" className="link-btn" onClick={() => setAll((v) => !v)}>
              {all ? 'Show less' : `Show all ${lines.length} lines`}
            </button>
          )}
        </p>
      )}
    </div>
  )
}
