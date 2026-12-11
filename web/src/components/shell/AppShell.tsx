import { useEffect } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { bridgeConfig } from '../../lib/bridge/config'
import { applyDensity, useChatDensity } from '../../lib/bridge/density'
import { useCustomization } from '../../lib/bridge/customization'
import { useUi } from '../../lib/store/ui'
import { Toasts } from '../common/Toasts'
import { desktopEndpoint, isDesktopShell, type DroppedFile, type RefusedFile } from '../../lib/desktop'
import { useDrops } from '../../lib/store/drops'
import { TitleBar } from './TitleBar'
import { BridgeStatus } from './BridgeStatus'
import { RuntimeStartup } from './RuntimeStartup'
import { CommandPalette } from './CommandPalette'
import { Inspector } from './Inspector'
import { SetupScreen } from './SetupScreen'
import { Sidebar } from './Sidebar'

export function AppShell() {
  const inspectorOpen = useUi((s) => s.inspectorOpen)
  const toast = useUi((s) => s.toast)
  const pushDrops = useDrops((s) => s.push)
  const { pathname } = useLocation()
  const onThread = pathname.startsWith('/c/')
  // Both a thread and a new chat can take a dropped file; other pages cannot.
  const canAttach = onThread || pathname === '/'
  const loadProfile = useCustomization((s) => s.load)
  const loaded = useCustomization((s) => s.loaded)
  const setupDone = useCustomization((s) => s.onboarding?.complete ?? true)
  const density = useChatDensity((s) => s.density)
  const loadDensity = useChatDensity((s) => s.load)

  useEffect(() => {
    if (bridgeConfig()) void loadProfile()
  }, [loadProfile])

  useEffect(() => void loadDensity(), [loadDensity])

  // A file dropped on the window is answered either way: it lands in the open
  // chat's composer, or the window says why it did not.
  useEffect(() => {
    if (!isDesktopShell()) return
    let live = true
    let stop: Array<() => void> = []
    void (async () => {
      try {
        const { listen } = await import('@tauri-apps/api/event')
        const onFiles = await listen<DroppedFile[]>('aira:files-dropped', (event) => {
          const files = event.payload ?? []
          if (!files.length) return
          // A new chat has a composer too; any other page has nowhere to put it.
          if (!canAttach) {
            toast('Open a chat first, then drop the file onto the window.', 'error')
            return
          }
          pushDrops(
            files.map((file) => ({
              id: crypto.randomUUID?.() ?? `${file.name}-${file.size}`,
              name: file.name,
              size: file.size,
              mime: file.mime || 'text/plain',
              text: file.text ?? '',
              base64: file.base64,
            })),
          )
          toast(files.length === 1 ? `${files[0].name} is ready to send with this message.` : `${files.length} files are ready to send.`)
        })
        const onRefused = await listen<RefusedFile[]>('aira:files-refused', (event) => {
          for (const item of event.payload ?? []) toast(`${item.name} was not attached. ${item.reason}`, 'error')
        })
        if (live) stop = [onFiles, onRefused]
        else {
          onFiles()
          onRefused()
        }
      } catch {
        /* not in the shell, or an event bridge too old to listen: nothing to do */
      }
    })()
    return () => {
      live = false
      for (const off of stop) off()
    }
  }, [canAttach, pushDrops, toast])
  useEffect(() => applyDensity(density), [density])

  // In the shell there is no runtime-less mode: the demo store is for a browser
  // tab. No endpoint at all means the sidecar never started, and that is a
  // failure worth naming rather than a demo worth showing.
  if (isDesktopShell() && !desktopEndpoint()) return <RuntimeStartup />

  // First run is a page, not a dialog: nothing behind it is set up yet.
  if (!loaded || !setupDone) {
    return (
      <div className="setup-shell">
        <main id="main" tabIndex={-1}>
          {loaded ? <SetupScreen /> : null}
        </main>
        <Toasts />
      </div>
    )
  }
  return (
    <div className="shell" data-inspector={onThread && inspectorOpen ? 'open' : 'closed'} data-desktop={isDesktopShell() ? 'true' : undefined}>
      <TitleBar />
      <BridgeStatus />
      <a href="#main" className="skip-link">Skip to content</a>
      <Sidebar />
      <main id="main" className="main" tabIndex={-1}>
        <div className="route-view" key={pathname}>
          <Outlet />
        </div>
      </main>
      {onThread && <Inspector />}
      <CommandPalette />
      <Toasts />
    </div>
  )
}
