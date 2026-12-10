import { DEFAULT_TRANSCRIPTION_PROMPT } from '../../lib/settings/schema'
import type { ImageQuality, ImageSize } from '../../lib/settings/schema'
import { useModelOptions } from '../../lib/hooks/useModelOptions'
import { useSettings } from '../../lib/store/settings'
import { Group, ModelSelect, Notice, NumberField, Panel, Row, Select, Switch } from './controls'

const SIZES: Array<{ value: ImageSize; label: string }> = [
  { value: 'auto', label: 'Automatic' },
  { value: '1024x1024', label: 'Square, 1024 by 1024' },
  { value: '1536x1024', label: 'Wide, 1536 by 1024' },
  { value: '1024x1536', label: 'Tall, 1024 by 1536' },
]

const QUALITIES: Array<{ value: ImageQuality; label: string }> = [
  { value: 'auto', label: 'Automatic' },
  { value: 'low', label: 'Low' },
  { value: 'medium', label: 'Medium' },
  { value: 'high', label: 'High' },
]

export function TranscriptionSection() {
  const t = useSettings((s) => s.multimodal.transcription)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof t>) => patch('multimodal', { transcription: { ...t, ...change } })
  const vision = useModelOptions({ kinds: ['chat'], vision: true })
  return (
    <Panel title="Image transcription" intro="Turns images you attach into text, so models that cannot see images can still use them.">
      <Group>
        <Row title="Transcribe attached images" hint="When off, images are only sent to models that accept them directly.">
          <Switch label="Transcribe attached images" checked={t.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Model" hint="Must accept image input. The list is limited to models that appear to." htmlFor="transcribe-model" disabled={!t.enabled}>
          <ModelSelect id="transcribe-model" label="Transcription model" disabled={!t.enabled} value={t.model} noneLabel="Same as the chat model" filter={{ kinds: ['chat'], vision: true }} onChange={(v) => set({ model: v })} />
        </Row>
        <Row title="Largest image" hint="Bigger files are refused before upload." disabled={!t.enabled}>
          <NumberField label="Largest image" min={1} max={50} suffix="MB" disabled={!t.enabled} value={t.maxImageMb} onChange={(v) => set({ maxImageMb: v ?? 8 })} />
        </Row>
        <div className="field">
          <label htmlFor="transcribe-prompt">Prompt</label>
          <textarea id="transcribe-prompt" className="textarea mono" rows={4} maxLength={2000} disabled={!t.enabled} value={t.prompt} onChange={(e) => set({ prompt: e.target.value })} />
          <div className="actions">
            <button type="button" className="btn btn-sm" disabled={!t.enabled || t.prompt === DEFAULT_TRANSCRIPTION_PROMPT} onClick={() => set({ prompt: DEFAULT_TRANSCRIPTION_PROMPT })}>Restore default</button>
          </div>
        </div>
        {t.enabled && vision.length === 0 && <Notice>No vision models are loaded yet. Connect a provider and the list fills in.</Notice>}
      </Group>
    </Panel>
  )
}

export function ImageGenerationSection() {
  const g = useSettings((s) => s.multimodal.imageGeneration)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof g>) => patch('multimodal', { imageGeneration: { ...g, ...change } })
  const options = useModelOptions({ kinds: ['image'] })
  return (
    <Panel title="Image generation" intro="Lets the assistant draw images when you ask for them.">
      <Group>
        <Row title="Allow image generation" hint="Images are billed by the provider per picture.">
          <Switch label="Allow image generation" checked={g.enabled} onChange={(v) => set({ enabled: v })} />
        </Row>
        <Row title="Model" hint="Only models the provider reports as image generators are listed." htmlFor="image-model" disabled={!g.enabled}>
          <ModelSelect id="image-model" label="Image model" disabled={!g.enabled} value={g.model} filter={{ kinds: ['image'] }} onChange={(v) => set({ model: v })} />
        </Row>
        <Row title="Size" htmlFor="image-size" disabled={!g.enabled}>
          <Select id="image-size" label="Image size" disabled={!g.enabled} value={g.size} options={SIZES} onChange={(v) => set({ size: v })} />
        </Row>
        <Row title="Quality" hint="Higher quality costs more and takes longer." htmlFor="image-quality" disabled={!g.enabled}>
          <Select id="image-quality" label="Image quality" disabled={!g.enabled} value={g.quality} options={QUALITIES} onChange={(v) => set({ quality: v })} />
        </Row>
        <Row title="Pictures per request" disabled={!g.enabled}>
          <NumberField label="Pictures per request" min={1} max={4} disabled={!g.enabled} value={g.count} onChange={(v) => set({ count: v ?? 1 })} />
        </Row>
        {g.enabled && options.length === 0 && <Notice>None of your connected providers reported an image model. Add a provider that offers one, such as OpenAI or Google.</Notice>}
      </Group>
    </Panel>
  )
}
