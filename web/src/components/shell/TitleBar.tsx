import { useEffect, useState } from 'react'
import { useLocation, useNavigate } from 'react-router-dom'
import { invoke } from '@tauri-apps/api/core'
import { getCurrentWindow } from '@tauri-apps/api/window'
import { isDesktopShell } from '../../lib/desktop'
import { useChats } from '../../lib/store/chats'

/**
 * The window's own bar. It renders only inside the desktop shell: in a browser
 * tab the OS already draws one, and two would be a lie.
 *
 * The drag region is `data-tauri-drag-region`, which the shell turns into a real
 * window drag; a double click there maximizes and restores, the way a titlebar
 * does everywhere else.
 */
export function TitleBar() {
  const [maximized, setMaximized] = useState(false)
  const go = useNavigate()
  const { pathname } = useLocation()
  const chats = useChats((s) => s.chats)
  const chatId = pathname.startsWith('/c/') ? pathname.slice(3) : ''
  const chatTitle = chatId ? chats.find((chat) => chat.id === chatId)?.title : undefined

  useEffect(() => {
    if (!isDesktopShell()) return
    const window_ = getCurrentWindow()
    let live = true
    const read = () => {
      void window_.isMaximized().then((value) => { if (live) setMaximized(value) }).catch(() => undefined)
    }
    read()
    const unlisten = window_.onResized(() => read())
    return () => {
      live = false
      void unlisten.then((stop) => stop()).catch(() => undefined)
    }
  }, [])

  // The window's own title follows the chat, the way a desktop app's does. The
  // shell sets it on the OS window, which is what a task switcher shows.
  useEffect(() => {
    if (!isDesktopShell()) return
    const title = chatTitle ? `${chatTitle} · Aira` : 'Aira'
    document.title = title
    void invoke('set_window_title', { title }).catch(() => undefined)
  }, [chatTitle])

  // Window shortcuts belong to the window, not to the page: Ctrl+W hides to the
  // tray, Ctrl+Q quits, Ctrl+N starts a chat and F11 maximizes. A browser tab
  // keeps its own meaning for these, so they only exist inside the shell.
  useEffect(() => {
    if (!isDesktopShell()) return
    const onKey = (event: KeyboardEvent) => {
      const mod = event.ctrlKey || event.metaKey
      const key = event.key.toLowerCase()
      if (event.key === 'F11') {
        event.preventDefault()
        void invoke('toggle_maximize').catch(() => undefined)
        return
      }
      if (!mod || event.altKey) return
      if (key === 'w') {
        event.preventDefault()
        void invoke('hide_window').catch(() => undefined)
      } else if (key === 'q') {
        event.preventDefault()
        void invoke('quit_app').catch(() => undefined)
      } else if (key === 'n') {
        event.preventDefault()
        go('/')
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [go])

  if (!isDesktopShell()) return null

  return (
    <header className="titlebar" data-tauri-drag-region>
      <div className="titlebar-brand" data-tauri-drag-region>
        <span className="titlebar-mark" aria-hidden="true" />
        <span className="titlebar-name" data-tauri-drag-region>Aira</span>
        {chatTitle ? <span className="titlebar-doc" data-tauri-drag-region>{chatTitle}</span> : null}
      </div>
      <div className="titlebar-controls">
        <button type="button" className="titlebar-btn" aria-label="Minimize" onClick={() => void invoke('minimize').catch(() => undefined)}>
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="M2 6h8" stroke="currentColor" strokeWidth="1.2" /></svg>
        </button>
        <button
          type="button"
          className="titlebar-btn"
          aria-label={maximized ? 'Restore' : 'Maximize'}
          onClick={() => void invoke('toggle_maximize').catch(() => undefined)}
        >
          {maximized ? (
            <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true">
              <rect x="3" y="3" width="6" height="6" fill="none" stroke="currentColor" strokeWidth="1.1" />
              <path d="M5 3V1.5h5.5V7H9" fill="none" stroke="currentColor" strokeWidth="1.1" />
            </svg>
          ) : (
            <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><rect x="2.5" y="2.5" width="7" height="7" fill="none" stroke="currentColor" strokeWidth="1.2" /></svg>
          )}
        </button>
        <button type="button" className="titlebar-btn titlebar-close" aria-label="Close" onClick={() => void invoke('hide_window').catch(() => undefined)}>
          <svg viewBox="0 0 12 12" width="12" height="12" aria-hidden="true"><path d="m3 3 6 6M9 3 3 9" stroke="currentColor" strokeWidth="1.2" /></svg>
        </button>
      </div>
    </header>
  )
}
