import { useEffect, useMemo, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { ConfirmDialog } from '../components/common/ConfirmDialog'
import { ErrorState, NotFoundState, SkeletonRows } from '../components/common/States'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { ApiError } from '../lib/api'
import type { BotGroupReplyMode, BotLog, TelegramBot } from '../lib/api/types'
import { formatTime } from '../lib/format'
import { useLenis } from '../lib/hooks/useLenis'
import { parseOwnerIds } from '../lib/telegram/ownerIds'
import { useBots } from '../lib/store/bots'
import { useSkills } from '../lib/store/skills'
import { reportError, useUi } from '../lib/store/ui'
import { botStateLabel } from './Bots'

type Tab = 'setup' | 'test' | 'logs'

interface Fields {
  name: string
  username: string
  token: string
  agentName: string
  prompt: string
  skillIds: string[]
  ownerIds: string
  groupReplyMode: BotGroupReplyMode
}

export function BotForm({ bot, onCreated }: { bot: TelegramBot | null; onCreated?: (bot: TelegramBot) => void }) {
  const navigate = useNavigate()
  const create = useBots((s) => s.create)
  const update = useBots((s) => s.update)
  const remove = useBots((s) => s.remove)
  const skills = useSkills((s) => s.skills)
  const toast = useUi((s) => s.toast)
  const [fields, setFields] = useState<Fields>({
    name: bot?.name ?? '',
    username: bot?.username ?? '',
    token: '',
    agentName: bot?.agentName ?? 'Aira',
    prompt: bot?.prompt ?? '',
    skillIds: bot?.skillIds ?? [],
    ownerIds: (bot?.ownerIds ?? []).join('\n'),
    groupReplyMode: bot?.groupReplyMode ?? 'addressed',
  })
  const [errors, setErrors] = useState<Record<string, string>>({})
  const [saving, setSaving] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const set = <K extends keyof Fields>(key: K, value: Fields[K]) => setFields((f) => ({ ...f, [key]: value }))
  const enabled = skills.filter((s) => s.enabled)

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    const owners = parseOwnerIds(fields.ownerIds)
    if (owners.invalid.length > 0) {
      setErrors({ ownerIds: `These are not Telegram user ids: ${owners.invalid.join(', ')}` })
      return
    }
    setSaving(true)
    setErrors({})
    try {
      if (bot) {
        await update(bot.id, {
          name: fields.name,
          username: fields.username,
          agentName: fields.agentName,
          prompt: fields.prompt,
          skillIds: fields.skillIds,
          ownerIds: owners.ids.map(String),
          groupReplyMode: fields.groupReplyMode,
          token: fields.token.trim() || undefined,
        })
        set('token', '')
        toast('Bot saved.')
      } else {
        const created = await create({
          name: fields.name,
          username: fields.username,
          token: fields.token,
          agentName: fields.agentName,
          prompt: fields.prompt,
          skillIds: fields.skillIds,
          ownerIds: owners.ids.map(String),
          groupReplyMode: fields.groupReplyMode,
        })
        toast('Bot created. The token is now masked.')
        if (onCreated) onCreated(created)
        else navigate(`/bots/${created.id}`, { replace: true })
      }
    } catch (err) {
      if (err instanceof ApiError && err.fields) setErrors(err.fields)
      else reportError(err)
    } finally {
      setSaving(false)
    }
  }

  const fe = (key: string) => (errors[key] ? <p id={`bot-${key}-error`} className="field-error">{errors[key]}</p> : null)
  const aria = (key: string) => ({ 'aria-invalid': Boolean(errors[key]), 'aria-describedby': errors[key] ? `bot-${key}-error` : undefined })

  return (
    <form className="bot-form" onSubmit={submit} noValidate>
      <div className="form-grid">
        <div className="field">
          <label htmlFor="bot-name">Display name</label>
          <input id="bot-name" className="input" value={fields.name} maxLength={64} onChange={(e) => set('name', e.target.value)} {...aria('name')} />
          {fe('name')}
        </div>
        <div className="field">
          <label htmlFor="bot-username">Username</label>
          <div className="input-prefix">
            <span className="mono" aria-hidden="true">@</span>
            <input id="bot-username" className="input mono" value={fields.username.replace(/^@/, '')} maxLength={32} autoCapitalize="none" spellCheck={false} onChange={(e) => set('username', e.target.value)} {...aria('username')} />
          </div>
          <p className="field-hint">The handle BotFather gave you. It ends in "bot".</p>
          {fe('username')}
        </div>
      </div>

      <div className="field">
        <label htmlFor="bot-token">Bot token</label>
        <input id="bot-token" className="input mono" type="password" autoComplete="off" spellCheck={false} value={fields.token} onChange={(e) => set('token', e.target.value)} {...aria('token')} placeholder={bot ? bot.tokenMasked : undefined} />
        <p className="field-hint">
          <Icon name="lock" size={14} /> {bot ? `Stored masked as ${bot.tokenMasked}. Paste a new token only to replace it.` : 'Only the masked form is kept. The full token is never written to this browser.'}
        </p>
        {fe('token')}
      </div>

      <div className="field">
        <label htmlFor="bot-agent">Speaks as</label>
        <input id="bot-agent" className="input" value={fields.agentName} maxLength={64} onChange={(e) => set('agentName', e.target.value)} {...aria('agentName')} />
        <p className="field-hint">The name the agent uses inside the bot's conversations.</p>
        {fe('agentName')}
      </div>

      <fieldset className="field">
        <legend className="field-label">In group chats</legend>
        <label className="check">
          <input
            type="radio"
            name="groupReplyMode"
            value="addressed"
            checked={fields.groupReplyMode === 'addressed'}
            onChange={() => set('groupReplyMode', 'addressed')}
          />
          <span>
            Only when addressed. The bot answers when someone names it, replies to one of its messages, or sends a
            command.
          </span>
        </label>
        <label className="check">
          <input
            type="radio"
            name="groupReplyMode"
            value="every-message"
            checked={fields.groupReplyMode === 'every-message'}
            onChange={() => set('groupReplyMode', 'every-message')}
          />
          <span>Every message. The bot follows the whole group and answers each message it can.</span>
        </label>
        <p className="field-hint">In a direct chat it always answers either way.</p>
      </fieldset>

      <div className="field">
        <label htmlFor="bot-owners">Owner Telegram ids</label>
        <textarea id="bot-owners" className="textarea mono" value={fields.ownerIds} rows={2} spellCheck={false} placeholder="123456789" onChange={(e) => set('ownerIds', e.target.value)} {...aria('ownerIds')} />
        <p className="field-hint">
          <Icon name="lock" size={14} /> Only these Telegram accounts get an answer. Leave it empty and message the bot: it replies with your id and ignores everyone else.
        </p>
        {fe('ownerIds')}
      </div>

      <div className="field">
        <label htmlFor="bot-prompt">System prompt</label>
        <textarea id="bot-prompt" className="textarea" value={fields.prompt} maxLength={4000} onChange={(e) => set('prompt', e.target.value)} {...aria('prompt')} />
        <p className="field-hint">Extra instructions for this bot's conversations, on top of your usual Aira prompt.</p>
        {fe('prompt')}
      </div>

      <fieldset className="field skill-picks">
        <legend className="field-label">Skills</legend>
        {enabled.length === 0 && <p className="muted desc">No enabled skills. <Link to="/skills">Manage skills</Link></p>}
        {enabled.map((s) => (
          <label key={s.id} className="check">
            <input type="checkbox" checked={fields.skillIds.includes(s.id)} onChange={(e) => set('skillIds', e.target.checked ? [...fields.skillIds, s.id] : fields.skillIds.filter((id) => id !== s.id))} />
            <span><span className="mono">@{s.trigger}</span> {s.name}</span>
          </label>
        ))}
      </fieldset>

      <div className="form-actions">
        {bot && <button type="button" className="btn btn-danger" onClick={() => setConfirm(true)}><Icon name="trash" size={16} /> Delete</button>}
        <button type="submit" className="btn btn-primary" disabled={saving}>{saving ? 'Saving' : bot ? 'Save changes' : 'Create bot'}</button>
      </div>

      {bot && (
        <ConfirmDialog
          open={confirm}
          title="Delete this bot?"
          body={`"${bot.name}" stops polling and its message log is deleted. The token is removed from your keyring. Revoke it with BotFather too if you no longer use it.`}
          confirmLabel="Delete bot"
          onCancel={() => setConfirm(false)}
          onConfirm={async () => {
            setConfirm(false)
            try { await remove(bot.id); navigate('/bots') } catch (err) { reportError(err) }
          }}
        />
      )}
    </form>
  )
}

