import { useState } from 'react'
import { copyText } from '../../lib/clipboard'
import { formatTime } from '../../lib/format'
import { Icon, type IconName } from '../common/Icon'

interface Props {
  role: 'user' | 'assistant'
  text: string
  createdAt: number
  disabled?: boolean
  onEdit?: () => void
  onRegenerate?: () => void
  onFork?: () => void
}

function Action({ icon, label, onClick, disabled }: { icon: IconName; label: string; onClick: () => void; disabled?: boolean }) {
  return (
    <button type="button" className="icon-btn" aria-label={label} title={label} disabled={disabled} onClick={onClick}>
      <Icon name={icon} size={16} />
    </button>
  )
}

export function MessageActions({ role, text, createdAt, disabled, onEdit, onRegenerate, onFork }: Props) {
  const [copied, setCopied] = useState(false)
  const copy = async () => {
    if (await copyText(text)) {
      setCopied(true)
      setTimeout(() => setCopied(false), 1600)
    }
  }
  return (
    <div className="msg-actions" role="group" aria-label={`${role === 'user' ? 'Your' : 'Assistant'} message actions`}>
      <Action icon={copied ? 'check' : 'copy'} label={copied ? 'Copied' : 'Copy'} onClick={copy} />
      {role === 'user' && onEdit && <Action icon="edit" label="Edit" onClick={onEdit} disabled={disabled} />}
      {role === 'assistant' && onRegenerate && <Action icon="refresh" label="Regenerate" onClick={onRegenerate} disabled={disabled} />}
      {onFork && <Action icon="fork" label="Fork into a new chat" onClick={onFork} disabled={disabled} />}
      <time className="msg-time muted" dateTime={new Date(createdAt).toISOString()}>{formatTime(createdAt)}</time>
    </div>
  )
}
