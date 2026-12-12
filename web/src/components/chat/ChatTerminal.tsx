import { useCallback, useEffect, useRef, useState } from 'react'
import { FitAddon } from '@xterm/addon-fit'
import { Terminal } from '@xterm/xterm'
import '@xterm/xterm/css/xterm.css'
import { Icon } from '../common/Icon'
import { readOutput, subscribeOutput, useTerminal } from '../../lib/bridge/terminal'

/**
 * The chat's guest terminal.
 *
 * It shows one of two things and never a third: the bridge's own account of the
 * chat machine (no VM yet, starting, unavailable, closed), or the bytes that
 * machine's terminal actually sent. There is no host-shell path to fall back to,
 * which is why the status page offers "Start this chat's VM" instead of a prompt.
 */

const LABEL: Record<string, string> = {
  idle: 'No terminal',
  requesting: 'Checking this chat',
  requested: 'Waiting for your confirmation',
  starting: 'Starting this chat’s VM',
  ready: 'Guest terminal',
  failed: 'Guest terminal is unavailable',
  closed: 'Guest terminal closed',
  unavailable: 'No computer configured',
}

/** xterm measures its own cells, so it needs resolved values, not var() strings. */
function typeToken(name: string, fallback: string) {
  const value = getComputedStyle(document.documentElement).getPropertyValue(name).trim()
  return value || fallback
}

function pxToken(name: string, fallback: number) {
  const size = Number.parseFloat(typeToken(name, String(fallback)))
  return Number.isFinite(size) ? size : fallback
}

function palette() {
  const style = getComputedStyle(document.documentElement)
  const read = (name: string, fallback: string) => style.getPropertyValue(name).trim() || fallback
  return {
    background: read('--ink', '#14110e'),
    foreground: read('--paper', '#f6f1e9'),
    cursor: read('--paper', '#f6f1e9'),
    selectionBackground: read('--line-strong', '#5a5348'),
  }
}

export function ChatTerminal({ chatId }: { chatId: string }) {
  const open = useTerminal((s) => s.open)
  const status = useTerminal((s) => s.status)
  const message = useTerminal((s) => s.message)
  const image = useTerminal((s) => s.image)
  const sessionId = useTerminal((s) => s.sessionId)
  const hide = useTerminal((s) => s.hide)
  const request = useTerminal((s) => s.request)
  const approve = useTerminal((s) => s.approve)
  const host = useRef<HTMLDivElement | null>(null)
  const [term, setTerm] = useState<Terminal | null>(null)

  // One terminal for the life of the panel, replaced only when the bridge hands
  // over a new session, so scrollback survives a status change mid-session.
  useEffect(() => {
    if (status !== 'ready' || !open || !host.current) return
    const instance = new Terminal({
      allowProposedApi: false,
      convertEol: false,
      cursorBlink: true,
      fontFamily: typeToken('--font-mono', 'ui-monospace, monospace'),
      fontSize: pxToken('--fs-meta', 13),
      lineHeight: 1.25,
      scrollback: 10_000,
      theme: palette(),
    })
    const fit = new FitAddon()
    instance.loadAddon(fit)
    instance.open(host.current)
    fit.fit()
    instance.focus()
    useTerminal.getState().resize(instance.cols, instance.rows)
    setTerm(instance)
    const replay = readOutput(chatId)
    if (replay) instance.write(replay)
    const unsubscribe = subscribeOutput(chatId, (chunk) => instance.write(chunk))
    const data = instance.onData((input) => useTerminal.getState().sendInput(input))
    const resized = instance.onResize(({ cols, rows }) => useTerminal.getState().resize(cols, rows))
    const observer = new ResizeObserver(() => {
      try {
        fit.fit()
      } catch {
        /* the panel is hidden or mid-teardown; the next resize reports again */
      }
    })
    if (host.current) observer.observe(host.current)
    return () => {
      observer.disconnect()
      unsubscribe()
      data.dispose()
      resized.dispose()
      instance.dispose()
      setTerm(null)
    }
  }, [chatId, open, status])

  // A hidden panel keeps its session; showing it again gives the prompt focus.
  useEffect(() => {
    if (open && status === 'ready' && term) term.focus()
  }, [open, status, term])

  const start = useCallback(() => approve(), [approve])
  const retry = useCallback(() => void request(chatId), [chatId, request])

  if (!open) return null

  const showTerminal = status === 'ready'
  const canStart = status === 'requested'
  const canRetry = status === 'failed' || status === 'unavailable' || status === 'closed'

  return (
    <section className="terminal-dock" aria-label="Chat terminal" data-status={status}>
      <header className="terminal-head">
        <span className="terminal-dot" data-live={showTerminal ? 'true' : 'false'} aria-hidden="true" />
        <h2 className="terminal-title">{LABEL[status] ?? 'Terminal'}</h2>
        {showTerminal && sessionId && <span className="terminal-meta mono">{sessionId.slice(0, 12)}</span>}
        {showTerminal && image && <span className="terminal-meta mono">{image}</span>}
        <button type="button" className="icon-btn" aria-label="Close terminal" onClick={hide}>
          <Icon name="close" size={16} />
        </button>
      </header>
      {showTerminal ? (
        <div className="terminal-body" ref={host} />
      ) : (
        <div className="terminal-status">
          <Icon name="terminal" size={22} />
          <p className="terminal-status-title">{LABEL[status] ?? 'Terminal'}</p>
          <p className="terminal-status-copy muted">
            {message ||
              (status === 'requesting'
                ? 'Aira is asking the bridge where this chat’s computer stands.'
                : 'Aira runs commands in an isolated guest for this chat, never on your own machine.')}
          </p>
          {canStart && (
            <button type="button" className="btn primary" onClick={start}>
              Start this chat’s VM
            </button>
          )}
          {canRetry && (
            <button type="button" className="btn" onClick={retry}>
              Check again
            </button>
          )}
        </div>
      )}
    </section>
  )
}
