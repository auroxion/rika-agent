import { useEffect, useState } from 'react'
import { ApiError } from '../../lib/api'
import { bridgeConfig } from '../../lib/bridge/config'
import { bridgeFetch } from '../../lib/bridge/rest'
import { useBridgeSettings } from '../../lib/bridge/settings'
import { Group, Notice, Panel, Row } from './controls'

/**
 * The sandbox as this runtime actually runs it. The local panel describes a
 * command allowlist, a machine-access mode and a network switch; none of those
 * exist in the bridge, which runs the sandbox as a container with one image.
 * Offering them here would be a control that saves nothing, so this panel shows
 * the setting the runtime reads and says what it does not honour.
 */
export function BridgeSandboxSection() {
  const { values, status, error, save, saving } = useBridgeSettings(['computer.sandbox_image'])
  const image = typeof values['computer.sandbox_image'] === 'string' ? (values['computer.sandbox_image'] as string) : ''
  const [draft, setDraft] = useState<string | null>(null)
  const [ignored, setIgnored] = useState<Array<{ key: string; reason: string }>>([])

  useEffect(() => {
    const config = bridgeConfig()
    if (!config) return
    void (async () => {
      try {
        const body = await bridgeFetch<{ ignored_settings: Array<{ key: string; reason: string }> }>(
          config,
          '/api/machine/ignored',
        )
        setIgnored(body.ignored_settings ?? [])
      } catch (failure) {
        // The panel already says the runtime is not reachable; this list is the
        // extra detail, not the reason the panel is empty.
        if (!(failure instanceof ApiError)) setIgnored([])
      }
    })()
  }, [])

  useEffect(() => {
    if (status === 'ready' && draft === null) setDraft(image)
  }, [status, image, draft])

  return (
    <Panel
      title="Sandbox"
      intro="The container every chat runs its commands in. The image is the one setting this runtime reads."
    >
      <Notice tone="warn">
        Command allowlists, machine access and the network switch are not part of this runtime: the sandbox is a
        container, so a command it runs has the container's access, not a fenced subset. Those controls live in the
        local panel and are not enforced here.
      </Notice>
      <Row title="Container image" hint="Leave empty to use the image the runtime ships with.">
        <div className="field">
          <input
            id="bridge-sandbox-image"
            aria-label="Container image"
            className="input mono"
            spellCheck={false}
            placeholder="the runtime default"
            disabled={status !== 'ready' || saving}
            value={draft ?? ''}
            onChange={(event) => setDraft(event.target.value)}
            onBlur={() => {
              if (draft === null) return
              void save({ 'computer.sandbox_image': draft.trim() })
            }}
          />
        </div>
      </Row>
      {ignored.length > 0 && (
        <Group title="Settings this runtime does not honour">
          {ignored.map((item) => (
            <Row key={item.key} title={item.key.split('.').pop()?.replace(/_/g, ' ') ?? item.key} hint={item.reason}>
              <span className="field-hint mono">{item.key}</span>
            </Row>
          ))}
        </Group>
      )}
      {error && <Notice tone="warn">{error}</Notice>}
      <Notice>
        Virtual hardware settings such as the KVM mode are ignored: a container runs on the host kernel, so there is no
        virtual hardware to accelerate. The bridge reports that itself rather than pretending the setting applies.
      </Notice>
      {!bridgeConfig() && <Notice tone="warn">This panel needs a running bridge.</Notice>}
    </Panel>
  )
}