function textOf(log: BotLog): string {
  const p = log.payload as { message?: { text?: string }; request?: { text?: string } }
  return p.message?.text ?? p.request?.text ?? ''
}

function TestPanel({ bot, logs }: { bot: TelegramBot; logs: BotLog[] }) {
  const sendTest = useBots((s) => s.sendTest)
  const [text, setText] = useState('')
  const [pending, setPending] = useState(false)
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => end.current?.scrollIntoView({ block: 'end' }), [logs.length, pending])

  const submit = async (e: React.FormEvent) => {
    e.preventDefault()
    const body = text.trim()
    if (!body) return
    setPending(true)
    try {
      await sendTest(bot.id, body)
      setText('')
    } catch (err) {
      reportError(err)
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="test-panel">
      <div className="test-thread" role="log" aria-label="Test conversation">
        {logs.length === 0 && <p className="muted desc">Send a message as if you were a Telegram user. The bot answers through the same skills it will use in production.</p>}
        {logs.map((l) => (
          l.direction === 'in' ? (
            <div key={l.id} className="msg msg-user"><div className="bubble">{textOf(l)}</div></div>
          ) : (
            <div key={l.id} className="msg msg-assistant"><p className="test-reply">{textOf(l)}</p></div>
          )
        ))}
        {pending && <p className="muted" role="status"><span className="braille" aria-hidden="true" /> @{bot.username} is replying</p>}
        <div ref={end} />
      </div>
      <form className="test-form" onSubmit={submit}>
        <label htmlFor="test-input" className="sr-only">Test message</label>
        <input id="test-input" className="input" value={text} maxLength={4096} autoComplete="off" placeholder="Message the bot" onChange={(e) => setText(e.target.value)} />
        <button type="submit" className="btn btn-primary" disabled={pending || !text.trim()}><Icon name="send" size={16} /> Send</button>
      </form>
    </div>
  )
}

