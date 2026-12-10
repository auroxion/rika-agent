import type { ReactNode } from 'react'
import { useUi } from '../../lib/store/ui'
import { Icon } from '../common/Icon'

interface Props {
  title?: ReactNode
  children?: ReactNode
}

export function TopBar({ title, children }: Props) {
  const setSidebarOpen = useUi((s) => s.setSidebarOpen)
  return (
    <header className="topbar">
      <button type="button" className="icon-btn menu-btn" aria-label="Open sidebar" onClick={() => setSidebarOpen(true)}>
        <Icon name="menu" />
      </button>
      <div className="topbar-title">{title}</div>
      <div className="topbar-actions">{children}</div>
    </header>
  )
}
