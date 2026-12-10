import { useState } from 'react'
import { useBridgeSettings } from '../../lib/bridge/settings'
import { Group, Notice, NumberField, Panel, Row, Select } from './controls'

/**
 * Sampling the bridge asks the provider for. Every control is empty by default:
 * empty means "whatever the provider does", which is different from a deliberate
 * zero, so the panel never fills a value in for you.
 */

const KEYS = [
  'generation.temperature',
  'generation.top_p',
  'generation.top_k',
  'generation.max_output_tokens',
  'generation.frequency_penalty',
  'generation.presence_penalty',
  'generation.seed',
  'generation.stop_sequences',
  'generation.service_tier',
  'generation.thinking_budget',
]

const TIERS = [
  { value: '', label: 'Provider default' },
  { value: 'standard', label: 'Standard' },
  { value: 'flex', label: 'Flex (cheaper, slower)' },
  { value: 'priority', label: 'Priority (faster, costs more)' },
]

function number(value: unknown): number | null {
  return typeof value === 'number' ? value : null
}

export function BridgeGenerationSection() {
  const { values, status, error, save } = useBridgeSettings(KEYS)
  const [stopDraft, setStopDraft] = useState<string | null>(null)
  const stops = stopDraft ?? (typeof values['generation.stop_sequences'] === 'string' ? (values['generation.stop_sequences'] as string) : '')
  const tier = typeof values['generation.service_tier'] === 'string' ? (values['generation.service_tier'] as string) : ''

  const reset = () =>
    void save({
      'generation.temperature': null,
      'generation.top_p': null,
      'generation.top_k': null,
      'generation.max_output_tokens': null,
      'generation.frequency_penalty': null,
      'generation.presence_penalty': null,
      'generation.seed': null,
      'generation.stop_sequences': '',
      'generation.service_tier': null,
      'generation.thinking_budget': null,
    })

  return (
    <Panel
      title="Generation"
      intro="How the bridge asks a model to answer. Every field starts empty, which means the provider decides; anything you set here goes out with every chat request."
    >
      {status === 'error' && <Notice tone="warn">{error ?? 'The bridge settings could not be read.'}</Notice>}
      <Group title="Sampling">
        <Row title="Temperature" hint="Lower is more predictable, higher is more varied. Empty leaves the provider default.">
          <NumberField
            label="Temperature"
            nullable
            placeholder="Provider default"
            min={0}
            max={2}
            step={0.05}
            value={number(values['generation.temperature'])}
            onChange={(v) => void save({ 'generation.temperature': v })}
          />
        </Row>
        <Row title="Top P" hint="Limits choices to the most likely words that add up to this share.">
          <NumberField
            label="Top P"
            nullable
            placeholder="Provider default"
            min={0}
            max={1}
            step={0.05}
            value={number(values['generation.top_p'])}
            onChange={(v) => void save({ 'generation.top_p': v })}
          />
        </Row>
        <Row title="Top K" hint="Only consider the K most likely words. Models that do not support it ignore it.">
          <NumberField
            label="Top K"
            nullable
            placeholder="Off"
            min={1}
            max={1000}
            step={1}
            value={number(values['generation.top_k'])}
            onChange={(v) => void save({ 'generation.top_k': v })}
          />
        </Row>
        <Row title="Maximum reply length" hint="Largest number of tokens in one reply. Empty uses the model default.">
          <NumberField
            label="Maximum reply length"
            nullable
            placeholder="Model default"
            min={1}
            max={1000000}
            step={256}
            suffix="tokens"
            value={number(values['generation.max_output_tokens'])}
            onChange={(v) => void save({ 'generation.max_output_tokens': v })}
          />
        </Row>
      </Group>

      <Group title="Repetition">
        <Row title="Frequency penalty" hint="Discourages repeating the same words.">
          <NumberField
            label="Frequency penalty"
            nullable
            placeholder="Provider default"
            min={-2}
            max={2}
            step={0.1}
            value={number(values['generation.frequency_penalty'])}
            onChange={(v) => void save({ 'generation.frequency_penalty': v })}
          />
        </Row>
        <Row title="Presence penalty" hint="Encourages new topics.">
          <NumberField
            label="Presence penalty"
            nullable
            placeholder="Provider default"
            min={-2}
            max={2}
            step={0.1}
            value={number(values['generation.presence_penalty'])}
            onChange={(v) => void save({ 'generation.presence_penalty': v })}
          />
        </Row>
        <Row title="Seed" hint="A fixed number makes repeated requests more consistent where the provider supports it.">
          <NumberField
            label="Seed"
            nullable
            placeholder="Random"
            min={0}
            max={2147483647}
            step={1}
            value={number(values['generation.seed'])}
            onChange={(v) => void save({ 'generation.seed': v })}
          />
        </Row>
        <Row title="Stop sequences" hint="One per line, up to four. Generation ends when one of them appears." stacked>
          <textarea
            className="input"
            rows={3}
            aria-label="Stop sequences"
            value={stops}
            onChange={(e) => setStopDraft(e.target.value)}
            onBlur={() => {
              if (stopDraft !== null && stopDraft !== values['generation.stop_sequences']) {
                void save({ 'generation.stop_sequences': stopDraft })
              }
              setStopDraft(null)
            }}
          />
        </Row>
      </Group>

      <Group title="Thinking">
        <Row title="Thinking token budget" hint="Caps reasoning tokens for providers that take a number. Providers without extended thinking ignore it.">
          <NumberField
            label="Thinking token budget"
            nullable
            placeholder="Provider default"
            min={1024}
            max={128000}
            step={1024}
            value={number(values['generation.thinking_budget'])}
            onChange={(v) => void save({ 'generation.thinking_budget': v })}
          />
        </Row>
        <p className="muted">
          Anthropic pins temperature to 1 and raises the reply cap to leave room above the budget when this is set,
          because its API counts reasoning inside the reply limit.
        </p>
      </Group>

      <Group title="Service">
        <Row title="Service tier" hint="Where a provider offers tiers, this chooses between price and speed." htmlFor="bridge-service-tier">
          <Select
            id="bridge-service-tier"
            label="Service tier"
            value={tier}
            options={TIERS}
            onChange={(v) => void save({ 'generation.service_tier': v === '' ? null : v })}
          />
        </Row>
      </Group>

      <button type="button" className="btn btn-sm" onClick={reset}>
        Use provider defaults everywhere
      </button>
    </Panel>
  )
}