function LogStream({ logs }: { logs: BotLog[] }) {
  const end = useRef<HTMLDivElement>(null)
  useEffect(() => end.current?.scrollIntoView({ block: 'end' }), [logs.length])
  if (logs.length === 0) return <p className="muted desc">No traffic yet. Updates and API calls appear here as they happen.</p>
  return (
    <ol className="logstream" aria-label="Bot traffic">
      {logs.map((l) => (
        <li key={l.id} className="logline" data-direction={l.direction}>
          <details>
            <summary>
              <time className="mono muted">{formatTime(l.at)}</time>
              <span className="log-dir">{l.direction === 'in' ? 'Incoming' : 'Outgoing'}</span>
              <span className="mono">{l.method}</span>
            </summary>
            <pre className="mono" tabIndex={0}>{JSON.stringify(l.payload, null, 2)}</pre>
          </details>
        </li>
      ))}
      <div ref={end} />
    </ol>
  )
}

export function BotDetailPage() {
  const { botId } = useParams()
  const isNew = botId === 'new'
  const bots = useBots((s) => s.bots)
  const status = useBots((s) => s.status)
  const error = useBots((s) => s.error)
  const load = useBots((s) => s.load)
  const loadLogs = useBots((s) => s.loadLogs)
  const start = useBots((s) => s.start)
  const stop = useBots((s) => s.stop)
  const logsByBot = useBots((s) => s.logs)
  const loadSkills = useSkills((s) => s.load)
  const [tab, setTab] = useState<Tab>('setup')
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  useLenis(scroll, inner)

  useEffect(() => {
    void load()
    void loadSkills()
  }, [load, loadSkills])
  useEffect(() => {
    if (botId && !isNew) void loadLogs(botId).catch(reportError)
  }, [botId, isNew, loadLogs])

  const bot = useMemo(() => bots.find((b) => b.id === botId) ?? null, [bots, botId])
  const logs = (botId && logsByBot[botId]) || []

  if (!isNew && (status === 'loading' || status === 'idle')) {
    return <div className="page"><TopBar title="Bots" /><div className="page-scroll"><div className="page-col"><SkeletonRows rows={6} /></div></div></div>
  }
  if (!isNew && status === 'error') {
    return <div className="page"><TopBar title="Bots" /><div className="page-scroll"><ErrorState message={error ?? 'Could not load this bot.'} onRetry={() => void load(true)} /></div></div>
  }
  if (!isNew && !bot) {
    return <div className="page"><TopBar title="Not found" /><div className="page-scroll"><NotFoundState what="bot" /></div></div>
  }

  return (
    <div className="page">
      <TopBar title={<h1 className="page-title">{bot ? bot.name : 'New Telegram bot'}</h1>}>
        {bot && (
          <>
            <span className="webhook" data-ok={bot.status.state === 'polling'}>
              <Icon name={bot.status.state === 'polling' ? 'check' : bot.status.state === 'error' ? 'alert' : 'clock'} size={14} />{' '}
              {botStateLabel(bot.status.state, bot.status.lastError)}
            </span>
            {bot.status.state === 'polling' ? (
              <button type="button" className="btn btn-sm" onClick={() => void stop(bot.id).catch(reportError)}><Icon name="stop" size={14} /> Stop</button>
            ) : (
              <button type="button" className="btn btn-sm" onClick={() => void start(bot.id).catch(reportError)}><Icon name="bolt" size={14} /> Start</button>
            )}
          </>
        )}
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="page-col wide" ref={inner}>
          <div className="segmented section-switch" role="group" aria-label="Bot sections">
            {(['setup', 'test', 'logs'] as Tab[]).map((t) => (
              <button key={t} type="button" aria-pressed={tab === t} onClick={() => setTab(t)}>{t[0]?.toUpperCase()}{t.slice(1)}</button>
            ))}
          </div>
          <div className="bot-grid" data-tab={tab}>
            <section className="bot-pane pane-setup" aria-label="Setup">
              <h2 className="pane-title">Setup</h2>
              <BotForm key={bot?.id ?? 'new'} bot={bot} />
            </section>
            <section className="bot-pane pane-test" aria-label="Test chat">
              <h2 className="pane-title">Test chat</h2>
              {bot ? <TestPanel bot={bot} logs={logs} /> : <p className="muted desc">Create the bot first, then test it here.</p>}
            </section>
            <section className="bot-pane pane-logs" aria-label="Logs">
              <h2 className="pane-title">Traffic</h2>
              {bot ? <LogStream logs={logs} /> : <p className="muted desc">Traffic appears after the bot is created.</p>}
            </section>
          </div>
        </div>
      </div>
    </div>
  )
}
