import { useCallback, useEffect, useMemo, useState } from 'react'
import { ApiError } from '../../lib/api'
import { useChatDensity } from '../../lib/bridge/density'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { EmptyState } from '../common/States'
import { Group, Notice, Panel, Row, NumberField, Segmented, Select, Switch } from './controls'

/**
 * The bridge declares its own settings: key, section, kind, label, description and
 * the choices a value may take. The web had no way to read them, so every runtime
 * setting the bridge supports was invisible and the local panels beside this one
 * only changed this tab. This renders whatever the bridge declares, and writes
 * changes back to it, so a setting the runtime offers is a setting that works.
 */
interface Definition {
  key: string
  section: string
  default: unknown
  applies: string
  kind: string
  label: string
  description: string
  choices: Array<[unknown, string]>
  nullable: boolean
  minimum: number | null
  maximum: number | null
}

interface Snapshot {
  key: string
  value: unknown
  revision: number
  applies: string
}

const SECTION_LABELS: Record<string, string> = {
  general: 'General',
  appearance: 'Appearance',
  workspace: 'Workspace',
  providers: 'Providers',
  routing: 'Routing',
  memory: 'Memory',
  permissions: 'Permissions',
  mcp_skills: 'MCP and skills',
  computer_terminal: 'Computer and terminal',
  privacy_diagnostics: 'Privacy and diagnostics',
  generation: 'Generation',
  resilience: 'Resilience',
  agent: 'Agent',
  network: 'Network',
}

const ORDER = Object.keys(SECTION_LABELS)

/** What a saved setting needs before it changes anything.
 *
 * The panel saves a value as soon as it is changed, and most settings are read on
 * the next turn. The rest wait for a new run, a new sandbox or a restart, and
 * saying so is the difference between a control that works and one that looks
 * broken because nothing happened.
 */
const APPLIES_HINT: Record<string, string> = {
  next_run: 'Takes effect from the next run.',
  next_provider_call: 'Takes effect on the next provider call.',
  next_machine: 'Takes effect the next time a chat starts its computer.',
  next_artifact: 'Takes effect on the next file the agent writes.',
  next_restore: 'Takes effect on the next restore.',
  next_retry: 'Takes effect on the next retry.',
  next_background_job: 'Takes effect on the next background job.',
  restart_or_unlock: 'Takes effect after Aira restarts or you unlock the keyring again.',
}

function sectionLabel(section: string): string {
  return SECTION_LABELS[section] ?? section.replace(/_/g, ' ')
}

function control(def: Definition, value: unknown, save: (next: unknown) => void, disabled: boolean) {
  const label = def.label || def.key
  if (def.kind === 'bool') {
    return <Switch checked={Boolean(value)} onChange={save} label={label} disabled={disabled} />
  }
  if (def.kind === 'enum' || def.choices.length > 0) {
    const options = def.choices.map(([choiceValue, choiceLabel]) => ({ value: String(choiceValue), label: choiceLabel }))
    if (options.length <= 4) {
      return (
        <Segmented
          value={String(value)}
          options={options}
          label={label}
          disabled={disabled}
          onChange={(next) => {
            const match = def.choices.find(([choiceValue]) => String(choiceValue) === next)
            save(match ? match[0] : next)
          }}
        />
      )
    }
    return (
      <Select
        value={String(value)}
        options={options}
        label={label}
        disabled={disabled}
        onChange={(next) => {
          const match = def.choices.find(([choiceValue]) => String(choiceValue) === next)
          save(match ? match[0] : next)
        }}
      />
    )
  }
  if (def.kind === 'int' || def.kind === 'float') {
    return (
      <NumberField
        value={typeof value === 'number' ? value : null}
        min={def.minimum ?? 0}
        max={def.maximum ?? 1_000_000}
        step={def.kind === 'float' ? 0.1 : 1}
        label={label}
        nullable={def.nullable}
        disabled={disabled}
        onChange={(next) => save(next)}
      />
    )
  }
  if (def.kind === 'multiline_text') {
    return (
      <textarea
        className="input"
        rows={4}
        aria-label={label}
        value={typeof value === 'string' ? value : ''}
        disabled={disabled}
        onChange={(event) => save(event.target.value)}
      />
    )
  }
  return (
    <input
      className="input"
      type={def.kind === 'url' ? 'url' : 'text'}
      aria-label={label}
      value={typeof value === 'string' ? value : ''}
      disabled={disabled}
      onChange={(event) => save(event.target.value)}
    />
  )
}

