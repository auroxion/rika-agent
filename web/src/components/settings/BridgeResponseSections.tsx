import { useEffect, useMemo, useState } from 'react'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { useBridgeSettings } from '../../lib/bridge/settings'
import { Group, Notice, NumberField, Panel, Row, Segmented, Select, Slider, Switch } from './controls'

/**
 * The response panels below write the bridge's own settings instead of this tab's
 * storage. Before this, "Generate titles" and the chat-search scope looked like
 * they worked and changed nothing, because the process that runs the model never
 * read them.
 */

interface ProviderProfile {
  provider_id: string
  display_name: string
  models: Array<{ model_id: string; capabilities: string[] }>
}

function useChatModels() {
  const config = useMemo(() => bridgeConfig(), [])
  const [options, setOptions] = useState<Array<{ value: string; label: string }>>([])
  useEffect(() => {
    if (!config) return
    let live = true
    void (async () => {
      try {
        const body = await bridgeFetch<{ profiles: ProviderProfile[] }>(config, '/api/providers')
        if (!live) return
        const next: Array<{ value: string; label: string }> = []
        for (const profile of body.profiles ?? []) {
          for (const model of profile.models ?? []) {
            if (model.capabilities.length > 0 && !model.capabilities.includes('chat')) continue
            next.push({
              value: `${profile.provider_id}/${model.model_id}`,
              label: `${model.model_id} · ${profile.display_name}`,
            })
          }
        }
        setOptions(next)
      } catch {
        if (live) setOptions([])
      }
    })()
    return () => {
      live = false
    }
  }, [config])
  return options
}

export function BridgeTitlesSection() {
  const { values, status, error, save } = useBridgeSettings([
    'titles.enabled',
    'titles.prompt',
    'titles.max_words',
    'titles.provider_id',
    'titles.model_id',
  ])
  const models = useChatModels()
  const enabled = values['titles.enabled'] !== false
  const prompt = typeof values['titles.prompt'] === 'string' ? (values['titles.prompt'] as string) : ''
  const maxWords = typeof values['titles.max_words'] === 'number' ? (values['titles.max_words'] as number) : 6
  const providerId = typeof values['titles.provider_id'] === 'string' ? (values['titles.provider_id'] as string) : ''
  const modelId = typeof values['titles.model_id'] === 'string' ? (values['titles.model_id'] as string) : ''
  const pinned = providerId && modelId ? `${providerId}/${modelId}` : ''
  const [draft, setDraft] = useState<string | null>(null)

  return (
    <Panel title="Title generation" intro="Names a chat after its first message, using the bridge's own model call.">
      {status === 'error' && <Notice tone="warn">{error ?? 'The bridge settings could not be read.'}</Notice>}
      <Group>
        <Row title="Generate titles" hint="When off, new chats stay named New chat until you rename them.">
          <Switch label="Generate titles" checked={enabled} onChange={(v) => void save({ 'titles.enabled': v })} />
        </Row>
        <Row title="Model" hint="A small, fast model is enough." htmlFor="bridge-title-model" disabled={!enabled}>
          <Select
            id="bridge-title-model"
            label="Title model"
            disabled={!enabled}
            value={pinned}
            options={[{ value: '', label: 'Same as the chat model' }, ...models]}
            onChange={(value) => {
              const [provider, model] = value.split('/')
              void save({
                'titles.provider_id': value ? provider : null,
                'titles.model_id': value ? model : null,
              })
            }}
          />
        </Row>
        <Row title="Longest title" hint="In words." disabled={!enabled}>
          <NumberField
            label="Longest title"
            min={2}
            max={12}
            suffix="words"
            disabled={!enabled}
            value={maxWords}
            onChange={(v) => void save({ 'titles.max_words': v ?? 6 })}
          />
        </Row>
        <div className="field">
          <label htmlFor="bridge-title-prompt">Prompt</label>
          <textarea
            id="bridge-title-prompt"
            className="textarea mono"
            rows={4}
            maxLength={2000}
            disabled={!enabled}
            value={draft ?? prompt}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => {
              if (draft === null || draft === prompt) return
              void save({ 'titles.prompt': draft }).then(() => setDraft(null))
            }}
          />
          <p className="muted">Keep <span className="mono">{'{conversation}'}</span> where the first exchange should go.</p>
        </div>
      </Group>
    </Panel>
  )
}

