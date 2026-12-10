/**
 * Settings that exist only because the backend is a local simulation.
 * Delete this file, `src/lib/store/demo.ts`, and the "demo" entry in
 * `pages/Settings.tsx` when a real backend replaces `LocalApiClient`.
 */
import { useDemo } from '../../lib/store/demo'
import { Group, Notice, Panel, Row, Segmented, Switch } from './controls'

export function DemoSection() {
  const { replySpeed, simulateFailures, set } = useDemo()
  return (
    <Panel title="Demo settings" intro="Controls for the simulated backend. They do nothing once a real server is connected.">
      <Notice>Chats, projects, skills and chatbots are stored in this browser with IndexedDB, and replies are written by a local engine. Nothing leaves this device unless you test a provider key or an MCP server.</Notice>
      <Group>
        <Row title="Backend" hint="The only backend available in this build.">
          <span className="mono setting-value">local simulation</span>
        </Row>
        <Row title="Reply speed" hint="Natural paces tokens like a hosted model. Fast is for testing.">
          <Segmented label="Reply speed" value={replySpeed} options={[{ value: 'natural', label: 'Natural' }, { value: 'fast', label: 'Fast' }]} onChange={(v) => set('replySpeed', v)} />
        </Row>
        <Row title="Simulate tool failures" hint="Roughly one in three first attempts by a subagent fails, so you can try retry and cancel.">
          <Switch label="Simulate tool failures" checked={simulateFailures} onChange={(v) => set('simulateFailures', v)} />
        </Row>
      </Group>
    </Panel>
  )
}