export function BridgeRuntimeSection() {
  const config = useMemo(() => bridgeConfig(), [])
  const [definitions, setDefinitions] = useState<Definition[]>([])
  const [values, setValues] = useState<Record<string, unknown>>({})
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading')
  const [error, setError] = useState<string | undefined>()
  const [saving, setSaving] = useState<string | null>(null)
  const [saved, setSaved] = useState<string | null>(null)

  const load = useCallback(async () => {
    if (!config) return
    setStatus('loading')
    setError(undefined)
    try {
      const body = await bridgeFetch<{ definitions: Definition[]; settings: Snapshot[] }>(config, '/api/settings')
      const next: Record<string, unknown> = {}
      for (const snapshot of body.settings) next[snapshot.key] = snapshot.value
      for (const definition of body.definitions) {
        if (!(definition.key in next)) next[definition.key] = definition.default
      }
      setDefinitions(body.definitions)
      setValues(next)
      setStatus('ready')
    } catch (failure) {
      setStatus('error')
      setError(failure instanceof ApiError ? failure.message : 'The bridge did not answer.')
    }
  }, [config])

  useEffect(() => {
    void load()
  }, [load])

  const save = useCallback(
    async (key: string, next: unknown) => {
      if (!config) return
      const previous = values[key]
      setValues((current) => ({ ...current, [key]: next }))
      setSaving(key)
      setError(undefined)
      try {
        await bridgeFetch<unknown>(config, '/api/settings', {
          method: 'PUT',
          body: JSON.stringify({ values: { [key]: next } }),
        })
        // A setting the shell applies itself has to follow a change made here.
        if (key === 'appearance.chat_density') void useChatDensity.getState().load(true)
        setSaved(key)
        window.setTimeout(() => setSaved((current) => (current === key ? null : current)), 1600)
      } catch (failure) {
        setValues((current) => ({ ...current, [key]: previous }))
        setError(failure instanceof ApiError ? failure.message : 'That setting was not saved.')
      } finally {
        setSaving(null)
      }
    },
    [config, values],
  )

  if (!config) {
    return (
      <Panel title="Runtime settings" intro="These settings belong to the Aira runtime.">
        <Notice>Runtime settings belong to the Aira runtime, which is not connected. They cannot be read or changed here until it is.</Notice>
      </Panel>
    )
  }

  if (status === 'loading') {
    return (
      <Panel title="Runtime settings" intro="Read from the Aira bridge.">
        <p className="muted desc">Reading the runtime's settings.</p>
      </Panel>
    )
  }

  if (status === 'error') {
    return (
      <Panel title="Runtime settings" intro="Read from the Aira bridge.">
        <Notice tone="warn">{error ?? 'The bridge did not answer.'}</Notice>
        <button type="button" className="btn btn-sm" onClick={() => void load()}>Try again</button>
      </Panel>
    )
  }

  if (definitions.length === 0) {
    return (
      <Panel title="Runtime settings" intro="Read from the Aira bridge.">
        <EmptyState title="No runtime settings" body="This bridge does not declare any settings." />
      </Panel>
    )
  }

  const bySection = new Map<string, Definition[]>()
  for (const definition of definitions) {
    bySection.set(definition.section, [...(bySection.get(definition.section) ?? []), definition])
  }
  const sections = [...bySection.keys()].sort((a, b) => {
    const left = ORDER.indexOf(a)
    const right = ORDER.indexOf(b)
    return (left === -1 ? ORDER.length : left) - (right === -1 ? ORDER.length : right)
  })

  return (
    <Panel
      title="Runtime settings"
      intro="These are the bridge's own settings. A change is saved to the runtime as soon as you make it."
    >
      {error && <Notice tone="warn">{error}</Notice>}
      {sections.map((section) => (
        <Group key={section} title={sectionLabel(section)}>
          {bySection.get(section)!.map((definition) => (
            <Row
              key={definition.key}
              title={definition.label || definition.key}
              hint={[definition.description, APPLIES_HINT[definition.applies], saved === definition.key ? 'Saved.' : undefined].filter(Boolean).join(' ') || undefined}
              // A multi-line text field cannot sit in the right-hand column: it
              // keeps its own width there and runs past the panel, over the row
              // below. Stacked, it takes the row's full width as it should.
              stacked={definition.kind === 'multiline_text'}
            >
              {control(definition, values[definition.key], (next) => void save(definition.key, next), saving === definition.key)}
            </Row>
          ))}
        </Group>
      ))}
    </Panel>
  )
}
