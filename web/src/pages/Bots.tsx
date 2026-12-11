import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { EmptyState, ErrorState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { Dialog } from '../components/common/Dialog'
import { BotForm } from './BotDetail'
import { formatRelative } from '../lib/format'
import { useLenis } from '../lib/hooks/useLenis'
import { useBots } from '../lib/store/bots'

/** One label per host state, so the list reads the same as the bot page. */
export function botStateLabel(state: string, lastError?: string | null): string {
  if (state === 'polling') return 'Running'
  if (state === 'error') return lastError ? `Error: ${lastError}` : 'Error'
  return 'Stopped'
}

export function BotsPage() {
  const bots = useBots((s) => s.bots)
  const status = useBots((s) => s.status)
  const error = useBots((s) => s.error)
  const load = useBots((s) => s.load)
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  // Adding a bot is a dialog over the list, not a page you have to come back from.
  const [params, setParams] = useSearchParams()
  const [creating, setCreating] = useState(params.get('new') === '1')
  useLenis(scroll, inner)
  useEffect(() => void load(true), [load])

  return (
    <div className="page">
      <TopBar title={<h1 className="page-title">Bots</h1>}>
        <button type="button" className="btn btn-primary btn-sm" onClick={() => setCreating(true)}>
          <Icon name="plus" size={16} /> New Telegram bot
        </button>
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="page-col" ref={inner}>
          <p className="page-lede desc">A bot is a way into the same Aira you chat with here: same agent, same skills, same tools. Message it on Telegram and the conversation appears in your chats.</p>
          {status === 'loading' && bots.length === 0 && <SkeletonRows rows={3} widths={['100%']} />}
          {status === 'error' && <ErrorState message={error ?? 'Could not load bots.'} onRetry={() => void load(true)} />}
          {status === 'ready' && bots.length === 0 && (
            <EmptyState icon="bot" title="No bots yet" body="Create one with a token from BotFather. Aira keeps the token in your system keyring and starts polling as soon as it is saved." action={<button type="button" className="btn btn-primary" onClick={() => setCreating(true)}><Icon name="plus" size={16} /> New Telegram bot</button>} />
          )}
          {bots.length > 0 && (
            <ul className="rows">
              {bots.map((b) => (
                <li key={b.id}>
                  <Link to={`/bots/${b.id}`} className="row-link bot-card">
                    <span className="avatar" aria-hidden="true">{b.name.slice(0, 1).toUpperCase()}</span>
                    <span className="row-main">
                      <span className="row-title">{b.name}</span>
                      <span className="row-sub muted mono">@{b.username} · speaks as {b.agentName}</span>
                    </span>
                    <span className="bot-stats">
                      <span className="webhook" data-ok={b.status.state === 'polling'}>
                        <Icon name={b.status.state === 'polling' ? 'check' : b.status.state === 'error' ? 'alert' : 'clock'} size={14} /> {botStateLabel(b.status.state, b.status.lastError)}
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
      {creating && (
        <Dialog
          title="New Telegram bot"
          description="Create a bot with a token from BotFather. The token goes to your system keyring and polling starts as soon as it is saved."
          size="lg"
          onClose={() => {
            setCreating(false)
            if (params.get('new')) {
              params.delete('new')
              setParams(params, { replace: true })
            }
          }}
        >
          <BotForm
            bot={null}
            onCreated={() => {
              setCreating(false)
              if (params.get('new')) {
                params.delete('new')
                setParams(params, { replace: true })
              }
              void load(true)
            }}
          />
        </Dialog>
      )}
    </div>
  )
}
