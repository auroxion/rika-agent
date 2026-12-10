import type { TextSize, Theme } from '../../lib/settings/schema'
import { useSettings } from '../../lib/store/settings'
import { Group, Panel, Row, Segmented, Switch } from './controls'

export function AppearanceSection() {
  const a = useSettings((s) => s.appearance)
  const patch = useSettings((s) => s.patch)
  const set = (change: Partial<typeof a>) => patch('appearance', change)
  return (
    <Panel title="Appearance" intro="How Aira looks on this device.">
      <Group>
        <Row title="Theme" hint="System follows your device setting.">
          <Segmented<Theme> label="Theme" value={a.theme} options={[{ value: 'system', label: 'System' }, { value: 'light', label: 'Light' }, { value: 'dark', label: 'Dark' }]} onChange={(v) => set({ theme: v })} />
        </Row>
        <Row title="Text size" hint="Scales the whole interface.">
          <Segmented<TextSize> label="Text size" value={a.textSize} options={[{ value: 'small', label: 'Small' }, { value: 'default', label: 'Default' }, { value: 'large', label: 'Large' }]} onChange={(v) => set({ textSize: v })} />
        </Row>
        <Row title="Smooth scrolling" hint="Applies to pages, not the chat thread. Off on touch screens and with reduced motion.">
          <Switch label="Smooth scrolling" checked={a.smoothScroll} onChange={(v) => set({ smoothScroll: v })} />
        </Row>
      </Group>
    </Panel>
  )
}
