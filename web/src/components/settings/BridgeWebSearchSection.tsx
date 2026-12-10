import { useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { useBridgeSettings } from '../../lib/bridge/settings'
import { Group, Notice, NumberField, Panel, Row, Segmented, Select, Switch } from './controls'

/**
 * Web search as the bridge runs it: the provider, the result count and the depth
 * are settings the runtime reads, and the key is written to the OS keyring under
 * the name the bridge looks up, so a key entered here is one the tool can use.
 */
const PROVIDERS: Array<{ value: string; label: string }> = [
  { value: 'duckduckgo', label: 'DuckDuckGo (no key)' },
  { value: 'tavily', label: 'Tavily' },
  { value: 'brave', label: 'Brave Search' },
  { value: 'serper', label: 'Serper (Google)' },
  { value: 'exa', label: 'Exa' },
  { value: 'searxng', label: 'SearXNG (self hosted)' },
]

const KEYED = new Set(['tavily', 'brave', 'serper', 'exa'])

export function BridgeWebSearchSection() {
  const config = useMemo(() => bridgeConfig(), [])
  const { values, status, error, save } = useBridgeSettings([
    'tools.web_search',
    'tools.web_search_provider',
    'tools.web_search_max_results',
    'tools.web_search_depth',
    'tools.web_search_base_url',
  ])
  const enabled = values['tools.web_search'] !== false
  const provider = typeof values['tools.web_search_provider'] === 'string' ? (values['tools.web_search_provider'] as string) : 'duckduckgo'
  const maxResults =
    typeof values['tools.web_search_max_results'] === 'number' ? (values['tools.web_search_max_results'] as number) : 5
  const depth = values['tools.web_search_depth'] === 'advanced' ? 'advanced' : 'basic'
  const baseUrl = typeof values['tools.web_search_base_url'] === 'string' ? (values['tools.web_search_base_url'] as string) : ''

  const [keyDraft, setKeyDraft] = useState('')
  const [keyState, setKeyState] = useState<'unknown' | 'saved' | 'missing'>('unknown')
  const [keyBusy, setKeyBusy] = useState(false)
  const [keyError, setKeyError] = useState<string | undefined>()
  const [baseDraft, setBaseDraft] = useState<string | null>(null)

  useEffect(() => {
    if (!config || !KEYED.has(provider)) {
      setKeyState('unknown')
      return
    }
    let live = true
    void (async () => {
      try {
        const body = await bridgeFetch<{ present: boolean }>(
          config,
          `/api/keyring/status?key_name=${encodeURIComponent(`websearch-${provider}`)}`,
        )
        if (live) setKeyState(body.present ? 'saved' : 'missing')
      } catch {
        if (live) setKeyState('unknown')
      }
    })()
    return () => {
      live = false
    }
  }, [config, provider])

  const storeKey = async () => {
    if (!config || !keyDraft.trim()) return
    setKeyBusy(true)
    setKeyError(undefined)
    try {
      await bridgeFetch<{ credential_reference: string }>(config, '/api/keyring/store', {
        method: 'PUT',
        body: JSON.stringify({
          service: 'aira-desktop',
          key_name: `websearch-${provider}`,
          raw_key: keyDraft.trim(),
        }),
      })
      setKeyDraft('')
      setKeyState('saved')
    } catch (failure) {
      setKeyError(failure instanceof ApiError ? failure.message : 'The key could not be stored.')
    } finally {
      setKeyBusy(false)
    }
  }

  return (
    <Panel title="Web search" intro="Lets Aira look things up and cite what it finds, using the service you pick here.">
      {status === 'error' && <Notice tone="warn">{error ?? 'The bridge settings could not be read.'}</Notice>}
      <Group>
        <Row title="Search the web" hint="When off, the tool is refused and answers come from the model and your files.">
          <Switch label="Search the web" checked={enabled} onChange={(v) => void save({ 'tools.web_search': v })} />
        </Row>
        <Row title="Search service" htmlFor="bridge-search-provider" disabled={!enabled}>
          <Select
            id="bridge-search-provider"
            label="Search service"
            disabled={!enabled}
            value={provider}
            options={PROVIDERS}
            onChange={(v) => void save({ 'tools.web_search_provider': v })}
          />
        </Row>
        {enabled && KEYED.has(provider) && (
          <div className="field">
            <label htmlFor="bridge-search-key">API key for {PROVIDERS.find((p) => p.value === provider)?.label}</label>
            <input
              id="bridge-search-key"
              className="input mono"
              type="password"
              spellCheck={false}
              autoComplete="off"
              placeholder={keyState === 'saved' ? 'Saved in the OS keyring' : 'Paste the key'}
              value={keyDraft}
              onChange={(e) => setKeyDraft(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') void storeKey()
              }}
            />
            <div className="actions">
              <button type="button" className="btn btn-sm" disabled={keyBusy || !keyDraft.trim()} onClick={() => void storeKey()}>
                {keyBusy ? 'Saving' : 'Save key'}
              </button>
              {keyState === 'missing' && <span className="field-hint">No key stored yet; searches will be refused until you add one.</span>}
            </div>
            {keyError && <p className="field-error" role="alert">{keyError}</p>}
          </div>
        )}
        {enabled && provider === 'searxng' && (
          <div className="field">
            <label htmlFor="bridge-searx-url">Instance address</label>
            <input
              id="bridge-searx-url"
              className="input mono"
              spellCheck={false}
              placeholder="https://search.example.org"
              value={baseDraft ?? baseUrl}
              onChange={(e) => setBaseDraft(e.target.value)}
              onBlur={() => {
                if (baseDraft === null || baseDraft === baseUrl) return
                void save({ 'tools.web_search_base_url': baseDraft.trim() }).then(() => setBaseDraft(null))
              }}
            />
          </div>
        )}
        <Row title="Results per search" disabled={!enabled}>
          <NumberField
            label="Results per search"
            min={1}
            max={10}
            disabled={!enabled}
            value={maxResults}
            onChange={(v) => void save({ 'tools.web_search_max_results': v ?? 5 })}
          />
        </Row>
        <Row title="Depth" hint="Advanced reads more of each page where the service supports it." disabled={!enabled}>
          <Segmented
            label="Search depth"
            disabled={!enabled}
            value={depth}
            options={[
              { value: 'basic', label: 'Basic' },
              { value: 'advanced', label: 'Advanced' },
            ]}
            onChange={(v) => void save({ 'tools.web_search_depth': v })}
          />
        </Row>
      </Group>
    </Panel>
  )
}
