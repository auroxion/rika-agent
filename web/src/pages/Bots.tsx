import { useEffect, useRef } from 'react'
import { Link } from 'react-router-dom'
import { EmptyState, ErrorState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { formatRelative } from '../lib/format'
import { useLenis } from '../lib/hooks/useLenis'
import { useBots } from '../lib/store/bots'

export function BotsPage() {
  const bots = useBots((s) => s.bots)
  const status = useBots((s) => s.status)
  const error = useBots((s) => s.error)
  const load = useBots((s) => s.load)
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  useLenis(scroll, inner)
  useEffect(() => void load(true), [load])

  return (
    <div className="page">
      <TopBar title={<h1 className="page-title">Chatbots</h1>}>
        <Link to="/bots/new" className="btn btn-primary btn-sm"><Icon name="plus" size={16} /> New Telegram bot</Link>
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="page-col" ref={inner}>
          <p className="page-lede desc">Connect a Telegram bot to the same skills and replies as your chats. Test it here before pointing a webhook at it.</p>
          {status === 'loading' && bots.length === 0 && <SkeletonRows rows={3} widths={['100%']} />}
          {status === 'error' && <ErrorState message={error ?? 'Could not load chatbots.'} onRetry={() => void load(true)} />}
          {status === 'ready' && bots.length === 0 && (
            <EmptyState icon="bot" title="No chatbots yet" body="Create one with a token from BotFather. The token is masked as soon as you save it." action={<Link to="/bots/new" className="btn btn-primary"><Icon name="plus" size={16} /> New Telegram bot</Link>} />
          )}
          {bots.length > 0 && (
            <ul className="rows">
              {bots.map((b) => (
                <li key={b.id}>
                  <Link to={`/bots/${b.id}`} className="row-link bot-card">
                    <span className="avatar" aria-hidden="true">{b.name.slice(0, 1).toUpperCase()}</span>
                    <span className="row-main">
                      <span className="row-title">{b.name}</span>
                      <span className="row-sub muted mono">@{b.username}</span>
                    </span>
                    <span className="bot-stats">
                      <span className="webhook" data-ok={b.webhookOk}>
                        <Icon name={b.webhookOk ? 'check' : 'alert'} size={14} /> {b.webhookOk ? 'Webhook URL valid' : 'No webhook'}
                      </span>
                      <span className="muted">{b.stats.last24h} {b.stats.last24h === 1 ? 'message' : 'messages'} in 24 h</span>
                    </span>
                    <span className="row-meta muted">{formatRelative(b.createdAt)}</span>
                    <Icon name="chevronRight" size={16} />
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  )
}
