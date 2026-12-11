import type { ReactElement } from 'react'
import { Navigate, NavLink, useNavigate, useParams } from 'react-router-dom'
import { Icon, type IconName } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { AppearanceSection } from '../components/settings/AppearanceSection'
import { BridgeAutomationSection } from '../components/settings/BridgeAutomationSection'
import { SkillsSection } from '../components/settings/DataSections'
import { BridgeProvidersSection } from '../components/settings/BridgeProvidersSection'
import { BridgeDataSection } from '../components/settings/BridgeDataSection'
import { BridgeSandboxSection } from '../components/settings/BridgeSandboxSection'
import { BridgeMcpSection } from '../components/settings/BridgeMcpSection'
import { BridgeMemorySection } from '../components/settings/BridgeMemorySection'
import { BridgeRuntimeSection } from '../components/settings/BridgeRuntimeSection'
import { BridgeContextSection, BridgeConversationSearchSection, BridgeTitlesSection } from '../components/settings/BridgeResponseSections'
import { BridgeWebSearchSection } from '../components/settings/BridgeWebSearchSection'
import { BridgePromptsSection } from '../components/settings/BridgePromptsSection'
import { BridgeModelsSection } from '../components/settings/BridgeModelsSection'
import { BridgeGenerationSection } from '../components/settings/BridgeGenerationSection'
import { BridgeImageGenerationSection, BridgeTranscriptionSection } from '../components/settings/BridgeMultimodalSections'
import { useMedia } from '../lib/hooks/useMedia'
import { NotFoundPage } from './NotFound'

interface Entry {
  id: string
  label: string
  icon: IconName
  element: () => ReactElement
}

interface Group {
  label: string
  entries: Entry[]
}

/**
 * Every panel here reads and writes the runtime. The local stand-ins that used to
 * be rendered without a bridge are gone: they kept their values in this browser
 * while the runtime went on using its own, and with no bridge the app now shows
 * the no-runtime screen instead of a settings page that changed nothing.
 */
function AutomationSurface(): ReactElement {
  return <BridgeAutomationSection />
}

function ProvidersSurface(): ReactElement {
  return <BridgeProvidersSection />
}

const GROUPS: Group[] = [
  {
    label: 'Services',
    entries: [
      { id: 'providers', label: 'Providers', icon: 'key', element: ProvidersSurface },
      { id: 'models', label: 'Models', icon: 'layers', element: BridgeModelsSection },
    ],
  },
  {
    label: 'Responses',
    entries: [
      { id: 'system-prompts', label: 'System prompts', icon: 'file', element: BridgePromptsSection },
      { id: 'generation', label: 'Generation', icon: 'sliders', element: BridgeGenerationSection },
      { id: 'context', label: 'Context', icon: 'memory', element: BridgeContextSection },
      { id: 'titles', label: 'Title generation', icon: 'edit', element: BridgeTitlesSection },
    ],
  },
  {
    label: 'Multimodal',
    entries: [
      { id: 'image-transcription', label: 'Image transcription', icon: 'image', element: BridgeTranscriptionSection },
      { id: 'image-generation', label: 'Image generation', icon: 'palette', element: BridgeImageGenerationSection },
    ],
  },
  {
    label: 'Tools',
    entries: [
      { id: 'mcp', label: 'MCP', icon: 'server', element: BridgeMcpSection },
      { id: 'conversation-search', label: 'Conversation search', icon: 'search', element: BridgeConversationSearchSection },
      { id: 'sandbox', label: 'Sandbox', icon: 'terminal', element: BridgeSandboxSection },
      { id: 'web-search', label: 'Web search', icon: 'globe', element: BridgeWebSearchSection },
      { id: 'automation', label: 'Automation', icon: 'clock', element: AutomationSurface },
    ],
  },
  {
    label: 'Memory and data',
    entries: [
      { id: 'memory', label: 'Memory', icon: 'folder', element: BridgeMemorySection },
      { id: 'skills', label: 'Skills', icon: 'bolt', element: SkillsSection },
      { id: 'data', label: 'Data control', icon: 'download', element: BridgeDataSection },
    ],
  },
  {
    label: 'Runtime',
    entries: [{ id: 'runtime', label: 'Runtime settings', icon: 'server', element: BridgeRuntimeSection }],
  },
  {
    label: 'Appearance',
    entries: [{ id: 'appearance', label: 'Appearance', icon: 'palette', element: AppearanceSection }],
  },
]

const ALL = GROUPS.flatMap((g) => g.entries)
const DEFAULT_SECTION = 'providers'

function Nav({ onPick }: { onPick?: () => void }) {
  return (
    <nav className="snav" aria-label="Settings sections">
      {GROUPS.map((group) => (
        <div key={group.label} className="snav-group">
          <h2 className="snav-label">{group.label}</h2>
          <ul>
            {group.entries.map((e) => (
              <li key={e.id}>
                <NavLink to={`/settings/${e.id}`} className="snav-link" onClick={onPick}>
                  <Icon name={e.icon} size={16} />
                  <span>{e.label}</span>
                  <Icon name="chevronRight" size={14} className="snav-chevron" />
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </nav>
  )
}

export function SettingsPage() {
  const { section } = useParams()
  const wide = useMedia('(min-width: 900px)')
  const navigate = useNavigate()
  const goBack = () => navigate('/settings')
  const entry = ALL.find((e) => e.id === section)

  if (section && !entry) return <NotFoundPage />
  if (!section && wide) return <Navigate to={`/settings/${DEFAULT_SECTION}`} replace />

  const Content = entry?.element
  const showNav = wide || !entry
  const showContent = Boolean(entry)

  return (
    <div className="page settings">
      <TopBar
        title={
          !wide && entry
            ? <button type="button" className="topbar-back" onClick={goBack}><Icon name="chevronLeft" size={16} /> Settings</button>
            : <span className="topbar-plain">Settings</span>
        }
      />
      <div className="page-scroll" key={wide ? 'wide' : 'narrow'}>
        <div className="settings-grid" data-wide={wide}>
          {showNav && (
            <aside className="settings-nav">
              {!wide && <h1 className="display settings-heading">Settings</h1>}
              <Nav />
            </aside>
          )}
          {showContent && Content && (
            <section className="settings-content" aria-label={entry?.label} key={entry?.id}>
              <Content />
            </section>
          )}
        </div>
      </div>
    </div>
  )
}
