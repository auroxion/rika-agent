import { useCallback, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { Composer } from '../components/chat/Composer'
import { Icon } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import type { Mode } from '../lib/api/types'
import { formatRelative } from '../lib/format'
import { useIsDesktop } from '../lib/hooks/useMedia'
import { useLenis } from '../lib/hooks/useLenis'
import { useChats } from '../lib/store/chats'
import { bridgeConfig } from '../lib/bridge/config'
import { importChat } from '../lib/bridge/chatTransfer'
import { setPending } from '../lib/store/pending'
import { useProjects } from '../lib/store/projects'
import { useSettings } from '../lib/store/settings'
import type { SendInput } from '../lib/store/thread'
import { reportError, useUi } from '../lib/store/ui'

const STARTERS: Array<{ label: string; text: string; mode: Mode }> = [
  { label: 'Debounce a search input', text: 'How do I debounce a search input in React without firing a request per keystroke?', mode: 'fast' },
  { label: 'PostgreSQL or SQLite', text: 'Compare PostgreSQL and SQLite for a single-node web app, with sources.', mode: 'agent' },
  { label: 'Telegram webhook rules', text: 'What does the Telegram Bot API require for webhooks?', mode: 'fast' },
  { label: 'Container queries', text: 'Explain container queries and when to use them over media queries.', mode: 'fast' },
]

const GHOST_NOTE = 'Nothing is saved, remembered or searchable. The chat is deleted when you leave it.'

export function NewChatPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const desktop = useIsDesktop()
  const chats = useChats((s) => s.chats)
  const chatStatus = useChats((s) => s.status)
  const createChat = useChats((s) => s.create)
  const projects = useProjects((s) => s.projects)
  const defaultMode = useSettings((s) => s.generation.defaultMode)
  const seedComposer = useUi((s) => s.seedComposer)
  const [creating, setCreating] = useState(false)
  const [importing, setImporting] = useState(false)
  const importFile = useRef<HTMLInputElement>(null)
  const scroll = useRef<HTMLDivElement>(null)
  const inner = useRef<HTMLDivElement>(null)
  useLenis(scroll, inner)

  const routeState = location.state as { mode?: Mode; ghost?: boolean } | null
  const [ghost, setGhost] = useState(Boolean(routeState?.ghost))
  const initialMode = routeState?.mode ?? defaultMode

  const start = useCallback(async (input: SendInput) => {
    setCreating(true)
    try {
      const chat = await createChat({ mode: input.mode, ghost })
      setPending(chat.id, input)
      navigate(`/c/${chat.id}`)
    } catch (error) {
      reportError(error)
      setCreating(false)
    }
  }, [createChat, navigate, ghost])

  const recent = chats.slice(0, 6)
  const composer = (
    <Composer
      initialMode={initialMode}
      busy={false}
      disabled={creating}
      placeholder={ghost ? 'Ghost chat. Nothing you write here is saved.' : undefined}
      onSend={(input) => void start(input)}
      autoFocus
    />
  )

  return (
    <div className="page newchat" data-ghost={ghost ? 'true' : undefined}>
      <TopBar>
        <button
          type="button"
          className="icon-btn ghost-toggle"
          aria-pressed={ghost}
          aria-label={ghost ? 'Leave ghost chat' : 'Start a ghost chat'}
          title={ghost ? 'Ghost chat is on' : 'Ghost chat'}
          onClick={() => setGhost((v) => !v)}
        >
          <Icon name="ghost" />
        </button>
      </TopBar>
      <div className="page-scroll" ref={scroll}>
        <div className="hero" ref={inner}>
          <header className="hero-head">
            <h1 className="display hero-title">
              {ghost ? <><Icon name="ghost" size={30} className="hero-ghost" /> Ghost chat</> : 'What are we working on?'}
            </h1>
            {ghost && <p className="hero-note desc">{GHOST_NOTE}</p>}
          </header>

          {desktop && <div className="hero-composer">{composer}</div>}

          {!ghost && bridgeConfig() && (
            <div className="hero-import">
              <input
                ref={importFile}
                type="file"
                accept="application/json,.json"
                className="sr-only"
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  event.target.value = ''
                  if (!file) return
                  setImporting(true)
                  void importChat(file)
                    .then((conversation) => navigate(`/c/${conversation.id}`))
                    .catch((error: unknown) => reportError(error))
                    .finally(() => setImporting(false))
                }}
              />
              <button type="button" className="btn btn-sm" disabled={importing} onClick={() => importFile.current?.click()}>
                <Icon name="upload" size={15} /> {importing ? 'Importing…' : 'Import a chat'}
              </button>
              <span className="muted desc">A chat export from this machine. It arrives as a new chat and nothing existing changes.</span>
            </div>
          )}

          {!ghost && (
            <div className="hero-body">
              <section aria-label="Suggestions">
                <ul className="starters">
                  {STARTERS.map((s) => (
                    <li key={s.label}>
                      <button type="button" className="starter" onClick={() => seedComposer(s.text, s.mode)}>
                        <span className="starter-label">{s.label}</span>
                        <span className="starter-full muted">{s.text}</span>
                        {s.mode !== 'fast' && <span className="starter-mode muted">{s.mode === 'agent' ? 'Agent' : 'Auto'}</span>}
                      </button>
                    </li>
                  ))}
                </ul>
              </section>

              <section className="recents-wrap" aria-label="Recent chats">
                <h2 className="side-heading">Recent chats</h2>
                {chatStatus === 'loading' && <p className="muted"><span className="braille" aria-hidden="true" /> Loading</p>}
                {chatStatus === 'ready' && recent.length === 0 && <p className="muted desc">Nothing here yet. Your chats appear here once you send a message.</p>}
                <ul className="recents">
                  {recent.map((c) => (
                    <li key={c.id}>
                      <Link to={`/c/${c.id}`} className="recent-card">
                        <span className="recent-title">{c.title}</span>
                        <span className="muted recent-meta">{c.mode === 'agent' ? 'Agent' : c.mode === 'fast' ? 'Fast' : 'Auto'} · {formatRelative(c.updatedAt)}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
                {projects.length > 0 && (
                  <ul className="project-pills" aria-label="Projects">
                    {projects.slice(0, 5).map((p) => (
                      <li key={p.id}>
                        <Link to={`/projects/${p.id}`} className="project-pill"><Icon name="folder" size={14} /> {p.name}</Link>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
            </div>
          )}
        </div>
      </div>
      {!desktop && <div className="composer-dock">{composer}</div>}
    </div>
  )
}
