import { useState } from 'react'
import type { FallbackTrigger, ServiceTier, ThinkingEffort } from '../../lib/settings/schema'
import { DEFAULT_SETTINGS } from '../../lib/settings/schema'
import { describeRef } from '../../lib/store/models'
import { useSettings } from '../../lib/store/settings'
import { Icon } from '../common/Icon'
import { Group, ModelSelect, NumberField, Panel, Row, Segmented, Select, Slider, Switch, TokenList } from './controls'

const TIERS: Array<{ value: ServiceTier; label: string }> = [
  { value: 'auto', label: 'Automatic' },
  { value: 'standard', label: 'Standard' },
  { value: 'flex', label: 'Flex (cheaper, slower)' },
  { value: 'priority', label: 'Priority (faster, costs more)' },
]

const EFFORTS: Array<{ value: ThinkingEffort; label: string }> = [
  { value: 'minimal', label: 'Minimal' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
]

const TRIGGERS: Array<{ value: FallbackTrigger; label: string }> = [
  { value: 'rate_limit', label: 'Rate limit reached' },
  { value: 'server_error', label: 'Server error' },
  { value: 'timeout', label: 'No answer in time' },
  { value: 'context_length', label: 'Conversation too long for the model' },
]

function FallbackModels() {
  const fallback = useSettings((s) => s.generation.fallback)
  const customProviders = useSettings((s) => s.customProviders)
  const patch = useSettings((s) => s.patch)
  const [pick, setPick] = useState<string | null>(null)
  const set = (models: string[]) => patch('generation', { fallback: { ...fallback, models } })
  const move = (index: number, by: -1 | 1) => {
    const next = [...fallback.models]
    const target = index + by
    if (target < 0 || target >= next.length) return
    ;[next[index], next[target]] = [next[target] as string, next[index] as string]
    set(next)
  }
  return (
    <div className="fallbacks">
      {fallback.models.length > 0 && (
        <ol className="orderlist" aria-label="Fallback order">
          {fallback.models.map((ref, i) => (
            <li key={ref} className="orderrow">
              <span className="mono muted orderrow-n">{i + 1}</span>
              <span className="orderrow-name">{describeRef(ref, customProviders)}</span>
              <span className="orderrow-actions">
                <button type="button" className="icon-btn" aria-label="Move up" disabled={i === 0} onClick={() => move(i, -1)}><Icon name="chevronDown" size={14} style={{ transform: 'rotate(180deg)' }} /></button>
                <button type="button" className="icon-btn" aria-label="Move down" disabled={i === fallback.models.length - 1} onClick={() => move(i, 1)}><Icon name="chevronDown" size={14} /></button>
                <button type="button" className="icon-btn" aria-label={`Remove ${ref}`} onClick={() => set(fallback.models.filter((r) => r !== ref))}><Icon name="close" size={14} /></button>
              </span>
            </li>
          ))}
        </ol>
      )}
      <div className="tokenlist-add">
        <ModelSelect label="Add a fallback model" value={pick} filter={{ kinds: ['chat'], enabledOnly: true }} onChange={(v) => {
          if (v && !fallback.models.includes(v) && fallback.models.length < 6) set([...fallback.models, v])
          setPick(null)
        }} />
      </div>
    </div>
  )
}

export function GenerationSection() {
  const g = useSettings((s) => s.generation)
  const patch = useSettings((s) => s.patch)
  const [advanced, setAdvanced] = useState(false)
  const set = (change: Partial<typeof g>) => patch('generation', change)

  return (
    <Panel title="Generation" intro="How models are asked to answer. Providers ignore settings they do not support.">
      <Group title="Behavior">
        <Row title="Default mode" hint="Fast answers in one pass. Agent splits the work across subagents and shows its steps.">
          <Segmented
            label="Default mode"
            value={g.defaultMode}
            options={[{ value: 'auto', label: 'Auto' }, { value: 'fast', label: 'Fast' }, { value: 'agent', label: 'Agent' }]}
            onChange={(v) => set({ defaultMode: v })}
          />
        </Row>
        <Row title="Stream replies" hint="Show the answer as it is written instead of waiting for the whole reply.">
          <Switch label="Stream replies" checked={g.stream} onChange={(v) => set({ stream: v })} />
        </Row>
        <Row title="Service tier" hint="Where a provider offers tiers, this chooses between price and speed." htmlFor="service-tier">
          <Select id="service-tier" label="Service tier" value={g.serviceTier} options={TIERS} onChange={(v) => set({ serviceTier: v })} />
        </Row>
      </Group>

      <Group title="Thinking">
        <Row title="Think before answering" hint="Lets reasoning models spend tokens on a hidden plan. Answers take longer and cost more.">
          <Switch label="Think before answering" checked={g.thinking.enabled} onChange={(v) => set({ thinking: { ...g.thinking, enabled: v } })} />
        </Row>
        <Row title="Effort" hint="How much reasoning to ask for." disabled={!g.thinking.enabled}>
          <Segmented label="Thinking effort" disabled={!g.thinking.enabled} value={g.thinking.effort} options={EFFORTS} onChange={(v) => set({ thinking: { ...g.thinking, effort: v } })} />
        </Row>
        <Row title="Token budget" hint="Caps reasoning tokens for providers that take a number. Leave empty to let the provider decide." disabled={!g.thinking.enabled}>
          <NumberField label="Thinking token budget" nullable placeholder="Auto" min={1024} max={128000} step={1024} disabled={!g.thinking.enabled} value={g.thinking.budgetTokens} onChange={(v) => set({ thinking: { ...g.thinking, budgetTokens: v } })} />
        </Row>
      </Group>

      <Group title="Sampling">
        <Row title="Temperature" hint="Lower is more predictable. Higher is more varied.">
          <Slider label="Temperature" min={0} max={2} step={0.05} value={g.temperature} format={(v) => v.toFixed(2)} onChange={(v) => set({ temperature: v })} />
        </Row>
        <Row title="Top P" hint="Limits choices to the most likely words that add up to this share.">
          <Slider label="Top P" min={0} max={1} step={0.05} value={g.topP} format={(v) => v.toFixed(2)} onChange={(v) => set({ topP: v })} />
        </Row>
        <Row title="Maximum reply length" hint="Largest number of tokens in one reply. Leave empty for the model default.">
          <NumberField label="Maximum reply length" nullable placeholder="Model default" min={1} max={1000000} step={256} suffix="tokens" value={g.maxOutputTokens} onChange={(v) => set({ maxOutputTokens: v })} />
        </Row>
        <button type="button" className="btn btn-sm btn-quiet disclosure" aria-expanded={advanced} onClick={() => setAdvanced((v) => !v)}>
          <Icon name="chevronRight" size={14} style={{ transform: advanced ? 'rotate(90deg)' : undefined }} /> Advanced sampling
        </button>
        {advanced && (
          <div className="advanced">
            <Row title="Top K" hint="Only consider the K most likely words. Empty means off.">
              <NumberField label="Top K" nullable placeholder="Off" min={1} max={1000} value={g.topK} onChange={(v) => set({ topK: v })} />
            </Row>
            <Row title="Frequency penalty" hint="Discourages repeating the same words.">
              <Slider label="Frequency penalty" min={-2} max={2} step={0.1} value={g.frequencyPenalty} format={(v) => v.toFixed(1)} onChange={(v) => set({ frequencyPenalty: v })} />
            </Row>
            <Row title="Presence penalty" hint="Encourages new topics.">
              <Slider label="Presence penalty" min={-2} max={2} step={0.1} value={g.presencePenalty} format={(v) => v.toFixed(1)} onChange={(v) => set({ presencePenalty: v })} />
            </Row>
            <Row title="Seed" hint="A fixed number makes repeat requests more consistent where supported.">
              <NumberField label="Seed" nullable placeholder="Random" min={0} max={2147483647} value={g.seed} onChange={(v) => set({ seed: v })} />
            </Row>
            <Row title="Stop sequences" hint="Generation ends when one of these appears. Up to four." stacked>
              <TokenList label="stop sequences" values={g.stopSequences} max={4} maxLength={40} placeholder="END" onChange={(v) => set({ stopSequences: v })} />
            </Row>
            <button type="button" className="btn btn-sm" onClick={() => patch('generation', { ...DEFAULT_SETTINGS.generation, defaultMode: g.defaultMode, fallback: g.fallback })}>Reset sampling to defaults</button>
          </div>
        )}
      </Group>

      <Group title="Fallback" hint="Keep a conversation going when a model fails.">
        <Row title="Switch models automatically" hint="If the chosen model fails, try the models below in order.">
          <Switch label="Switch models automatically" checked={g.fallback.enabled} onChange={(v) => set({ fallback: { ...g.fallback, enabled: v } })} />
        </Row>
        {g.fallback.enabled && (
          <>
            <Row title="Fallback models" hint="Tried from top to bottom. Only models turned on in Models can be added." stacked>
              <FallbackModels />
            </Row>
            <Row title="Attempts" hint="How many models to try before showing an error.">
              <NumberField label="Fallback attempts" min={1} max={6} value={g.fallback.maxAttempts} onChange={(v) => set({ fallback: { ...g.fallback, maxAttempts: v ?? 2 } })} />
            </Row>
            <Row title="Switch when" stacked>
              <div className="checks">
                {TRIGGERS.map((t) => {
                  const id = `trigger-${t.value}`
                  const on = g.fallback.triggers.includes(t.value)
                  return (
                    <label key={t.value} htmlFor={id} className="checkrow">
                      <input id={id} type="checkbox" className="check" checked={on} onChange={() => set({ fallback: { ...g.fallback, triggers: on ? g.fallback.triggers.filter((x) => x !== t.value) : [...g.fallback.triggers, t.value] } })} />
                      <span>{t.label}</span>
                    </label>
                  )
                })}
              </div>
            </Row>
          </>
        )}
      </Group>
    </Panel>
  )
}