const SCOPES: Array<{ value: 'current' | 'project' | 'all'; label: string }> = [
  { value: 'current', label: 'This chat' },
  { value: 'project', label: 'This project' },
  { value: 'all', label: 'Everything' },
]

export function BridgeConversationSearchSection() {
  const { values, status, error, save } = useBridgeSettings([
    'tools.conversation_search',
    'tools.conversation_search_scope',
    'tools.conversation_search_max_results',
  ])
  const enabled = values['tools.conversation_search'] === true
  const scope = (values['tools.conversation_search_scope'] as 'current' | 'project' | 'all') ?? 'current'
  const maxResults =
    typeof values['tools.conversation_search_max_results'] === 'number'
      ? (values['tools.conversation_search_max_results'] as number)
      : 10

  return (
    <Panel
      title="Conversation search"
      intro="Gives Aira a tool for reading your earlier chats, run by the bridge against the conversations it stored."
    >
      {status === 'error' && <Notice tone="warn">{error ?? 'The bridge settings could not be read.'}</Notice>}
      <Group>
        <Row title="Search past conversations" hint="Off by default: the tool is only offered when you allow it.">
          <Switch
            label="Search past conversations"
            checked={enabled}
            onChange={(v) => void save({ 'tools.conversation_search': v })}
          />
        </Row>
        <Row title="Where to look" disabled={!enabled}>
          <Segmented
            label="Search scope"
            disabled={!enabled}
            value={scope}
            options={SCOPES}
            onChange={(v) => void save({ 'tools.conversation_search_scope': v })}
          />
        </Row>
        <Row title="Results per search" hint="More results give more context and use more tokens." disabled={!enabled}>
          <NumberField
            label="Results per search"
            min={1}
            max={20}
            disabled={!enabled}
            value={maxResults}
            onChange={(v) => void save({ 'tools.conversation_search_max_results': v ?? 10 })}
          />
        </Row>
      </Group>
    </Panel>
  )
}

export function BridgeContextSection() {
  const { values, status, error, save } = useBridgeSettings([
    'context.auto_compact',
    'context.threshold_percent',
    'context.keep_recent_messages',
  ])
  const compacting = values['context.auto_compact'] !== false
  const threshold =
    typeof values['context.threshold_percent'] === 'number' ? (values['context.threshold_percent'] as number) : 60
  const keepRecent =
    typeof values['context.keep_recent_messages'] === 'number'
      ? (values['context.keep_recent_messages'] as number)
      : 8

  return (
    <Panel
      title="Context"
      intro="What the bridge sends with each request, and what it does when a conversation gets long."
    >
      {status === 'error' && <Notice tone="warn">{error ?? 'The bridge settings could not be read.'}</Notice>}
      <Group title="Window">
        <Row title="Recent messages kept word for word" hint="Compaction never touches the latest messages.">
          <NumberField
            label="Recent messages kept"
            min={2}
            max={40}
            value={keepRecent}
            onChange={(v) => void save({ 'context.keep_recent_messages': v ?? 8 })}
          />
        </Row>
        <p className="muted">
          The window itself comes from the model the bridge routes to, so the smaller of the two wins.
        </p>
      </Group>
      <Group title="Automatic compaction">
        <Row title="Compact long conversations" hint="Older messages are replaced by a summary so the chat can keep going.">
          <Switch label="Compact long conversations" checked={compacting} onChange={(v) => void save({ 'context.auto_compact': v })} />
        </Row>
        <Row title="Start at" hint={`Compaction begins once the request is about ${threshold}% of the window.`} disabled={!compacting}>
          <Slider
            label="Compaction threshold"
            min={50}
            max={95}
            step={5}
            disabled={!compacting}
            value={threshold}
            format={(v) => `${v}%`}
            onChange={(v) => void save({ 'context.threshold_percent': v })}
          />
        </Row>
        {!compacting && (
          <Notice tone="warn">With compaction off, a conversation that outgrows the window fails with an error.</Notice>
        )}
      </Group>
    </Panel>
  )
}
