import type { ReactElement } from 'react'
import { Navigate, NavLink, useNavigate, useParams } from 'react-router-dom'
import { Icon, type IconName } from '../components/common/Icon'
import { TopBar } from '../components/shell/TopBar'
import { AppearanceSection } from '../components/settings/AppearanceSection'
import { AutomationSection } from '../components/settings/AutomationSection'
import { BridgeAutomationSection } from '../components/settings/BridgeAutomationSection'
import { ContextSection, TitlesSection } from '../components/settings/ContextSection'
import { DataSection, MemorySection, SkillsSection } from '../components/settings/DataSections'
import { DemoSection } from '../components/settings/DemoSection'
import { GenerationSection } from '../components/settings/GenerationSection'
import { McpSection } from '../components/settings/McpSection'
import { ImageGenerationSection, TranscriptionSection } from '../components/settings/MultimodalSections'
import { ModelsSection } from '../components/settings/ModelsSection'
import { PromptsSection } from '../components/settings/PromptsSection'
import { ProvidersSection } from '../components/settings/ProvidersSection'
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
import { bridgeConfig } from '../lib/bridge/config'
import { ConversationSearchSection, SandboxSection, WebSearchSection } from '../components/settings/ToolSections'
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
 * With a bridge connection the provider form must write to the bridge, because a
 * key kept in this page can never reach the process that calls the model.
 */
function AutomationSurface(): ReactElement {
  return bridgeConfig() ? <BridgeAutomationSection /> : <AutomationSection />
}

function ProvidersSurface(): ReactElement {
  return bridgeConfig() ? <BridgeProvidersSection /> : <ProvidersSection />
}

const GROUPS: Group[] = [
  {
    label: 'Services',
    entries: [
      { id: 'providers', label: 'Providers', icon: 'key', element: ProvidersSurface },
      { id: 'models', label: 'Models', icon: 'layers', element: bridgeConfig() ? BridgeModelsSection : ModelsSection },
    ],
  },
  {
    label: 'Responses',
    entries: [
      { id: 'system-prompts', label: 'System prompts', icon: 'file', element: bridgeConfig() ? BridgePromptsSection : PromptsSection },
      { id: 'generation', label: 'Generation', icon: 'sliders', element: bridgeConfig() ? BridgeGenerationSection : GenerationSection },
      { id: 'context', label: 'Context', icon: 'memory', element: bridgeConfig() ? BridgeContextSection : ContextSection },
      { id: 'titles', label: 'Title generation', icon: 'edit', element: bridgeConfig() ? BridgeTitlesSection : TitlesSection },
    ],
  },
  {
    label: 'Multimodal',
    entries: [
      { id: 'image-transcription', label: 'Image transcription', icon: 'image', element: bridgeConfig() ? BridgeTranscriptionSection : TranscriptionSection },
      { id: 'image-generation', label: 'Image generation', icon: 'palette', element: bridgeConfig() ? BridgeImageGenerationSection : ImageGenerationSection },
    ],
  },
  {
    label: 'Tools',
    entries: [
      { id: 'mcp', label: 'MCP', icon: 'server', element: bridgeConfig() ? BridgeMcpSection : McpSection },
      { id: 'conversation-search', label: 'Conversation search', icon: 'search', element: bridgeConfig() ? BridgeConversationSearchSection : ConversationSearchSection },
      { id: 'sandbox', label: 'Sandbox', icon: 'terminal', element: bridgeConfig() ? BridgeSandboxSection : SandboxSection },
      { id: 'web-search', label: 'Web search', icon: 'globe', element: bridgeConfig() ? BridgeWebSearchSection : WebSearchSection },
      { id: 'automation', label: 'Automation', icon: 'clock', element: AutomationSurface },
    ],
  },
  {
    label: 'Memory and data',
    entries: [
      { id: 'memory', label: 'Memory', icon: 'folder', element: bridgeConfig() ? BridgeMemorySection : MemorySection },
      { id: 'skills', label: 'Skills', icon: 'bolt', element: SkillsSection },
      { id: 'data', label: 'Data control', icon: 'download', element: bridgeConfig() ? BridgeDataSection : DataSection },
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
  // The demo controls drive the simulated backend the pages fall back to with no
  // bridge connected. With a bridge they change nothing, so the section is not
  // offered rather than shown with controls that have no effect.
  ...(bridgeConfig()
    ? []
    : [
        {
          label: 'Demo settings',
          entries: [{ id: 'demo', label: 'Demo settings', icon: 'flask' as const, element: DemoSection }],
        },
      ]),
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
