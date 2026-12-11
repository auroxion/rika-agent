import { useEffect } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import { AppShell } from './components/shell/AppShell'
import { NoRuntime } from './components/shell/NoRuntime'
import { bridgeConfig } from './lib/bridge/config'
import { useSettings } from './lib/store/settings'
import { useUi } from './lib/store/ui'
import { ShortcutsSheet } from './components/shell/ShortcutsSheet'
import { useNavigate } from 'react-router-dom'
import { BotDetailPage } from './pages/BotDetail'
import { BotsPage } from './pages/Bots'
import { NewChatPage } from './pages/NewChat'
import { NotFoundPage } from './pages/NotFound'
import { ProjectDetailPage } from './pages/ProjectDetail'
import { ProjectsPage } from './pages/Projects'
import { SettingsPage } from './pages/Settings'
import { SkillsPage } from './pages/Skills'
import { ThreadPage } from './pages/Thread'

export function App() {
  const theme = useSettings((s) => s.appearance.theme)
  const textSize = useSettings((s) => s.appearance.textSize)
  const setPalette = useUi((s) => s.setPaletteOpen)

  useEffect(() => {
    const root = document.documentElement
    if (theme === 'system') root.removeAttribute('data-theme')
    else root.setAttribute('data-theme', theme)
  }, [theme])

  useEffect(() => {
    document.documentElement.dataset.textSize = textSize
  }, [textSize])

  const navigate = useNavigate()

  // The tray's "New chat" asks the page to navigate rather than knowing the router.
  useEffect(() => {
    const onNewChat = () => navigate('/')
    window.addEventListener('aira:new-chat', onNewChat)
    return () => window.removeEventListener('aira:new-chat', onNewChat)
  }, [navigate])

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const typing = event.target instanceof HTMLElement
        && (event.target.tagName === 'INPUT' || event.target.tagName === 'TEXTAREA' || event.target.isContentEditable)
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setPalette(!useUi.getState().paletteOpen)
        return
      }
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'n') {
        event.preventDefault()
        navigate('/')
        return
      }
      if ((event.ctrlKey || event.metaKey) && event.key === '/') {
        event.preventDefault()
        useUi.getState().setShortcutsOpen(!useUi.getState().shortcutsOpen)
        return
      }
      // `?` is Shift+/ on most layouts, so read the character rather than the key. The
      // composer holds focus almost all the time, so an empty one still counts as
      // "not typing": a question mark there opens this list instead of starting a message.
      const emptyField = typing && (event.target as HTMLInputElement | HTMLTextAreaElement).value === ''
      if (event.key === '?' && (!typing || emptyField) && !event.metaKey && !event.ctrlKey) {
        event.preventDefault()
        useUi.getState().setShortcutsOpen(!useUi.getState().shortcutsOpen)
        return
      }
      if (event.key === 'Escape' && useUi.getState().shortcutsOpen) {
        event.preventDefault()
        useUi.getState().setShortcutsOpen(false)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [navigate, setPalette])

  // Without a runtime there is no app to show: every surface here reads from it.
  if (!bridgeConfig()) return <NoRuntime />

  return (
    <>
      <ShortcutsSheet />
      <Routes>
        <Route element={<AppShell />}>
          <Route index element={<NewChatPage />} />
          <Route path="c/:chatId" element={<ThreadPage />} />
          <Route path="projects" element={<ProjectsPage />} />
          <Route path="projects/:projectId" element={<ProjectDetailPage />} />
          <Route path="skills" element={<SkillsPage />} />
          <Route path="settings" element={<SettingsPage />} />
          <Route path="settings/:section" element={<SettingsPage />} />
          <Route path="bots" element={<BotsPage />} />
          <Route path="bots/new" element={<Navigate to="/bots?new=1" replace />} />
          <Route path="bots/:botId" element={<BotDetailPage />} />
          <Route path="*" element={<NotFoundPage />} />
        </Route>
      </Routes>
    </>
  )
}
