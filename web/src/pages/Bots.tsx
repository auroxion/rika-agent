import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { EmptyState, ErrorState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { Dialog } from '../components/common/Dialog'
import { BotWizard } from './BotWizard'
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
          <Icon name="plus" size={16} /> New bot
        </button>
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="page-col" ref={inner}>
          <p className="page-lede desc">A bot is a way into the same Aira you chat with here: same agent, same skills, same tools. Message it on Telegram and the conversation appears in your chats. What can differ is what it is told, which skills it keeps switched on, and whether it remembers on its own.</p>
          {status === 'loading' && bots.length === 0 && <SkeletonRows rows={3} widths={['100%']} />}
          {status === 'error' && <ErrorState message={error ?? 'Could not load bots.'} onRetry={() => void load(true)} />}
          {status === 'ready' && bots.length === 0 && (
            <EmptyState icon="bot" title="No bots yet" body="A bot is this same Aira behind another door. Make one with a token from BotFather and it starts answering on Telegram straight away." action={<button type="button" className="btn btn-primary" onClick={() => setCreating(true)}><Icon name="plus" size={16} /> New bot</button>} />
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
                      {b.memoryMode === 'independent' && <span className="row-sub muted"><Icon name="memory" size={13} /> Its own memory</span>}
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
          title="New bot"
          description="Five short steps, each one already filled in. Everything can be changed later."
          size="lg"
          onClose={() => {
            setCreating(false)
            if (params.get('new')) {
              params.delete('new')
              setParams(params, { replace: true })
            }
          }}
        >
          <BotWizard
            onCancel={() => {
              setCreating(false)
              if (params.get('new')) {
                params.delete('new')
                setParams(params, { replace: true })
              }
            }}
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
