import { Outlet, useLocation } from 'react-router-dom'
import { useUi } from '../../lib/store/ui'
import { Toasts } from '../common/Toasts'
import { CommandPalette } from './CommandPalette'
import { Inspector } from './Inspector'
import { Sidebar } from './Sidebar'

export function AppShell() {
  const inspectorOpen = useUi((s) => s.inspectorOpen)
  const { pathname } = useLocation()
  const onThread = pathname.startsWith('/c/')
  return (
    <div className="shell" data-inspector={onThread && inspectorOpen ? 'open' : 'closed'}>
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
