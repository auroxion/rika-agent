import { AnimatePresence, motion, useReducedMotion } from 'motion/react'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { api } from '../../lib/api'
import type { SearchHit } from '../../lib/api/types'
import { useDebounce } from '../../lib/hooks/useDebounce'
import { useDialog } from '../../lib/hooks/useDialog'
import { useChats } from '../../lib/store/chats'
import { useSettings } from '../../lib/store/settings'
import { reportError, useUi } from '../../lib/store/ui'
import { Icon, type IconName } from '../common/Icon'

interface Entry {
  key: string
  group: string
  label: string
  hint?: string
  icon: IconName
  run: () => void
}

const KIND_ICON: Record<SearchHit['kind'], IconName> = { chat: 'chat', project: 'folder', skill: 'bolt', bot: 'bot' }
const KIND_GROUP: Record<SearchHit['kind'], string> = { chat: 'Chats', project: 'Projects', skill: 'Skills', bot: 'Chatbots' }

export function CommandPalette() {
  const open = useUi((s) => s.paletteOpen)
  const setOpen = useUi((s) => s.setPaletteOpen)
  const seedComposer = useUi((s) => s.seedComposer)
  const defaultMode = useSettings((s) => s.generation.defaultMode)
  const createChat = useChats((s) => s.load)
  const navigate = useNavigate()
  const reduce = useReducedMotion()
  const ref = useRef<HTMLDivElement>(null)
  const listRef = useRef<HTMLUListElement>(null)
  const [query, setQuery] = useState('')
  const [hits, setHits] = useState<SearchHit[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [active, setActive] = useState(0)
  const debounced = useDebounce(query.trim(), 350)
  const waiting = query.trim() !== debounced || loading

  const close = () => setOpen(false)
  useDialog(open, ref, close)

  useEffect(() => {
    if (!open) {
      setQuery('')
      setHits([])
      setError(null)
      setActive(0)
    }
  }, [open])

  useEffect(() => {
    if (!open) return
    if (!debounced) {
      setHits([])
      setLoading(false)
      return
    }
    let stale = false
    setLoading(true)
    setError(null)
    api.search
      .query(debounced)
      .then((result) => !stale && setHits(result))
      .catch((e: unknown) => {
        if (stale) return
        setError('Search failed. Try again.')
        reportError(e)
      })
      .finally(() => !stale && setLoading(false))
    return () => {
      stale = true
    }
  }, [debounced, open])

  const entries = useMemo<Entry[]>(() => {
    const go = (to: string, state?: unknown) => () => {
      close()
      navigate(to, { state })
    }
    const actions: Entry[] = [
      { key: 'a-new', group: 'Actions', label: 'New chat', icon: 'plus', hint: 'Start fresh', run: go('/', { mode: defaultMode }) },
      { key: 'a-ghost', group: 'Actions', label: 'New ghost chat', icon: 'ghost', hint: 'Nothing is saved', run: go('/', { mode: defaultMode, ghost: true }) },
      { key: 'a-project', group: 'Actions', label: 'New project', icon: 'folder', run: go('/projects?new=1') },
      { key: 'a-bot', group: 'Actions', label: 'New chatbot', icon: 'bot', run: go('/bots/new') },
      { key: 'a-settings', group: 'Actions', label: 'Open settings', icon: 'sliders', run: go('/settings') },
      { key: 'a-shortcuts', group: 'Actions', label: 'Keyboard shortcuts', icon: 'key', hint: '?', run: () => { close(); useUi.getState().setShortcutsOpen(true) } },
    ]
    const q = query.trim().toLowerCase()
    const filtered = q ? actions.filter((a) => a.label.toLowerCase().includes(q)) : actions
    const found = hits.map<Entry>((h) => ({
      key: `${h.kind}-${h.id}`,
      group: KIND_GROUP[h.kind],
      label: h.title,
      hint: h.subtitle,
      icon: KIND_ICON[h.kind],
      run:
        h.kind === 'chat' ? go(`/c/${h.id}`)
        : h.kind === 'project' ? go(`/projects/${h.id}`)
        : h.kind === 'bot' ? go(`/bots/${h.id}`)
        : () => {
            close()
            seedComposer(`${h.subtitle ?? ''} `, undefined)
            navigate('/')
          },
    }))
    return [...filtered, ...found]
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hits, query, defaultMode])

  useEffect(() => setActive(0), [entries.length, query])
  useEffect(() => {
    listRef.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' })
  }, [active])
  useEffect(() => {
    if (open) void createChat()
  }, [open, createChat])

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault()
      setActive((i) => Math.min(entries.length - 1, i + 1))
    } else if (e.key === 'ArrowUp') {
      e.preventDefault()
      setActive((i) => Math.max(0, i - 1))
    } else if (e.key === 'Enter' && !e.nativeEvent.isComposing) {
      e.preventDefault()
      entries[active]?.run()
    }
  }

  let lastGroup = ''
  return (
    <AnimatePresence>
      {open && (
        <motion.div
          className="modal-backdrop palette-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={{ duration: reduce ? 0 : 0.12 }}
          onPointerDown={(e) => e.target === e.currentTarget && close()}
        >
          <motion.div
            ref={ref}
            className="modal palette"
            role="dialog"
            aria-modal="true"
            aria-label="Search and commands"
            tabIndex={-1}
            initial={{ y: reduce ? 0 : -12, opacity: 0 }}
            animate={{ y: 0, opacity: 1 }}
            exit={{ y: reduce ? 0 : -8, opacity: 0 }}
            transition={reduce ? { duration: 0 } : { type: 'spring', stiffness: 300, damping: 30 }}
            onKeyDown={onKey}
          >
            <div className="palette-input">
              <Icon name="search" size={18} />
              <input
                data-autofocus
                role="combobox"
                aria-expanded="true"
                aria-controls="palette-results"
                aria-activedescendant={entries[active] ? `opt-${entries[active].key}` : undefined}
                aria-autocomplete="list"
                placeholder="Search chats, projects, skills, chatbots"
                value={query}
                onChange={(e) => setQuery(e.target.value)}
                spellCheck={false}
                autoComplete="off"
              />
              {waiting && query.trim() && <span className="braille" aria-hidden="true" />}
            </div>
            <ul id="palette-results" role="listbox" ref={listRef} className="palette-results">
              {entries.map((entry, i) => {
                const header = entry.group !== lastGroup
                lastGroup = entry.group
                return (
                  <li key={entry.key} role="presentation">
                    {header && <p className="palette-group">{entry.group}</p>}
                    <button
                      type="button"
                      id={`opt-${entry.key}`}
                      role="option"
                      aria-selected={i === active}
                      className="palette-item"
                      tabIndex={-1}
                      onMouseMove={() => setActive(i)}
                      onClick={entry.run}
                    >
                      <Icon name={entry.icon} size={18} />
                      <span className="palette-label">{entry.label}</span>
                      {entry.hint && <span className="palette-sub muted">{entry.hint}</span>}
                    </button>
                  </li>
                )
              })}
              {query.trim() && waiting && hits.length === 0 && (
                <li className="palette-wait" aria-hidden="true">
                  <span className="skeleton" style={{ width: '62%' }} />
                  <span className="skeleton" style={{ width: '44%' }} />
                </li>
              )}
              {query.trim() && !waiting && !error && hits.length === 0 && entries.length === 0 && (
                <li className="palette-empty">Nothing matches "{query.trim()}".</li>
              )}
              {error && <li className="palette-empty" role="alert">{error}</li>}
            </ul>
          </motion.div>
        </motion.div>
      )}
    </AnimatePresence>
  )
}
