import { useEffect } from 'react'
import { Outlet, useLocation } from 'react-router-dom'
import { bridgeConfig } from '../../lib/bridge/config'
import { applyDensity, useChatDensity } from '../../lib/bridge/density'
import { useCustomization } from '../../lib/bridge/customization'
import { useUi } from '../../lib/store/ui'
import { Toasts } from '../common/Toasts'
import { desktopEndpoint, isDesktopShell } from '../../lib/desktop'
import { TitleBar } from './TitleBar'
import { BridgeStatus } from './BridgeStatus'
import { RuntimeStartup } from './RuntimeStartup'
import { CommandPalette } from './CommandPalette'
import { Inspector } from './Inspector'
import { SetupScreen } from './SetupScreen'
import { Sidebar } from './Sidebar'

export function AppShell() {
  const inspectorOpen = useUi((s) => s.inspectorOpen)
  const { pathname } = useLocation()
  const onThread = pathname.startsWith('/c/')
  const loadProfile = useCustomization((s) => s.load)
  const loaded = useCustomization((s) => s.loaded)
  const setupDone = useCustomization((s) => s.onboarding?.complete ?? true)
  const density = useChatDensity((s) => s.density)
  const loadDensity = useChatDensity((s) => s.load)

  useEffect(() => {
    if (bridgeConfig()) void loadProfile()
  }, [loadProfile])

  useEffect(() => void loadDensity(), [loadDensity])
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
