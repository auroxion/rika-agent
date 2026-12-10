import { CONTEXT_STEPS, DEFAULT_COMPACT_PROMPT, DEFAULT_TITLE_PROMPT } from '../../lib/settings/schema'
import { useSettings } from '../../lib/store/settings'
import { Group, ModelSelect, Notice, NumberField, Panel, Row, Slider, Switch, formatTokens } from './controls'

function nearestStep(tokens: number): number {
  let best = 0
  CONTEXT_STEPS.forEach((step, i) => {
    if (Math.abs(step - tokens) < Math.abs((CONTEXT_STEPS[best] ?? 0) - tokens)) best = i
  })
  return best
}

export function ContextSection() {
  const c = useSettings((s) => s.context)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof c>) => patch('context', change)
  const compact = c.autoCompact
  const trigger = Math.round((c.windowTokens * compact.thresholdPercent) / 100)

  return (
    <Panel title="Context" intro="How much of a conversation is sent to the model, and what happens when it gets close to the limit.">
      <Group title="Window">
        <Row title="Context window" hint="The most tokens Aira will send in one request. A model with a smaller window wins.">
          <Slider
            label="Context window"
            min={0}
            max={CONTEXT_STEPS.length - 1}
            step={1}
            value={nearestStep(c.windowTokens)}
            format={(i) => formatTokens(CONTEXT_STEPS[i] ?? c.windowTokens)}
            onChange={(i) => set({ windowTokens: CONTEXT_STEPS[i] ?? c.windowTokens })}
          />
        </Row>
        <Row title="Recent messages kept word for word" hint="Compaction never touches the latest messages.">
          <NumberField label="Recent messages kept" min={2} max={40} value={c.keepRecentMessages} onChange={(v) => set({ keepRecentMessages: v ?? 8 })} />
        </Row>
      </Group>

      <Group title="Automatic compaction">
        <Row title="Compact long conversations" hint="Older messages are replaced by a summary so the chat can keep going.">
          <Switch label="Compact long conversations" checked={compact.enabled} onChange={(v) => set({ autoCompact: { ...compact, enabled: v } })} />
        </Row>
        <Row title="Start at" hint={`Compaction begins at about ${formatTokens(trigger)} tokens.`} disabled={!compact.enabled}>
          <Slider label="Compaction threshold" min={50} max={95} step={5} disabled={!compact.enabled} value={compact.thresholdPercent} format={(v) => `${v}%`} onChange={(v) => set({ autoCompact: { ...compact, thresholdPercent: v } })} />
        </Row>
        <Row title="Summary model" hint="A smaller model keeps the cost down." htmlFor="compact-model" disabled={!compact.enabled}>
          <ModelSelect id="compact-model" label="Summary model" disabled={!compact.enabled} value={compact.model} noneLabel="Same as the chat model" filter={{ kinds: ['chat'] }} onChange={(v) => set({ autoCompact: { ...compact, model: v } })} />
        </Row>
        <div className="field">
          <label htmlFor="compact-prompt">Summary prompt</label>
          <textarea id="compact-prompt" className="textarea mono" rows={5} maxLength={6000} disabled={!compact.enabled} value={compact.prompt} onChange={(e) => set({ autoCompact: { ...compact, prompt: e.target.value } })} />
          <div className="actions">
            <button type="button" className="btn btn-sm" disabled={!compact.enabled || compact.prompt === DEFAULT_COMPACT_PROMPT} onClick={() => set({ autoCompact: { ...compact, prompt: DEFAULT_COMPACT_PROMPT } })}>Restore default</button>
          </div>
        </div>
        {!compact.enabled && <Notice tone="warn">With compaction off, a conversation that outgrows the window fails with an error.</Notice>}
      </Group>
    </Panel>
  )
}

export function TitlesSection() {
  const t = useSettings((s) => s.titles)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof t>) => patch('titles', change)
  return (
    <Panel title="Title generation" intro="Names a chat after its first message.">
      <Group>
        <Row title="Generate titles" hint="When off, new chats stay named New chat until you rename them.">
          <Switch label="Generate titles" checked={t.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Model" hint="A small, fast model is enough." htmlFor="title-model" disabled={!t.enabled}>
          <ModelSelect id="title-model" label="Title model" disabled={!t.enabled} value={t.model} noneLabel="Same as the chat model" filter={{ kinds: ['chat'] }} onChange={(v) => set({ model: v })} />
        </Row>
        <Row title="Longest title" hint="In words." disabled={!t.enabled}>
          <NumberField label="Longest title" min={2} max={12} suffix="words" disabled={!t.enabled} value={t.maxWords} onChange={(v) => set({ maxWords: v ?? 6 })} />
        </Row>
        <div className="field">
          <label htmlFor="title-prompt">Prompt</label>
          <textarea id="title-prompt" className="textarea mono" rows={4} maxLength={2000} disabled={!t.enabled} value={t.prompt} onChange={(e) => set({ prompt: e.target.value })} />
          <div className="actions">
            <button type="button" className="btn btn-sm" disabled={!t.enabled || t.prompt === DEFAULT_TITLE_PROMPT} onClick={() => set({ prompt: DEFAULT_TITLE_PROMPT })}>Restore default</button>
          </div>
        </div>
      </Group>
    </Panel>
  )
}
