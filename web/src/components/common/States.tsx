import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'
import { Icon, type IconName } from './Icon'

export function Braille({ label = 'Loading' }: { label?: string }) {
  return (
    <span role="status" className="braille-wrap">
      <span className="braille" aria-hidden="true" />
      <span className="sr-only">{label}</span>
    </span>
  )
}

export function SkeletonRows({ rows = 4, widths }: { rows?: number; widths?: string[] }) {
  return (
    <div className="skeleton-rows" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => (
        <span key={i} className="skeleton" style={{ width: widths?.[i % widths.length] ?? `${88 - ((i * 17) % 40)}%` }} />
      ))}
    </div>
  )
}

interface EmptyProps {
  icon?: IconName
  title: string
  body?: string
  action?: ReactNode
}

export function EmptyState({ icon = 'folder', title, body, action }: EmptyProps) {
  return (
    <div className="state state-empty">
      <Icon name={icon} size={22} />
      <p className="state-title">{title}</p>
      {body && <p className="state-body desc">{body}</p>}
      {action}
    </div>
  )
}

export function ErrorState({ message, onRetry }: { message: string; onRetry?: () => void }) {
  return (
    <div className="state state-error" role="alert">
      <Icon name="alert" size={22} />
      <p className="state-title">Something went wrong</p>
      <p className="state-body desc">{message}</p>
      {onRetry && (
        <button type="button" className="btn" onClick={onRetry}>
          <Icon name="refresh" size={16} /> Try again
        </button>
      )}
    </div>
  )
}

export function NotFoundState({ what = 'page' }: { what?: string }) {
  return (
    <div className="state state-notfound">
      <p className="state-code mono">404</p>
      <p className="state-title">That {what} does not exist</p>
      <p className="state-body desc">It may have been deleted, or the link is wrong.</p>
      <Link className="btn" to="/">
        <Icon name="home" size={16} /> Back to a new chat
      </Link>
    </div>
  )
}
